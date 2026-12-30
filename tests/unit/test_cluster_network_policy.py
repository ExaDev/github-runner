"""Tests for the cluster role's NetworkPolicy setting (github_runner_cluster_network_policy_enforced): the default, the checks in tasks/network_policy.yml (run through the role with tests/cluster_versions/checks.yml), the node's .env and Compose files, the flags node-entrypoint.sh passes to k3s server, and a native node's configuration."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Any

import yaml
from native_stand_ins import NativeRoleHarness

ROOT = Path(__file__).resolve().parents[2]
ROLE = ROOT / "roles" / "github_runner_cluster"
ENTRYPOINT = ROLE / "files" / "k3s" / "node-entrypoint.sh"
COMPOSE = ROLE / "files" / "docker-compose.yml"
OVERLAY_NAME = "docker-compose.network-policy.yml"
OVERLAY = ROLE / "files" / OVERLAY_NAME
ANSIBLE_PLAYBOOK = os.environ.get("ANSIBLE_PLAYBOOK", "ansible-playbook")
DEFAULTS: dict[str, Any] = yaml.safe_load((ROLE / "defaults" / "main.yml").read_text())

ENFORCED = "github_runner_cluster_network_policy_enforced"
FLAG = "--disable-network-policy"


def ansible_env() -> dict[str, str]:
    return {**os.environ, "ANSIBLE_COLLECTIONS_PATH": str(ROOT / "playbooks" / "collections"), "ANSIBLE_LOCALHOST_WARNING": "false", "ANSIBLE_INVENTORY_UNPARSED_WARNING": "false", "ANSIBLE_RETRY_FILES_ENABLED": "false"}


class DefaultsTest(unittest.TestCase):
    def test_enforcement_is_off_by_default(self) -> None:
        self.assertIs(DEFAULTS[ENFORCED], False)

    def test_the_overlay_is_one_of_the_files_the_role_writes(self) -> None:
        self.assertIn(OVERLAY_NAME, DEFAULTS["github_runner_cluster_compose_files_written"])
        copy = next(task for task in yaml.safe_load((ROLE / "tasks" / "project_files.yml").read_text()) if "loop" in task and any(entry.get("src") == "docker-compose.yml" for entry in task["loop"]))
        self.assertIn(OVERLAY_NAME, [entry["src"] for entry in copy["loop"]])

    def test_the_docker_and_native_paths_both_run_the_check(self) -> None:
        for tasks in ("main.yml", "native/main.yml"):
            with self.subTest(tasks=tasks):
                includes = [task.get("ansible.builtin.include_tasks") for task in yaml.safe_load((ROLE / "tasks" / tasks).read_text())]
                self.assertIn("network_policy.yml", includes)


@unittest.skipIf(shutil.which(ANSIBLE_PLAYBOOK) is None, "ansible-playbook is not installed")
class RoleTest(unittest.TestCase):
    def setUp(self) -> None:
        self.work = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.work)

    def check(self, hosts: dict[str, dict[str, Any]] | None = None, **variables: Any) -> subprocess.CompletedProcess[str]:
        """Run the topology and NetworkPolicy checks on a group of hosts (three servers and an agent unless ``hosts`` says otherwise), with ``variables`` as group variables."""
        inventory = self.work / "inventory.yml"
        group = {"vars": variables, "hosts": hosts or {"node1": {}, "node2": {}, "node3": {}, "node4": {}}}
        inventory.write_text(yaml.safe_dump({"all": {"children": {"github_runner_cluster": group}}}))
        args = [ANSIBLE_PLAYBOOK, "-i", str(inventory), str(ROOT / "tests" / "cluster_versions" / "checks.yml"), "-e", "check_tasks=topology,network_policy"]
        return subprocess.run(args, capture_output=True, text=True, check=False, env=ansible_env(), cwd=self.work)

    def test_the_default_passes(self) -> None:
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_enforcement_set_once_for_the_group_passes(self) -> None:
        for value in (True, False):
            with self.subTest(value=value):
                result = self.check(**{ENFORCED: value})
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_the_same_setting_per_host_passes(self) -> None:
        result = self.check({name: {ENFORCED: True} for name in ("node1", "node2", "node3", "node4")})
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_a_server_out_of_step_is_refused_on_every_host(self) -> None:
        result = self.check({"node1": {}, "node2": {ENFORCED: True}, "node3": {}})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("node1: disabled; node2: enforced; node3: disabled", result.stdout.replace("\n", " "))
        self.assertEqual(sorted(re.findall(r"fatal: \[(node\d)\]", result.stdout)), ["node1", "node2", "node3"])

    def test_an_agent_out_of_step_is_refused_too(self) -> None:
        # Three servers are chosen automatically from four hosts, so node4 is an agent; it would never be recreated to pick up its servers' setting.
        result = self.check({"node1": {ENFORCED: True}, "node2": {ENFORCED: True}, "node3": {ENFORCED: True}, "node4": {}})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("do not all have the same NetworkPolicy setting", result.stdout)

    def test_a_value_that_is_not_a_boolean_is_refused(self) -> None:
        for value in ("yes", "true", 1, "enforce"):
            with self.subTest(value=value):
                result = self.check(**{ENFORCED: value})
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("it must be true or false", result.stdout)

    def render(self, *extra: str) -> tuple[list[str], list[str]]:
        env, files = self.work / "env", self.work / "files.json"
        args = [ANSIBLE_PLAYBOOK, str(ROOT / "tests" / "cluster_versions" / "render_env.yml"), "-e", f"env_output={env}", "-e", f"compose_files_output={files}", "-e", "github_runner_cluster_dir=/srv/github-runner", *extra]
        result = subprocess.run(args, capture_output=True, text=True, check=False, env=ansible_env(), cwd=self.work)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        compose_files: list[str] = json.loads(files.read_text())
        return env.read_text().splitlines(), compose_files

    def test_the_default_names_neither_the_variable_nor_the_overlay(self) -> None:
        lines, compose_files = self.render()
        self.assertEqual([line for line in lines if "NETWORK_POLICY" in line], [])
        self.assertNotIn(OVERLAY_NAME, compose_files)

    def test_enforcement_writes_the_variable_and_adds_the_overlay(self) -> None:
        lines, compose_files = self.render("-e", json.dumps({ENFORCED: True}))
        self.assertIn("K3S_NETWORK_POLICY_ENFORCED=true", lines)
        self.assertIn(OVERLAY_NAME, compose_files)


class ComposeFileTest(unittest.TestCase):
    def test_the_base_file_does_not_name_the_variable_so_a_default_host_is_not_recreated(self) -> None:
        self.assertNotIn("NETWORK_POLICY", COMPOSE.read_text())

    def test_the_overlay_gives_it_to_the_server_and_the_agent(self) -> None:
        # The agent takes it so that its container is recreated: an agent copies its server's setting only when it starts.
        services = yaml.safe_load(OVERLAY.read_text())["services"]
        self.assertEqual(set(services), {"k3s", "k3s-agent"})
        for name, service in services.items():
            with self.subTest(service=name):
                self.assertEqual(service["environment"], ["K3S_NETWORK_POLICY_ENFORCED=${K3S_NETWORK_POLICY_ENFORCED:-}"])


def function_source(name: str) -> str:
    """The definition of a shell function in the entrypoint, from its first line to the closing brace at the start of a line."""
    match = re.search(rf"^{name}\(\) \{{\n.*?^\}}\n", ENTRYPOINT.read_text(), re.MULTILINE | re.DOTALL)
    assert match is not None, f"{name} is not defined in node-entrypoint.sh"
    return match.group(0)


class EntrypointTest(unittest.TestCase):
    """Runs the entrypoint's own argument-list functions in a shell, without Tailscale or k3s, as test_cluster_etcd_timing.py does."""

    def server_args(self, builder: str, **env: str) -> list[str]:
        script = "\n".join(
            [
                "set -u",
                'vpn_auth="name=tailscale,joinKey=example"',
                'mesh_ip="100.64.0.1"',
                'regrade_flags=""',
                'join_url="${K3S_JOIN_SERVER_URL:-}"',
                function_source("set_etcd_timing_flags"),
                function_source("set_api_port_flags"),
                'kube_reserved_flags=""',
                function_source(builder),
                "set_etcd_timing_flags",
                "set_api_port_flags",
                builder,
                'printf "%s\\n" "$server_args"',
            ]
        )
        clean = {key: value for key, value in os.environ.items() if not key.startswith("K3S_")}
        result = subprocess.run(["/bin/sh", "-c", script], capture_output=True, text=True, check=False, env=clean | env)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.split()

    def test_the_flag_stays_in_its_place_by_default_on_the_mesh_and_off_it(self) -> None:
        for builder in ("mesh_server_args", "direct_server_args"):
            with self.subTest(builder=builder):
                self.assertEqual(self.server_args(builder)[:3], ["--disable=traefik", FLAG, "--write-kubeconfig-mode=644"])

    def test_enforcement_drops_only_the_flag(self) -> None:
        for builder in ("mesh_server_args", "direct_server_args"):
            with self.subTest(builder=builder):
                default = self.server_args(builder)
                enforced = self.server_args(builder, K3S_NETWORK_POLICY_ENFORCED="true")
                self.assertNotIn(FLAG, enforced)
                self.assertEqual(enforced, [arg for arg in default if arg != FLAG])

    def test_any_other_value_keeps_the_flag(self) -> None:
        for value in ("", "false", "1", "TRUE", "yes"):
            with self.subTest(value=value):
                self.assertIn(FLAG, self.server_args("mesh_server_args", K3S_NETWORK_POLICY_ENFORCED=value))

    def test_the_agent_command_line_never_takes_it(self) -> None:
        agent_line = next(line for line in ENTRYPOINT.read_text().splitlines() if "k3s agent" in line)
        self.assertNotIn("network-policy", agent_line)


class NativeNodeTest(NativeRoleHarness):
    """A native host's k3s configuration with enforcement on and off."""

    def test_a_native_server_drops_the_key_only_when_enforced(self) -> None:
        config_dir = "github_runner_cluster_native_config_dir"
        self.assertEqual(self.run_role(host_vars={"github_runner_cluster_bootstrap": True}, only_the_node=True).returncode, 0)
        self.assertIs(yaml.safe_load(self.file(config_dir, "server.yaml").read_text())["disable-network-policy"], True)
        result = self.run_role(host_vars={"github_runner_cluster_bootstrap": True, ENFORCED: True}, only_the_node=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn("disable-network-policy", yaml.safe_load(self.file(config_dir, "server.yaml").read_text()))

    def test_enforcement_restarts_a_running_native_agent_without_changing_its_flags(self) -> None:
        config_dir = "github_runner_cluster_native_config_dir"
        self.assertEqual(self.run_role().returncode, 0)
        flags = yaml.safe_load(self.file(config_dir, "agent.yaml").read_text())
        before = len(self.calls())
        result = self.run_role(group_vars={ENFORCED: True})
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(yaml.safe_load(self.file(config_dir, "agent.yaml").read_text()), flags)
        self.assertEqual([call for call in self.calls()[before:] if call.startswith("systemctl") and "is-" not in call], ["systemctl restart k3s-agent"])


if __name__ == "__main__":
    unittest.main()
