"""Tests for the memory a server's kubelet keeps out of the node's allocatable for k3s and for what else shares its machine: that the scheduler never admits more runner pods onto an etcd voter than fit beside k3s, the defaults and their argument specs, the checks in tasks/k3s_reserved.yml, the server's .env, the Compose file, the kubelet arguments node-entrypoint.sh passes and a native server's configuration."""

from __future__ import annotations

import math
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from decimal import Decimal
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

KUBE_RESERVED = "github_runner_cluster_k3s_kube_reserved_memory"
SYSTEM_RESERVED = "github_runner_cluster_k3s_system_reserved_memory"
MIB = 1024**2
GIB = 1024**3
# The most memory k3s's resource profiling measured a server with a workload and embedded etcd using: 1613 M on a Pi 4B, 1606 M on an Intel 8375C (https://docs.k3s.io/reference/resource-profiling, "K3s Server with a Workload"). Taken as decimal megabytes here, the smaller reading, so a reservation must cover it whichever unit the page meant.
K3S_SERVER_PEAK_BYTES = 1613 * 1000**2
_QUANTITY = re.compile(r"^([1-9][0-9]*)(Ki|Mi|Gi)$")
_UNITS = {"Ki": 1024, "Mi": MIB, "Gi": GIB}


def quantity_bytes(value: str) -> int:
    match = _QUANTITY.match(value)
    assert match is not None, f"{value!r} is not a quantity in Ki, Mi or Gi"
    return int(match.group(1)) * _UNITS[match.group(2)]


def function_source(name: str) -> str:
    """The definition of a shell function in the entrypoint, from its first line to the closing brace at the start of a line."""
    match = re.search(rf"^{name}\(\) \{{\n.*?^\}}\n", ENTRYPOINT.read_text(), re.MULTILINE | re.DOTALL)
    assert match is not None, f"{name} is not defined in node-entrypoint.sh"
    return match.group(0)


def kubelet_flags(**env: str) -> list[str]:
    """The kubelet arguments set_kube_reserved_flags gives a server's k3s, with env as the container's environment."""
    script = "\n".join(["set -eu", function_source("set_kube_reserved_flags"), "set_kube_reserved_flags", 'printf "%s\\n" "$kube_reserved_flags"'])
    clean = {key: value for key, value in os.environ.items() if not key.startswith("K3S_")} | env
    result = subprocess.run(["/bin/sh", "-c", script], capture_output=True, text=True, check=True, env=clean)
    return result.stdout.split()


def reserved_bytes(flags: list[str]) -> int:
    """The memory the kubelet arguments keep out of allocatable, kube-reserved and system-reserved together."""
    total = 0
    for flag in flags:
        match = re.fullmatch(r"--kubelet-arg=(kube|system)-reserved=(.*)", flag)
        if match is None:
            continue
        for entry in match.group(2).split(","):
            resource, _, amount = entry.partition("=")
            if resource == "memory":
                total += quantity_bytes(amount)
    return total


class VoterAdmissionTest(unittest.TestCase):
    """The class this reservation exists for: on every etcd voter, the runner pods the scheduler admits (allocatable memory, capacity less what the kubelet reserves, less the system pods' requests, over a pod's request) never exceed the pods that fit beside k3s at its measured peak and whatever else shares the VM.

    Swept across VM sizes and pod requests, with the role's own default reservation as node-entrypoint.sh passes it, and with a host that runs other containers beside k3s reserving their measured peak through system-reserved."""

    VM_GIB = [Decimal(n) / 4 for n in range(8, 257)]  # 2 GiB to 64 GiB in quarter steps
    POD_REQUEST_MIB = (512, 1024, 2048, 3072, 4096, 7168)
    # The requests of the system pods a k3s server runs (CoreDNS, metrics-server, local-path), as a live server's describe output sums them.
    SYSTEM_POD_REQUESTS_BYTES = 140 * MIB
    # What else a host may run in the VM, outside Kubernetes, and reserve through system-reserved.
    CO_RESIDENT_BYTES = (0, 800 * MIB)

    def admitted_and_fits(self, vm_bytes: int, pod_bytes: int, co_resident: int) -> tuple[int, int]:
        env = {"K3S_KUBE_RESERVED_MEMORY": DEFAULTS[KUBE_RESERVED]}
        if co_resident:
            env["K3S_SYSTEM_RESERVED_MEMORY"] = f"{math.ceil(co_resident / MIB)}Mi"
        allocatable = vm_bytes - reserved_bytes(kubelet_flags(**env))
        admitted = max(0, (allocatable - self.SYSTEM_POD_REQUESTS_BYTES) // pod_bytes)
        fits = max(0, (vm_bytes - K3S_SERVER_PEAK_BYTES - co_resident - self.SYSTEM_POD_REQUESTS_BYTES) // pod_bytes)
        return admitted, fits

    def test_the_scheduler_never_admits_more_pods_than_fit_beside_k3s(self) -> None:
        overcommitted = []
        for vm_gib in self.VM_GIB:
            for pod_mib in self.POD_REQUEST_MIB:
                for co_resident in self.CO_RESIDENT_BYTES:
                    admitted, fits = self.admitted_and_fits(int(vm_gib * GIB), pod_mib * MIB, co_resident)
                    if admitted > fits:
                        overcommitted.append(f"{vm_gib}GiB VM, {pod_mib}Mi pods, {co_resident // MIB}Mi beside k3s: admits {admitted}, fits {fits}")
        self.assertEqual(overcommitted, [])

    def test_a_14_gib_voter_with_800_mib_beside_k3s_admits_three_3_gib_pods_and_an_8_gib_one_admits_one(self) -> None:
        # The figures a 14 GiB Colima VM reports (13.65Gi allocatable with no reservation), and the 8 GiB it may shrink to (about 7.65Gi).
        for vm_bytes, expected in ((14309272 * 1024, 3), (int(Decimal("7.65") * GIB), 1)):
            with self.subTest(vm_bytes=vm_bytes):
                admitted, fits = self.admitted_and_fits(vm_bytes, 3 * GIB, 800 * MIB)
                self.assertEqual((admitted, fits), (expected, expected))


class DefaultsTest(unittest.TestCase):
    def test_the_k3s_reservation_covers_the_profiled_server_peak(self) -> None:
        self.assertGreaterEqual(quantity_bytes(DEFAULTS[KUBE_RESERVED]), K3S_SERVER_PEAK_BYTES)

    def test_nothing_else_is_reserved_by_default(self) -> None:
        self.assertEqual(DEFAULTS[SYSTEM_RESERVED], "")

    def test_both_are_declared_in_the_argument_specs_with_the_same_defaults(self) -> None:
        for name in (KUBE_RESERVED, SYSTEM_RESERVED):
            with self.subTest(name=name):
                self.assertEqual(SPECS[name]["type"], "str")
                self.assertEqual(SPECS[name]["default"], DEFAULTS[name])


class KubeletArgumentsTest(unittest.TestCase):
    def test_cpu_and_memory_go_in_one_kube_reserved_argument(self) -> None:
        # The kubelet takes the whole kube-reserved map from the last flag naming it, so two would drop the first's resource.
        flags = kubelet_flags(K3S_KUBE_RESERVED_CPU="300m", K3S_KUBE_RESERVED_MEMORY="1613Mi", K3S_SYSTEM_RESERVED_MEMORY="800Mi")
        self.assertEqual(flags, ["--kubelet-arg=kube-reserved=cpu=300m,memory=1613Mi", "--kubelet-arg=system-reserved=memory=800Mi"])

    def test_each_reservation_is_passed_alone(self) -> None:
        self.assertEqual(kubelet_flags(K3S_KUBE_RESERVED_MEMORY="1613Mi"), ["--kubelet-arg=kube-reserved=memory=1613Mi"])
        self.assertEqual(kubelet_flags(K3S_KUBE_RESERVED_CPU="300m"), ["--kubelet-arg=kube-reserved=cpu=300m"])
        self.assertEqual(kubelet_flags(K3S_SYSTEM_RESERVED_MEMORY="800Mi"), ["--kubelet-arg=system-reserved=memory=800Mi"])
        self.assertEqual(kubelet_flags(K3S_KUBE_RESERVED_MEMORY="", K3S_SYSTEM_RESERVED_MEMORY=""), [])


class ComposeFileTest(unittest.TestCase):
    def test_only_the_server_service_takes_them(self) -> None:
        services = yaml.safe_load(COMPOSE.read_text())["services"]
        self.assertIn("K3S_KUBE_RESERVED_MEMORY=${K3S_KUBE_RESERVED_MEMORY:-}", services["k3s"]["environment"])
        self.assertIn("K3S_SYSTEM_RESERVED_MEMORY=${K3S_SYSTEM_RESERVED_MEMORY:-}", services["k3s"]["environment"])
        for name, service in services.items():
            if name != "k3s":
                with self.subTest(service=name):
                    self.assertEqual([entry for entry in service.get("environment", []) if "RESERVED_MEMORY" in entry], [])


def ansible_env() -> dict[str, str]:
    return {**os.environ, "ANSIBLE_COLLECTIONS_PATH": str(ROOT / "playbooks" / "collections"), "ANSIBLE_LOCALHOST_WARNING": "false", "ANSIBLE_INVENTORY_UNPARSED_WARNING": "false", "ANSIBLE_RETRY_FILES_ENABLED": "false"}


@unittest.skipIf(shutil.which(ANSIBLE_PLAYBOOK) is None, "ansible-playbook is not installed")
class RoleTest(unittest.TestCase):
    def setUp(self) -> None:
        self.work = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.work)

    def check(self, **variables: Any) -> subprocess.CompletedProcess[str]:
        inventory = self.work / "inventory.yml"
        inventory.write_text(yaml.safe_dump({"all": {"children": {"github_runner_cluster": {"hosts": {"node1": variables}}}}}))
        args = [ANSIBLE_PLAYBOOK, "-i", str(inventory), str(ROOT / "tests" / "cluster_versions" / "checks.yml"), "-e", "check_tasks=k3s_reserved"]
        return subprocess.run(args, capture_output=True, text=True, check=False, env=ansible_env(), cwd=self.work)

    def test_quantities_or_none_pass(self) -> None:
        for name in (KUBE_RESERVED, SYSTEM_RESERVED):
            for value in ("1Ki", "1613Mi", "2Gi", ""):
                with self.subTest(name=name, value=value):
                    result = self.check(**{name: value})
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_anything_else_is_refused(self) -> None:
        for name in (KUBE_RESERVED, SYSTEM_RESERVED):
            for value in ("0Mi", "1613", "1.5Gi", "1613M", "1613MB", "abc", " 1Gi", "01Gi"):
                with self.subTest(name=name, value=value):
                    result = self.check(**{name: value})
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn("must be a positive whole number of Ki, Mi or Gi", result.stdout)

    def render_env(self, *extra: str) -> list[str]:
        env = self.work / "env"
        args = [ANSIBLE_PLAYBOOK, str(ROOT / "tests" / "cluster_versions" / "render_env.yml"), "-e", f"env_output={env}", "-e", "github_runner_cluster_dir=/srv/github-runner", *extra]
        result = subprocess.run(args, capture_output=True, text=True, check=False, env=ansible_env(), cwd=self.work)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return env.read_text().splitlines()

    def test_the_env_carries_the_k3s_reservation_by_default_and_nothing_else(self) -> None:
        lines = self.render_env()
        self.assertIn(f"K3S_KUBE_RESERVED_MEMORY={DEFAULTS[KUBE_RESERVED]}", lines)
        self.assertEqual([line for line in lines if line.startswith("K3S_SYSTEM_RESERVED_MEMORY")], [])

    def test_the_env_carries_the_values_set_and_none_when_empty(self) -> None:
        lines = self.render_env("-e", f"{KUBE_RESERVED}=2Gi", "-e", f"{SYSTEM_RESERVED}=800Mi")
        self.assertIn("K3S_KUBE_RESERVED_MEMORY=2Gi", lines)
        self.assertIn("K3S_SYSTEM_RESERVED_MEMORY=800Mi", lines)
        self.assertEqual([line for line in self.render_env("-e", f"{KUBE_RESERVED}=") if line.startswith("K3S_KUBE_RESERVED_MEMORY")], [])


if __name__ == "__main__":
    unittest.main()
