"""Tests for the host agent on a native agent node: what it evaluates there, that a report writes nothing, that it is never applied to, and that the per-host part reaches no other host."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

import yaml

from test_host_agent import ROOT, TASKS, Evaluation, agent, cross_host, flatten, included, installed_for, state, tree

SECRETS = {"k3s-token": "sentinel-k3s-token", "mesh-join-key": "sentinel-join-key"}


# What keeps a task off the agent's path.
GUARD = "not github_runner_cluster_host_agent_native | default(false) | bool"


def on_the_path(name: str) -> str:
    """The tasks of a file that the agent's path can run, as YAML: all but those guarded off it."""
    tasks = yaml.safe_load((TASKS / name).read_text())
    return yaml.safe_dump([task for task in tasks if GUARD not in (task.get("when") if isinstance(task.get("when"), list) else [task.get("when")])], width=10000)


def native_files() -> dict[str, str]:
    """host_part_native.yml and every task file its path includes, each with what it can run."""
    found = {"host_part_native.yml": on_the_path("host_part_native.yml")}
    pending = list(found)
    while pending:
        for task in flatten(yaml.safe_load(found[pending.pop(0)])):
            child = task.get("ansible.builtin.include_tasks")
            if child is not None and child not in found:
                found[child] = on_the_path(child)
                pending.append(child)
    return found


class NativePathTest(unittest.TestCase):
    def test_no_task_reaches_another_host(self) -> None:
        for name, tasks in native_files().items():
            with self.subTest(name):
                self.assertEqual(cross_host(tasks), [])

    def test_every_part_of_the_native_role_is_either_evaluated_or_listed(self) -> None:
        evaluated = set(native_files())
        listed = set(agent.NATIVE_NOT_EVALUATED_FILES)
        parts = set(included(TASKS / "native" / "main.yml", roles=True))
        self.assertEqual(sorted(parts - evaluated - listed), [], "a new part of the native role: add it to host_part_native.yml or to agent.NATIVE_NOT_EVALUATED_FILES")
        self.assertEqual(sorted(evaluated & listed), [])

    def test_the_agent_is_stopped_for_a_run_and_installed_at_its_end(self) -> None:
        main = yaml.safe_load((TASKS / "native" / "main.yml").read_text())
        names = [task.get("ansible.builtin.include_tasks") for task in main]
        self.assertLess(names.index("host_agent_stop.yml"), names.index("mesh/main.yml"))
        self.assertEqual(names[-1], "host_agent.yml")


class NativeReportTest(Evaluation):
    def setUp(self) -> None:
        super().setUp()
        self.node = self.work / "node"
        for name in ("bin", "lib", "config", "units", "data"):
            (self.node / name).mkdir(parents=True)
        binary = self.node / "bin" / "k3s"
        binary.write_text("#!/bin/sh\n")
        binary.chmod(0o755)
        (self.node / "data" / "fleet-role").write_text("agent")
        self.variables: dict[str, Any] = {f"github_runner_cluster_native_{name}_dir": str(self.node / directory) for name, directory in (("bin", "bin"), ("lib", "lib"), ("config", "config"), ("unit", "units"), ("data", "data"))}
        self.variables.update(github_runner_cluster_node_mode="native", github_runner_cluster_native_k3s_sha256=hashlib.sha256(binary.read_bytes()).hexdigest())
        # k3s has no binary for every platform the tests run on, and the agent takes no such variable from the published state, so it is added to what the agent gives the play.
        given = agent.extra_variables
        stand_in = mock.patch.object(agent, "extra_variables", lambda *arguments, **options: {**given(*arguments, **options), "github_runner_cluster_native_asset": {"asset": "k3s", "checksums": "sums"}})
        stand_in.start()
        self.addCleanup(stand_in.stop)

    def document(self) -> dict[str, Any]:
        document = state(**self.variables)
        document["node"].update(native=True, inventory_role="agent", server_url="https://server-a.example.ts.net:6443", bootstrap=False)
        return document

    def check_native(self) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        with mock.patch.dict("os.environ", {"DOCKER_LOG": str(self.log)}):
            return agent.check(self.document(), installed_for(self.document(), self.configuration), secrets=SECRETS, extra_environment={"DOCKER_LOG": str(self.log)})

    def test_it_reports_the_files_a_run_would_write_and_writes_none(self) -> None:
        before = tree(self.node)
        report, records = self.check_native()
        self.assertEqual((report["failed"], report["result"]), ([], "would_change"), report)
        self.assertIn("config.yml", {record["file"] for record in records if record["changed"]})
        self.assertEqual(tree(self.node), before)
        self.assertNotIn("sentinel", str(report) + str(records))

    def test_a_restart_still_waited_for_is_found(self) -> None:
        (self.node / "data" / "fleet-restart-pending-k3s-agent").write_text("")
        _, records = self.check_native()
        self.assertTrue(any(record["changed"] and record["task"].endswith("Report a restart the agent's unit still waits for") for record in records))

    def test_a_host_that_runs_as_a_server_is_not_evaluated(self) -> None:
        (self.node / "data" / "fleet-role").write_text("server")
        report, _ = self.check_native()
        self.assertEqual(report["result"], "failed")

    def systemctl(self) -> Path:
        log = self.work / "systemctl.log"
        stub = self.work / "bin" / "systemctl"
        stub.write_text(f"#!/bin/sh\necho \"$*\" >> {log}\n")
        stub.chmod(0o755)
        return log

    def test_a_restart_run_writes_the_files_restarts_the_unit_and_clears_the_marker(self) -> None:
        log = self.systemctl()
        with mock.patch.dict("os.environ", {"DOCKER_LOG": str(self.log)}):
            records, returncode = agent.run_play(self.document(), installed_for(self.document(), self.configuration), check=False, secrets=SECRETS, restart=True, extra_environment={"DOCKER_LOG": str(self.log)})
        self.assertEqual((returncode, [record["task"] for record in records if record["failed"]]), (0, []), records)
        self.assertEqual((self.node / "config" / "token").read_text(), SECRETS["k3s-token"])
        # The actuator's scripts are placed for the first time here, so its watcher is restarted onto them.
        # Fact gathering on Linux asks systemctl its version, which changes nothing.
        self.assertEqual([call for call in log.read_text().splitlines() if call != "--version"], ["daemon-reload", "try-restart fleet-role-actuator", "restart k3s-agent"])
        self.assertFalse(list((self.node / "data").glob("fleet-restart-pending-*")))
        report, records = self.check_native()
        self.assertEqual(report["result"], "no_change_in_evaluated_parts", report)

    def test_without_a_restart_run_nothing_is_written(self) -> None:
        before = tree(self.node)
        with mock.patch.dict("os.environ", {"DOCKER_LOG": str(self.log)}):
            _, returncode = agent.run_play(self.document(), installed_for(self.document(), self.configuration), check=False, secrets=SECRETS, extra_environment={"DOCKER_LOG": str(self.log)})
        self.assertNotEqual(returncode, 0)
        self.assertEqual(tree(self.node), before)

    def test_the_agent_s_files_are_the_ones_a_run_of_the_role_writes(self) -> None:
        self.systemctl()
        inventory = self.work / "site.json"
        host = {"github_runner_cluster_tailnet_domain": "example.ts.net", **self.variables, "github_runner_cluster_native_asset": {"asset": "k3s", "checksums": "sums"}, "ansible_become": False}
        members = {"server-a": {"github_runner_cluster_tailnet_domain": "example.ts.net"}, "server-b": {"github_runner_cluster_tailnet_domain": "example.ts.net"}, "server-c": {"github_runner_cluster_tailnet_domain": "example.ts.net"}, "agent-a": {**host, "github_runner_cluster_node_role": "agent"}}
        inventory.write_text(json.dumps({"github_runner_cluster": {"hosts": members}}))
        extra = self.work / "site-extra.json"
        extra.write_text(json.dumps({"parity_host": "agent-a", "github_runner_cluster_k3s_token": SECRETS["k3s-token"], "github_runner_cluster_tailscale_join_key": SECRETS["mesh-join-key"]}))
        environment = {**os.environ, "ANSIBLE_COLLECTIONS_PATH": str(ROOT / "playbooks" / "collections")}
        playbook = shutil.which(os.environ.get("ANSIBLE_PLAYBOOK", "ansible-playbook")) or "ansible-playbook"
        done = subprocess.run([playbook, "-i", str(inventory), str(ROOT / "tests" / "host_state" / "render_native_site.yml"), "-e", f"@{extra}"], env=environment, capture_output=True, text=True, check=False)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        document = self.document()
        document.update(host="agent-a", node_name="agent-a")
        document["node"].update(address="agent-a.example.ts.net", server_url="https://server-a.example.ts.net:6443", tls_sans=[f"server-{name}.example.ts.net" for name in "abc"], peer_server_urls=[f"https://server-{name}.example.ts.net:6443" for name in "abc"])
        document["peers"] = [{"host": f"server-{name}", "node_name": f"server-{name}", "address": f"server-{name}.example.ts.net", "role": "server", "eligible": False, "native": False} for name in "abc"]
        document["cluster"]["servers"] = [{"node_name": f"server-{name}", "address": f"server-{name}.example.ts.net"} for name in "abc"]
        document["api_candidates"] = document["cluster"]["servers"]
        with mock.patch.dict("os.environ", {"DOCKER_LOG": str(self.log)}):
            _, records = agent.check(document, installed_for(document, {**self.configuration, "host": "agent-a", "node_name": "agent-a"}), secrets=SECRETS, extra_environment={"DOCKER_LOG": str(self.log)})
        written = [record["task"] for record in records if record["changed"] and record["file"] == "config.yml" and "waiting for a restart" not in record["task"]]
        self.assertEqual(written, [])

    def test_an_install_written_before_native_support_still_annotates_through_its_container(self) -> None:
        report = agent.summarise(state(), [], returncode=0)
        self.assertEqual(agent.annotate_command(self.configuration, "github-runner-k3s", report)[:3], ["docker", "exec", "github-runner-k3s"])
        native = {**self.configuration, "native": True, "kubectl": ["/usr/local/bin/k3s", "kubectl", "--kubeconfig=x"]}
        self.assertEqual(agent.annotate_command(native, "", report)[:3], native["kubectl"])


for _name in [name for name in dir(Evaluation) if name.startswith("test_")]:
    setattr(NativeReportTest, _name, None)
del Evaluation


if __name__ == "__main__":
    unittest.main()
