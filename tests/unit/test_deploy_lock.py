"""Tests for the ARC role's deploy lock (roles/github_runner_arc/files/deploy-lock.sh and tasks/deploy_lock.yml): one Lease every run of the role takes before it changes the cluster and gives back afterwards, whether an operator or the in-cluster reconciler started it, so two runs never apply at once. kubectl is a stand-in that keeps the Lease in a file and enforces create's AlreadyExists and replace's resourceVersion check, as the API server does."""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import textwrap
import time
import unittest
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[2]
ROLE = ROOT / "roles" / "github_runner_arc"
SCRIPT = ROLE / "files" / "deploy-lock.sh"
ANNOTATION = "github-runner.exadev.com/expires-epoch"

# Only the calls the script makes: get with a jsonpath, create -f -, replace -f -. The stored Lease is JSON; YAML input is parsed with Python's yaml module.
KUBECTL = """
    #!/usr/bin/env python3
    import fcntl, json, os, sys, yaml
    store = os.path.join(os.environ["STATE"], "lease.json")
    # One call at a time, as the API server applies each request atomically; held until the process exits.
    guard = open(os.path.join(os.environ["STATE"], "guard"), "w")
    fcntl.flock(guard, fcntl.LOCK_EX)
    args = sys.argv[1:]
    if os.path.exists(os.path.join(os.environ["STATE"], "noise")):
        print("E0101 memcache.go: couldn't get resource list for metrics.k8s.io/v1beta1", file=sys.stderr)
    if os.path.exists(os.path.join(os.environ["STATE"], "down")):
        print("The connection to the server was refused", file=sys.stderr); sys.exit(1)
    if args[0] != "get" and os.path.exists(os.path.join(os.environ["STATE"], "forbidden")):
        with open(os.path.join(os.environ["STATE"], "writes"), "a") as writes:
            writes.write("w")
        print("Error from server (Forbidden)", file=sys.stderr); sys.exit(1)
    def load():
        return json.load(open(store)) if os.path.exists(store) else None
    def save(lease, version):
        lease.setdefault("metadata", {})["resourceVersion"] = str(version)
        json.dump(lease, open(store, "w"))
    if args[0] == "get":
        lease = load()
        if lease is None:
            print('Error from server (NotFound): leases.coordination.k8s.io "x" not found', file=sys.stderr); sys.exit(1)
        annotations = lease["metadata"].get("annotations", {})
        fields = [lease["metadata"]["resourceVersion"], lease["spec"].get("holderIdentity", "")]
        fields += [annotations.get("github-runner.exadev.com/" + key, "") for key in ("expires-epoch", "members", "released-by")]
        print("|".join(fields), end="")
    elif args[0] in ("create", "replace"):
        lease = yaml.safe_load(sys.stdin.read())
        current = load()
        if args[0] == "create":
            if current is not None:
                print("Error from server (AlreadyExists)", file=sys.stderr); sys.exit(1)
            save(lease, 1)
        else:
            if current is None or lease["metadata"].get("resourceVersion") != current["metadata"]["resourceVersion"]:
                print("Error from server (Conflict)", file=sys.stderr); sys.exit(1)
            save(lease, int(current["metadata"]["resourceVersion"]) + 1)
    else:
        sys.exit(2)
"""


class LockTest(unittest.TestCase):
    def setUp(self) -> None:
        self.work = tempfile.TemporaryDirectory()
        work = Path(self.work.name)
        bin_dir = work / "bin"
        bin_dir.mkdir()
        kubectl = bin_dir / "kubectl"
        kubectl.write_text(textwrap.dedent(KUBECTL).lstrip())
        kubectl.chmod(0o755)
        self.state = work / "state"
        self.state.mkdir()
        self.env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}", "STATE": str(self.state)}

    def tearDown(self) -> None:
        self.work.cleanup()

    def run_lock(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(["bash", str(SCRIPT), *args], env=self.env, capture_output=True, text=True, check=False)

    def lease(self) -> dict[str, Any]:
        loaded: dict[str, Any] = json.loads((self.state / "lease.json").read_text())
        return loaded

    def take(self, run: str = "run-a", member: str = "host1") -> str:
        completed = self.run_lock("take", "kube-system", "deploy", "600", run, member)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        return run

    def release(self, run: str = "run-a", member: str = "host1") -> subprocess.CompletedProcess[str]:
        return self.run_lock("release", "kube-system", "deploy", run, member)

    def holder(self) -> str:
        identity: str = self.lease()["spec"]["holderIdentity"]
        return identity

    def test_the_first_run_creates_the_lease_and_holds_it(self) -> None:
        self.take()
        lease = self.lease()
        self.assertEqual(lease["kind"], "Lease")
        self.assertEqual((lease["metadata"]["namespace"], lease["metadata"]["name"]), ("kube-system", "deploy"))
        self.assertEqual(self.holder(), "run-a")
        self.assertEqual(lease["spec"]["leaseDurationSeconds"], 600)
        self.assertAlmostEqual(int(lease["metadata"]["annotations"][ANNOTATION]), int(time.time()) + 600, delta=30)

    def test_a_second_run_is_refused_while_the_first_holds_it(self) -> None:
        self.take()
        completed = self.run_lock("take", "kube-system", "deploy", "600", "run-b", "host1")
        self.assertEqual(completed.returncode, 1, completed.stderr)
        self.assertIn("run-a", completed.stderr)
        self.assertEqual(self.holder(), "run-a")

    def test_the_hosts_of_one_run_share_the_lease_and_the_last_one_frees_it(self) -> None:
        self.take(member="host1")
        self.take(member="host2")
        self.assertEqual(self.release(member="host1").returncode, 0)
        self.assertEqual(self.holder(), "run-a")
        self.assertEqual(self.release(member="host2").returncode, 0)
        self.assertEqual(self.holder(), "")

    def test_hosts_taking_at_once_all_join(self) -> None:
        members = [f"host{index}" for index in range(5)]
        processes = [subprocess.Popen(["bash", str(SCRIPT), "take", "kube-system", "deploy", "600", "run-a", member], env=self.env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True) for member in members]
        for process in processes:
            _, stderr = process.communicate()
            self.assertEqual(process.returncode, 0, stderr)
        self.assertEqual(sorted(self.lease()["metadata"]["annotations"]["github-runner.exadev.com/members"].split(",")), members)

    def test_a_released_lease_is_taken_again(self) -> None:
        self.take()
        self.assertEqual(self.release().returncode, 0)
        self.assertEqual(self.holder(), "")
        self.take("run-b")
        self.assertEqual(self.holder(), "run-b")

    def test_releasing_twice_succeeds_so_a_release_can_be_retried(self) -> None:
        self.take()
        self.assertEqual(self.release().returncode, 0)
        again = self.release()
        self.assertEqual(again.returncode, 0, again.stderr)

    def test_an_expired_lease_of_a_dead_run_is_taken_over(self) -> None:
        self.take()
        lease = self.lease()
        lease["metadata"]["annotations"][ANNOTATION] = str(int(time.time()) - 1)
        (self.state / "lease.json").write_text(json.dumps(lease))
        self.take("run-b", "host2")
        self.assertEqual(self.holder(), "run-b")
        self.assertEqual(self.lease()["metadata"]["annotations"]["github-runner.exadev.com/members"], "host2")

    def test_a_run_whose_lease_was_taken_over_fails_its_release_and_leaves_the_new_holder(self) -> None:
        self.take()
        lease = self.lease()
        lease["spec"]["holderIdentity"] = "someone-else"
        (self.state / "lease.json").write_text(json.dumps(lease))
        completed = self.release()
        self.assertEqual(completed.returncode, 1, completed.stderr)
        self.assertIn("someone-else", completed.stderr)
        self.assertEqual(self.holder(), "someone-else")

    def test_what_kubectl_logs_on_stderr_is_not_read_as_the_lease(self) -> None:
        (self.state / "noise").touch()
        self.take()
        self.take()
        released = self.release()
        self.assertEqual(released.returncode, 0, released.stderr)
        self.assertEqual(self.holder(), "")

    def test_an_unreachable_api_is_reported_as_retryable_with_kubectls_error(self) -> None:
        self.take()
        (self.state / "down").touch()
        for completed in (self.run_lock("take", "kube-system", "deploy", "600", "run-a", "host1"), self.release()):
            self.assertEqual(completed.returncode, 75, completed.stderr)
            self.assertIn("connection to the server was refused", completed.stderr)

    def test_a_write_the_api_rejects_ends_the_call_at_once(self) -> None:
        (self.state / "forbidden").touch()
        completed = self.run_lock("take", "kube-system", "deploy", "600", "run-a", "host1")
        self.assertEqual(completed.returncode, 75, completed.stderr)
        self.assertIn("Forbidden", completed.stderr)
        self.assertEqual((self.state / "writes").read_text(), "w")

    def test_a_bad_call_is_a_usage_error(self) -> None:
        for args in ((), ("take", "kube-system", "deploy"), ("take", "kube-system", "deploy", "soon", "run", "host"), ("release", "kube-system", "deploy", "run"), ("steal", "a", "b", "c", "d")):
            with self.subTest(args):
                completed = self.run_lock(*args)
                self.assertEqual(completed.returncode, 2, completed.stderr)


class RoleTest(unittest.TestCase):
    def test_every_change_to_the_cluster_happens_inside_the_lock(self) -> None:
        tasks = yaml.safe_load((ROLE / "tasks" / "main.yml").read_text())
        [install] = [task for task in tasks if task.get("name") == "Install into the cluster"]
        outer = install["block"]
        take = [index for index, task in enumerate(outer) if task.get("ansible.builtin.include_tasks") == "deploy_lock.yml"]
        self.assertEqual(len(take), 1)
        # Only the API wait and read-only checks may come before the lock.
        for task in outer[: take[0]]:
            self.assertIn(task.get("ansible.builtin.include_tasks"), ("wait_for_api.yml",))
        [locked] = [task for task in outer[take[0] + 1 :] if "block" in task]
        self.assertEqual(len(outer), take[0] + 2)
        [release] = locked["always"]
        self.assertEqual(release["ansible.builtin.include_tasks"], "deploy_lock.yml")
        self.assertEqual(release["vars"]["github_runner_arc_deploy_lock_action"], "release")
        self.assertEqual(outer[take[0]]["vars"]["github_runner_arc_deploy_lock_action"], "take")
        names = [task.get("ansible.builtin.include_tasks") for task in locked["block"]]
        for mutating in ("install_org.yml", "install_platform.yml", "install_controller.yml", "install_reconciler.yml", "taint_nodes.yml", "label_nodes.yml", "remove_departed_scale_sets.yml"):
            self.assertIn(mutating, names)

    def test_taking_and_giving_back_are_retried_while_the_api_is_away(self) -> None:
        tasks = yaml.safe_load((ROLE / "tasks" / "deploy_lock.yml").read_text())
        calls = [task for task in tasks if "ansible.builtin.script" in task]
        self.assertEqual(len(calls), 2)
        for task in calls:
            self.assertEqual(task["retries"], "{{ github_runner_arc_api_retries }}")
            self.assertEqual(task["delay"], "{{ github_runner_arc_api_delay }}")
            self.assertIn("!= 75", task["until"])

    def test_every_host_of_one_run_takes_it_as_that_run(self) -> None:
        tasks = yaml.safe_load((ROLE / "tasks" / "deploy_lock.yml").read_text())
        [named] = [task for task in tasks if "github_runner_arc_deploy_lock_run" in task.get("ansible.builtin.set_fact", {})]
        self.assertIs(named["run_once"], True)

    def test_the_lock_outlasts_a_reconciler_pass(self) -> None:
        defaults = yaml.safe_load((ROLE / "defaults" / "main.yml").read_text())
        self.assertGreater(defaults["github_runner_arc_deploy_lock_seconds"], defaults["github_runner_arc_reconciler_deadline_seconds"])
        validate = (ROLE / "tasks" / "validate.yml").read_text()
        self.assertIn("github_runner_arc_deploy_lock_seconds | int <= github_runner_arc_reconciler_deadline_seconds | int", validate)


if __name__ == "__main__":
    unittest.main()
