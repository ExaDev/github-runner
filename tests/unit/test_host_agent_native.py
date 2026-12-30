"""Tests for the host agent on a native agent node: what it evaluates there, that a report writes nothing, that it is never applied to, and that the per-host part reaches no other host."""

from __future__ import annotations

import hashlib
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

import yaml

from test_host_agent import TASKS, Evaluation, agent, cross_host, flatten, included, state, tree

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
        self.variables.update(github_runner_cluster_node_mode="native", github_runner_cluster_native_k3s_sha256=hashlib.sha256(binary.read_bytes()).hexdigest(), github_runner_cluster_native_asset={"asset": "k3s", "checksums": "sums"})

    def document(self) -> dict[str, Any]:
        document = state(**self.variables)
        document["node"].update(native=True, inventory_role="agent", server_url="https://server-a.example.ts.net:6443", bootstrap=False)
        return document

    def check_native(self) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        with mock.patch.dict("os.environ", {"DOCKER_LOG": str(self.log)}):
            return agent.check(self.document(), self.configuration, secrets=SECRETS, extra_environment={"DOCKER_LOG": str(self.log)})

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

    def test_it_is_never_applied_to(self) -> None:
        self.assertTrue(agent.apply_blockers(self.document(), []))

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
