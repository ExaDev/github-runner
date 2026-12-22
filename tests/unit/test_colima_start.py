"""Tests for files/colima-start.sh, which starts a Colima profile after ending a network bridge (socket_vmnet) that a killed VM of the same profile left behind. The bridge runs as root and keeps its pid file locked, so while it runs the bridge of the next start exits and Colima starts the VM without its network address. colima, ps and sudo are stand-ins on PATH, and the processes are the lines of a file, so nothing on the machine that runs the tests is read or ended; colima_vm.pl is the real one, on a fixture Lima instance."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

FILES = Path(__file__).resolve().parents[2] / "roles" / "github_runner_cluster" / "files"
# Above the largest pid Linux (2^22) and macOS (99998) give, so it never names a live process.
DEAD_PID = 2**22 + 1
BRIDGE = 4343

COLIMA = """#!/bin/sh
echo "colima $*" >> "$STUB_CALLS"
# Whether the bridge of an earlier VM still holds the pid file when this start needs it.
grep -q "socket_vmnet .*/node/daemon/vmnet.sock$" "$STUB_PROCESSES" && echo "bridge refused" >> "$STUB_CALLS"
exit "${STUB_START:-0}"
"""
PS = """#!/bin/sh
case "$*" in
  "-axww -o pid=,args=") cat "$STUB_PROCESSES" ;;
  "-axww -o args=") sed 's/^ *[0-9]* //' "$STUB_PROCESSES" ;;
  *) exit 1 ;;
esac
"""
# Ends the process a pid file names, as `pkill -F` does, unless the test has it refuse.
SUDO = """#!/bin/sh
echo "sudo $*" >> "$STUB_CALLS"
[ "$1 $2 $3" = "-n /usr/bin/pkill -F" ] && [ -z "$STUB_SUDO_REFUSES" ] || exit 1
sed "/^$(cat "$4") /d" "$STUB_PROCESSES" > "$STUB_PROCESSES.new" && mv "$STUB_PROCESSES.new" "$STUB_PROCESSES"
"""


class ColimaStart(unittest.TestCase):
    def setUp(self) -> None:
        self.work = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.work, True)
        self.bin, self.run_dir, self.home = self.work / "bin", self.work / "run", self.work / "colima"
        self.install = self.work / "install"
        for directory in (self.bin, self.run_dir, self.install):
            directory.mkdir()
        for name, body in (("colima", COLIMA), ("ps", PS), ("sudo", SUDO)):
            (self.bin / name).write_text(body)
            (self.bin / name).chmod(0o755)
        for name in ("colima-start.sh", "colima_vm.pl"):
            shutil.copy(FILES / name, self.install / name)
        self.instance = self.home / "_lima" / "colima-node"
        self.instance.mkdir(parents=True)
        (self.instance / "lima.yaml").write_text("vmType: vz\ncpus: 4\nmemory: 8GiB\n")
        self.vm_pid(DEAD_PID)
        self.processes, self.calls = self.work / "processes", self.work / "calls"
        self.pid_file = self.run_dir / "vmnet-node.pid"
        self.reset()

    def reset(self, *others: str, socket: str | None = None, pid_file: str | None = None) -> None:
        """The bridge of a killed VM of the profile node, with these other processes."""
        self.calls.write_text("")
        bridge = f"/opt/colima/bin/socket_vmnet --vmnet-mode bridged --pidfile {self.pid_file} {socket or f'{self.home}/node/daemon/vmnet.sock'}"
        self.processes.write_text("".join(f"{line}\n" for line in ("1 /sbin/launchd", f"{BRIDGE} {bridge}", *others)))
        self.pid_file.write_text(pid_file if pid_file is not None else f"{BRIDGE}\n")

    def vm_pid(self, pid: int) -> None:
        (self.instance / "vz.pid").write_text(f"{pid}\n")

    def start(self, *arguments: str, **overrides: str) -> subprocess.CompletedProcess[str]:
        env = {"PATH": f"{self.bin}:/usr/bin:/bin", "HOME": str(self.work), "COLIMA_HOME": str(self.home), "COLIMA_BRIDGE_PID_DIR": str(self.run_dir), "COLIMA_BRIDGE_GRACE": "1", "STUB_CALLS": str(self.calls), "STUB_PROCESSES": str(self.processes), **overrides}
        return subprocess.run(["/bin/bash", str(self.install / "colima-start.sh"), *(arguments or ("node",))], env=env, capture_output=True, text=True, check=False, timeout=60)

    def called(self) -> list[str]:
        return self.calls.read_text().splitlines()

    def assert_bridge_left(self) -> None:
        self.assertEqual([call for call in self.called() if call.startswith("sudo")], [])
        self.assertIn(f"{BRIDGE} ", self.processes.read_text())

    def test_the_bridge_a_killed_vm_left_is_ended_before_the_start(self) -> None:
        result = self.start("node", "--memory", "8")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.called(), [f"sudo -n /usr/bin/pkill -F {self.pid_file}", "colima start --profile node --activate=false --memory 8"])
        self.assertIn(f"pid {BRIDGE}", result.stderr)

    def test_the_bridge_of_a_running_vm_is_left_alone(self) -> None:
        self.vm_pid(os.getpid())
        self.assertEqual(self.start().returncode, 0)
        self.assert_bridge_left()

    def test_a_vm_whose_pid_file_is_gone_but_whose_host_agent_runs_counts_as_running(self) -> None:
        (self.instance / "vz.pid").unlink()
        self.reset(f"77 /opt/homebrew/bin/limactl hostagent --pidfile {self.instance}/ha.pid --socket {self.instance}/ha.sock colima-node")
        self.start()
        self.assert_bridge_left()

    def test_the_bridge_of_a_start_that_is_under_way_is_left_alone(self) -> None:
        # Its VM does not run yet, so nothing else tells this bridge from a leftover.
        self.reset("77 colima start --profile node --activate=false")
        self.start()
        self.assert_bridge_left()

    def test_another_profiles_bridge_is_left_alone(self) -> None:
        self.reset(socket=f"{self.home}/other/daemon/vmnet.sock")
        self.start()
        self.assert_bridge_left()

    def test_a_pid_file_that_names_any_other_process_ends_nothing(self) -> None:
        # One left from before a reboot can name anything, and pkill would end that as root.
        for pid_file in ("1\n", "", "x\n", "99\n"):
            with self.subTest(pid_file=pid_file):
                self.reset("99 /usr/bin/other", pid_file=pid_file)
                self.start()
                self.assert_bridge_left()

    def test_a_vm_that_cannot_be_read_ends_nothing_and_is_still_started(self) -> None:
        (self.instance / "lima.yaml").write_text("memory: lots\n")
        self.start()
        self.assert_bridge_left()
        self.assertIn("colima start --profile node --activate=false", self.called())

    def test_with_no_bridge_or_no_pid_file_it_only_starts(self) -> None:
        self.processes.write_text("1 /sbin/launchd\n")
        self.pid_file.unlink()
        result = self.start()
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        self.assertEqual(self.called(), ["colima start --profile node --activate=false"])

    def test_a_bridge_that_cannot_be_ended_is_reported_and_the_vm_is_started(self) -> None:
        result = self.start(STUB_SUDO_REFUSES="1")
        self.assertIn("still runs", result.stderr)
        self.assertIn("colima start --profile node --activate=false", self.called())

    def test_the_starts_own_exit_status_is_kept(self) -> None:
        self.assertEqual(self.start(STUB_START="3").returncode, 3)

    def test_it_says_whether_the_profile_is_being_started_and_starts_nothing(self) -> None:
        for command, expected in (("colima start --profile node --activate=false", 0), ("/opt/homebrew/bin/colima start node --memory 8", 0), ("colima -p node --verbose start", 0), ("colima restart --profile=node", 0), ("colima start --profile other", 1), ("colima start", 1), ("colima daemon start node --vmnet", 1), ("vim colima start --profile node", 1)):
            with self.subTest(command=command):
                self.reset(f"77 {command}")
                self.assertEqual(self.start("--being-started", "node").returncode, expected)
                self.assertEqual(self.called(), [])

    def test_misuse_starts_nothing(self) -> None:
        self.assertEqual(self.start("").returncode, 2)
        self.assertEqual(self.called(), [])


if __name__ == "__main__":
    unittest.main()
