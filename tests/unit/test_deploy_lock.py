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
    import json, os, sys, yaml
    store = os.path.join(os.environ["STATE"], "lease.json")
    args = sys.argv[1:]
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
        print(f'{lease["metadata"]["resourceVersion"]}|{lease["spec"].get("holderIdentity", "")}|{annotations.get("%s", "")}', end="")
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
""" % ANNOTATION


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

    def take(self) -> str:
        completed = self.run_lock("take", "kube-system", "deploy", "600")
        self.assertEqual(completed.returncode, 0, completed.stderr)
        return completed.stdout.strip()

    def test_the_first_run_creates_the_lease_and_holds_it(self) -> None:
        holder = self.take()
        self.assertTrue(holder)
        lease = self.lease()
        self.assertEqual(lease["kind"], "Lease")
        self.assertEqual((lease["metadata"]["namespace"], lease["metadata"]["name"]), ("kube-system", "deploy"))
        self.assertEqual(lease["spec"]["holderIdentity"], holder)
        self.assertEqual(lease["spec"]["leaseDurationSeconds"], 600)
        self.assertAlmostEqual(int(lease["metadata"]["annotations"][ANNOTATION]), int(time.time()) + 600, delta=30)

    def test_a_second_run_is_refused_while_the_first_holds_it(self) -> None:
        holder = self.take()
        completed = self.run_lock("take", "kube-system", "deploy", "600")
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn(holder, completed.stderr)
        self.assertEqual(self.lease()["spec"]["holderIdentity"], holder)

    def test_a_released_lease_is_taken_again(self) -> None:
        holder = self.take()
        released = self.run_lock("release", "kube-system", "deploy", holder)
        self.assertEqual(released.returncode, 0, released.stderr)
        self.assertEqual(self.lease()["spec"]["holderIdentity"], "")
        second = self.take()
        self.assertNotEqual(second, holder)

    def test_an_expired_lease_of_a_dead_run_is_taken_over(self) -> None:
        self.take()
        lease = self.lease()
        lease["metadata"]["annotations"][ANNOTATION] = str(int(time.time()) - 1)
        (self.state / "lease.json").write_text(json.dumps(lease))
        holder = self.take()
        self.assertEqual(self.lease()["spec"]["holderIdentity"], holder)

    def test_a_run_whose_lease_was_taken_over_fails_its_release_and_leaves_the_new_holder(self) -> None:
        first = self.take()
        lease = self.lease()
        lease["spec"]["holderIdentity"] = "someone-else"
        (self.state / "lease.json").write_text(json.dumps(lease))
        completed = self.run_lock("release", "kube-system", "deploy", first)
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("someone-else", completed.stderr)
        self.assertEqual(self.lease()["spec"]["holderIdentity"], "someone-else")

    def test_a_bad_call_is_a_usage_error(self) -> None:
        for args in ((), ("take", "kube-system", "deploy"), ("take", "kube-system", "deploy", "soon"), ("release", "kube-system", "deploy"), ("steal", "a", "b", "c")):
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

    def test_the_lock_outlasts_a_reconciler_pass(self) -> None:
        defaults = yaml.safe_load((ROLE / "defaults" / "main.yml").read_text())
        self.assertGreater(defaults["github_runner_arc_deploy_lock_seconds"], defaults["github_runner_arc_reconciler_deadline_seconds"])
        validate = (ROLE / "tasks" / "validate.yml").read_text()
        self.assertIn("github_runner_arc_deploy_lock_seconds | int <= github_runner_arc_reconciler_deadline_seconds | int", validate)


if __name__ == "__main__":
    unittest.main()
