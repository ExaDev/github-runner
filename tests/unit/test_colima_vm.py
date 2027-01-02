"""Tests for roles/github_runner_cluster/files/colima_vm.pl, which reads a Colima profile's VM (running or not, vCPUs, memory) from its Lima instance files under a fixture COLIMA_HOME. A `colima` that hangs is first on PATH throughout, as on a host whose Lima host agent stopped answering, so a reading that went through colima would hang instead of answering."""

from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
READER = ROOT / "roles" / "github_runner_cluster" / "files" / "colima_vm.pl"
GIB = 1024**3
# Above the largest pid Linux (2^22) and macOS (99998) give, so it never names a live process.
DEAD_PID = 2**22 + 1
HUNG_COLIMA = "#!/bin/sh\necho \"colima $*\" >> \"$STUB_CALLS\"\nexec sleep 30\n"


class ColimaVmReader(unittest.TestCase):
    def setUp(self) -> None:
        self.work = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.work, True)
        self.home = self.work / "colima"
        self.bin = self.work / "bin"
        self.bin.mkdir()
        colima = self.bin / "colima"
        colima.write_text(HUNG_COLIMA)
        colima.chmod(colima.stat().st_mode | stat.S_IXUSR)
        self.calls = self.work / "calls"
        self.calls.touch()

    def instance(self, name: str = "colima", lima_yaml: str = "vmType: vz\ncpus: 4\nmemory: 8GiB\n", **pid_files: int) -> Path:
        directory = self.home / "_lima" / name
        directory.mkdir(parents=True)
        (directory / "lima.yaml").write_text(lima_yaml)
        for file, pid in pid_files.items():
            (directory / f"{file}.pid").write_text(f"{pid}\n")
        return directory

    def read(self, profile: str, **env: str) -> subprocess.CompletedProcess[str]:
        environment = {"PATH": f"{self.bin}:/usr/bin:/bin", "HOME": str(self.work), "COLIMA_HOME": str(self.home), "STUB_CALLS": str(self.calls), **env}
        # Well under the stand-in colima's sleep, so a reading that went through it fails here instead of passing late.
        return subprocess.run(["perl", str(READER), profile], env=environment, capture_output=True, text=True, check=False, timeout=10)

    def vm(self, profile: str, **env: str) -> dict[str, Any]:
        result = self.read(profile, **env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.calls.read_text(), "", "colima was called")
        return json.loads(result.stdout)

    def test_a_vm_whose_vz_pid_names_a_live_process_is_running_with_the_size_it_started_with(self) -> None:
        self.instance(vz=os.getpid())
        self.assertEqual(self.vm("default"), {"name": "default", "status": "Running", "cpus": 4, "memory": 8 * GIB, "address": None, "mounts": []})

    def test_a_qemu_vm_counts_as_running_too(self) -> None:
        self.instance("colima-node", qemu=os.getpid())
        self.assertEqual(self.vm("node")["status"], "Running")

    def test_a_pid_file_naming_no_live_process_is_stopped(self) -> None:
        # A pid file left from before a reboot or a crash.
        self.instance("colima-node", vz=DEAD_PID)
        self.assertEqual(self.vm("node")["status"], "Stopped")

    def test_an_instance_without_a_pid_file_is_stopped(self) -> None:
        self.instance("colima-node")
        self.assertEqual(self.vm("node")["status"], "Stopped")

    def test_a_named_profile_is_read_from_its_own_instance(self) -> None:
        self.instance("colima", "cpus: 8\nmemory: 16GiB\n", vz=os.getpid())
        self.instance("colima-node", "cpus: 2\nmemory: 4GiB\n")
        self.assertEqual(self.vm("node"), {"name": "node", "status": "Stopped", "cpus": 2, "memory": 4 * GIB, "address": None, "mounts": []})

    def configured(self, network: str, profile: str = "node") -> None:
        """The profile's own configuration, which `colima start` reads, with this network block."""
        directory = self.home / profile
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "colima.yaml").write_text(f"cpu: 4\nkubernetes:\n  address: true\nnetwork:\n{network}forwardAgent: false\n")

    def test_a_profile_set_for_an_address_whose_vm_was_started_without_the_interface_that_carries_it_has_none(self) -> None:
        # What Colima writes when its network bridge did not start: only Lima's user-mode network.
        self.instance("colima-node", "vmType: vz\ncpus: 4\nmemory: 8GiB\nnetworks:\n    - lima: user-v2\n", vz=os.getpid())
        self.configured("  # Assign an address.\n  address: true\n  mode: bridged\n  interface: en0\n")
        self.assertIs(self.vm("node")["address"], False)

    def test_a_vm_with_that_interface_has_its_address(self) -> None:
        for network in ("socket: /colima/node/daemon/vmnet.sock\n      interface: col0", "vzNAT: true\n      interface: \"col0\""):
            with self.subTest(network=network):
                shutil.rmtree(self.home, True)
                self.instance("colima-node", f"cpus: 4\nmemory: 8GiB\nnetworks:\n    - lima: user-v2\n    - {network}\n      metric: 100\n", vz=os.getpid())
                self.configured("  address: true\n  mode: bridged\n")
                self.assertIs(self.vm("node")["address"], True)

    def test_a_profile_set_for_no_address_says_nothing_of_one(self) -> None:
        # Another block's address, kubernetes' here, is not the network's.
        self.instance("colima-node", vz=os.getpid())
        self.configured("  address: false\n  mode: shared\n")
        self.assertIsNone(self.vm("node")["address"])

    def test_a_profile_without_an_instance_prints_nothing(self) -> None:
        self.instance(vz=os.getpid())
        result = self.read("node")
        self.assertEqual((result.returncode, result.stdout), (0, ""))

    def test_the_home_is_colima_under_the_users_home_without_colima_home(self) -> None:
        self.home = self.work / ".colima"
        self.instance(vz=os.getpid())
        self.assertEqual(self.vm("default", COLIMA_HOME="")["status"], "Running")

    def test_memory_is_read_in_every_unit_lima_takes(self) -> None:
        for written, expected in (("14336MiB", 14 * GIB), ('"4GiB"', 4 * GIB), ("4G", 4 * GIB), ("4gb", 4 * GIB), ("1.5GiB", 3 * GIB // 2), ("2097152k", 2 * GIB), ("1073741824", GIB)):
            with self.subTest(written=written):
                shutil.rmtree(self.home, ignore_errors=True)
                self.instance(lima_yaml=f"cpus: 2\nmemory: {written}\n")
                self.assertEqual(self.vm("default")["memory"], expected)

    def test_the_size_is_lima_yamls_not_the_profile_configurations(self) -> None:
        # colima start given new sizes while the VM runs writes them to colima.yaml and leaves the running VM, and lima.yaml, as they were.
        directory = self.instance(lima_yaml="cpus: 2\nmemory: 4GiB\n", vz=os.getpid())
        (self.home / "default").mkdir(parents=True)
        (self.home / "default" / "colima.yaml").write_text("cpus: 8\nmemory: 16\n")
        (directory / "colima.yaml").write_text("cpus: 8\nmemory: 16\n")
        vm = self.vm("default")
        self.assertEqual((vm["cpus"], vm["memory"]), (2, 4 * GIB))

    def test_the_shared_folders_are_read_as_lima_writes_them(self) -> None:
        self.instance(lima_yaml='cpus: 4\nmounts:\n    - location: "~"\n      writable: true\n    - location: /Users/example/data/\n      mountPoint: /Users/example/data/\n    - writable: false\n      location: /opt/example\nmountType: virtiofs\nmemory: 8GiB\n')
        self.assertEqual(self.vm("default")["mounts"], [{"location": "~", "mountPoint": "", "writable": True}, {"location": "/Users/example/data/", "mountPoint": "/Users/example/data/", "writable": False}, {"location": "/opt/example", "mountPoint": "", "writable": False}])

    def test_a_path_lima_had_to_quote_is_read_whole(self) -> None:
        paths = ["/Users/example/a # b", "/Users/example/it's", '/Users/example/say "x"', "/Users/example/a, b", "/Users/example/back\\slash"]
        written = ["'/Users/example/a # b'", "'/Users/example/it''s'", '"/Users/example/say \\"x\\""', "/Users/example/a, b # a comment", '"/Users/example/back\\\\slash"']
        self.instance(lima_yaml="cpus: 4\nmemory: 8GiB\nmounts:\n" + "".join(f"    - location: {text}\n" for text in written))
        self.assertEqual([mount["location"] for mount in self.vm("default")["mounts"]], paths)

    def test_only_top_level_keys_count(self) -> None:
        self.instance(lima_yaml="cpus: 3\nmemory: 6GiB\nvmOpts:\n  qemu:\n    cpus: 9\n    memory: 1GiB\n")
        vm = self.vm("default")
        self.assertEqual((vm["cpus"], vm["memory"]), (3, 6 * GIB))

    def test_a_lima_yaml_without_sizes_gives_null(self) -> None:
        self.instance(lima_yaml="vmType: vz\n")
        vm = self.vm("default")
        self.assertEqual((vm["cpus"], vm["memory"]), (None, None))

    def test_a_size_lima_would_not_take_fails_naming_the_file(self) -> None:
        for lima_yaml in ("cpus: two\nmemory: 4GiB\n", "cpus: 2\nmemory: lots\n"):
            with self.subTest(lima_yaml=lima_yaml):
                shutil.rmtree(self.home, ignore_errors=True)
                self.instance(lima_yaml=lima_yaml)
                result = self.read("default")
                self.assertEqual(result.returncode, 2)
                self.assertIn("lima.yaml", result.stderr)

    def test_a_profile_is_required(self) -> None:
        self.assertEqual(self.read("").returncode, 2)


if __name__ == "__main__":
    unittest.main()
