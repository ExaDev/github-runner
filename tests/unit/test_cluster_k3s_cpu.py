"""Tests for the CPU a Compose server's k3s keeps ahead of the runner pods on its own node: the defaults and their argument specs, the checks in tasks/k3s_reserved.yml (run through the role with tests/cluster_versions/checks.yml), the server's .env, the Compose file, the kubelet argument node-entrypoint.sh passes to k3s, and the cgroup it starts k3s in."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[2]
ROLE = ROOT / "roles" / "github_runner_cluster"
ENTRYPOINT = ROLE / "files" / "k3s" / "node-entrypoint.sh"
COMPOSE = ROLE / "files" / "docker-compose.yml"
ANSIBLE_PLAYBOOK = os.environ.get("ANSIBLE_PLAYBOOK", "ansible-playbook")
DEFAULTS: dict[str, Any] = yaml.safe_load((ROLE / "defaults" / "main.yml").read_text())
SPECS: dict[str, Any] = yaml.safe_load((ROLE / "meta" / "argument_specs.yml").read_text())["argument_specs"]["main"]["options"]

WEIGHT = "github_runner_cluster_k3s_cpu_weight"
RESERVED = "github_runner_cluster_k3s_kube_reserved_cpu"
# cgroup v2's largest cpu.weight (Documentation/admin-guide/cgroup-v2.rst, "Weights": the range is [1, 10000]).
CGROUP_V2_MAX_WEIGHT = 10000


def ansible_env() -> dict[str, str]:
    return {**os.environ, "ANSIBLE_COLLECTIONS_PATH": str(ROOT / "playbooks" / "collections"), "ANSIBLE_LOCALHOST_WARNING": "false", "ANSIBLE_INVENTORY_UNPARSED_WARNING": "false", "ANSIBLE_RETRY_FILES_ENABLED": "false"}


class DefaultsTest(unittest.TestCase):
    def test_the_weight_is_cgroup_v2s_largest(self) -> None:
        self.assertEqual(DEFAULTS[WEIGHT], CGROUP_V2_MAX_WEIGHT)

    def test_the_reservation_is_a_quantity_in_millicores(self) -> None:
        self.assertRegex(DEFAULTS[RESERVED], r"^[1-9][0-9]*m$")

    def test_both_are_declared_in_the_argument_specs_with_the_same_defaults(self) -> None:
        self.assertEqual(SPECS[WEIGHT]["type"], "int")
        self.assertEqual(SPECS[WEIGHT]["default"], DEFAULTS[WEIGHT])
        self.assertEqual(SPECS[RESERVED]["type"], "str")
        self.assertEqual(SPECS[RESERVED]["default"], DEFAULTS[RESERVED])


@unittest.skipIf(shutil.which(ANSIBLE_PLAYBOOK) is None, "ansible-playbook is not installed")
class RoleTest(unittest.TestCase):
    def setUp(self) -> None:
        self.work = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.work)

    def check(self, **variables: Any) -> subprocess.CompletedProcess[str]:
        """Run the k3s CPU checks on one host, with ``variables`` as host variables."""
        inventory = self.work / "inventory.yml"
        inventory.write_text(yaml.safe_dump({"all": {"children": {"github_runner_cluster": {"hosts": {"node1": variables}}}}}))
        args = [ANSIBLE_PLAYBOOK, "-i", str(inventory), str(ROOT / "tests" / "cluster_versions" / "checks.yml"), "-e", "check_tasks=k3s_reserved"]
        return subprocess.run(args, capture_output=True, text=True, check=False, env=ansible_env(), cwd=self.work)

    def test_the_defaults_pass(self) -> None:
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_a_weight_in_cgroup_v2s_range_passes(self) -> None:
        for weight in (1, 100, "5000", CGROUP_V2_MAX_WEIGHT):
            with self.subTest(weight=weight):
                result = self.check(**{WEIGHT: weight})
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_a_weight_outside_cgroup_v2s_range_is_refused(self) -> None:
        for weight in (0, -1, CGROUP_V2_MAX_WEIGHT + 1, "abc", "1.5", "010", "", True):
            with self.subTest(weight=weight):
                result = self.check(**{WEIGHT: weight})
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("must be a whole number from 1 to 10000", result.stdout)

    def test_a_reservation_in_millicores_or_none_passes(self) -> None:
        for reserved in ("1m", "300m", "2000m", ""):
            with self.subTest(reserved=reserved):
                result = self.check(**{RESERVED: reserved})
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_a_reservation_that_is_not_millicores_is_refused(self) -> None:
        for reserved in ("0m", "1", "0.5", "1.5m", "abc", "300M", "010m", " 300m"):
            with self.subTest(reserved=reserved):
                result = self.check(**{RESERVED: reserved})
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("must be a positive whole number of millicores", result.stdout)

    def render_env(self, *extra: str) -> list[str]:
        env = self.work / "env"
        args = [ANSIBLE_PLAYBOOK, str(ROOT / "tests" / "cluster_versions" / "render_env.yml"), "-e", f"env_output={env}", "-e", "github_runner_cluster_dir=/srv/github-runner", *extra]
        result = subprocess.run(args, capture_output=True, text=True, check=False, env=ansible_env(), cwd=self.work)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return env.read_text().splitlines()

    def test_the_env_carries_both_by_default(self) -> None:
        lines = self.render_env()
        self.assertIn(f"K3S_CPU_WEIGHT={CGROUP_V2_MAX_WEIGHT}", lines)
        self.assertIn(f"K3S_KUBE_RESERVED_CPU={DEFAULTS[RESERVED]}", lines)

    def test_the_env_carries_the_values_set(self) -> None:
        lines = self.render_env("-e", f"{WEIGHT}=500", "-e", f"{RESERVED}=750m")
        self.assertIn("K3S_CPU_WEIGHT=500", lines)
        self.assertIn("K3S_KUBE_RESERVED_CPU=750m", lines)

    def test_the_env_names_no_reservation_when_it_is_empty(self) -> None:
        lines = self.render_env("-e", f"{RESERVED}=")
        self.assertEqual([line for line in lines if line.startswith("K3S_KUBE_RESERVED_CPU")], [])


class ComposeFileTest(unittest.TestCase):
    def test_only_the_server_service_takes_them(self) -> None:
        # Only the server's configuration hash changes with them, so applying them recreates the servers, one at a time behind tasks/server_recreate_check.yml, and never an agent and the runner jobs on it.
        services = yaml.safe_load(COMPOSE.read_text())["services"]
        # Not :?required, as K3S_JOIN_SERVER_URL is not: Compose validates every service's interpolation for every profile, and the stand-in .env files of other tests name only what they test. node-entrypoint.sh fails without it instead (CgroupTest).
        self.assertIn("K3S_CPU_WEIGHT=${K3S_CPU_WEIGHT:-}", services["k3s"]["environment"])
        self.assertIn("K3S_KUBE_RESERVED_CPU=${K3S_KUBE_RESERVED_CPU:-}", services["k3s"]["environment"])
        for name, service in services.items():
            if name != "k3s":
                with self.subTest(service=name):
                    self.assertEqual([entry for entry in service.get("environment", []) if "K3S_CPU_WEIGHT" in entry or "KUBE_RESERVED" in entry], [])


def function_source(name: str) -> str:
    """The definition of a shell function in the entrypoint, from its first line to the closing brace at the start of a line."""
    match = re.search(rf"^{name}\(\) \{{\n.*?^\}}\n", ENTRYPOINT.read_text(), re.MULTILINE | re.DOTALL)
    assert match is not None, f"{name} is not defined in node-entrypoint.sh"
    return match.group(0)


def clean_environment(**env: str) -> dict[str, str]:
    return {key: value for key, value in os.environ.items() if not key.startswith("K3S_")} | env


class ServerArgumentsTest(unittest.TestCase):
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
                function_source("set_kube_reserved_flags"),
                function_source(builder),
                "set_etcd_timing_flags",
                "set_api_port_flags",
                "set_kube_reserved_flags",
                f"{builder}",
                'printf "%s\\n" "$server_args"',
            ]
        )
        result = subprocess.run(["/bin/sh", "-c", script], capture_output=True, text=True, check=False, env=clean_environment(**env))
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.split()

    def test_the_script_calls_the_function_that_sets_the_flag(self) -> None:
        self.assertRegex(ENTRYPOINT.read_text(), re.compile(r"^set_kube_reserved_flags$", re.MULTILINE))

    def test_the_reservation_reaches_the_kubelet_on_the_mesh_and_off_it(self) -> None:
        for builder in ("mesh_server_args", "direct_server_args"):
            with self.subTest(builder=builder):
                self.assertIn("--kubelet-arg=kube-reserved=cpu=300m", self.server_args(builder, K3S_KUBE_RESERVED_CPU="300m"))

    def test_no_reservation_passes_no_kubelet_argument(self) -> None:
        for builder in ("mesh_server_args", "direct_server_args"):
            for env in ({}, {"K3S_KUBE_RESERVED_CPU": ""}):
                with self.subTest(builder=builder, env=env):
                    self.assertEqual([arg for arg in self.server_args(builder, **env) if "kubelet" in arg], [])

    def test_the_agent_command_line_does_not_take_it(self) -> None:
        agent_line = next(line for line in ENTRYPOINT.read_text().splitlines() if "k3s agent" in line)
        self.assertNotIn("kube_reserved", agent_line)


class CgroupTest(unittest.TestCase):
    """Runs enter_k3s_cgroup against a directory laid out like a container's cgroup v2 root."""

    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root)

    def run_function(self, **env: str) -> subprocess.CompletedProcess[str]:
        script = "\n".join(["set -u", function_source("enter_k3s_cgroup"), "enter_k3s_cgroup"])
        return subprocess.run(["/bin/sh", "-c", script], capture_output=True, text=True, check=False, env=clean_environment(K3S_CGROUP_ROOT=str(self.root), **env))

    def cgroup_v2_root(self) -> None:
        (self.root / "cgroup.controllers").write_text("cpuset cpu io memory pids\n")
        (self.root / "cgroup.procs").write_text("1\n17\n42\n")
        (self.root / "cgroup.subtree_control").write_text("")

    def test_it_moves_every_process_out_of_the_root_and_weights_their_cgroup(self) -> None:
        self.cgroup_v2_root()
        result = self.run_function(K3S_CPU_WEIGHT="10000")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.root / "init" / "cgroup.procs").read_text().split(), ["1", "17", "42"])
        self.assertEqual((self.root / "cgroup.subtree_control").read_text().split(), ["+cpuset", "+cpu", "+io", "+memory", "+pids"])
        self.assertEqual((self.root / "init" / "cpu.weight").read_text().strip(), "10000")

    def test_it_writes_the_weight_it_is_given(self) -> None:
        self.cgroup_v2_root()
        result = self.run_function(K3S_CPU_WEIGHT="250")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.root / "init" / "cpu.weight").read_text().strip(), "250")

    def test_without_a_weight_it_moves_the_processes_and_leaves_the_default_weight(self) -> None:
        # A server whose container predates the setting runs the new script with its old environment until the role recreates it, and must start k3s as before.
        self.cgroup_v2_root()
        for env in ({}, {"K3S_CPU_WEIGHT": ""}):
            with self.subTest(env=env):
                result = self.run_function(**env)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual((self.root / "init" / "cgroup.procs").read_text().split(), ["1", "17", "42"])
                self.assertFalse((self.root / "init" / "cpu.weight").exists())
                self.assertIn("K3S_CPU_WEIGHT is not set", result.stderr)

    def test_on_cgroup_v1_it_says_the_weight_is_not_applied_and_changes_nothing(self) -> None:
        result = self.run_function(K3S_CPU_WEIGHT="10000")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("cgroup v2", result.stderr)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_both_server_starts_enter_it_before_k3s_and_the_agent_does_not(self) -> None:
        text = ENTRYPOINT.read_text()
        self.assertIn("enter_k3s_cgroup", function_source("supervise_self_hosted"))
        server_case = text[text.index("case \"$role\" in\n  server)") :]
        server_branch = server_case[: server_case.index("  agent)")]
        agent_branch = server_case[server_case.index("  agent)") : server_case.index("  *)")]
        self.assertLess(server_branch.index("enter_k3s_cgroup"), server_branch.index("start_kubeconfig_publisher"))
        self.assertLess(server_branch.index("enter_k3s_cgroup"), server_branch.index("exec /bin/k3s server"))
        self.assertNotIn("enter_k3s_cgroup", agent_branch)


if __name__ == "__main__":
    unittest.main()
