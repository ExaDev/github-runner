"""Tests for files/colima-watchdog.sh, which restarts a Colima VM whose container runtime stopped answering: when it acts, when it leaves the VM alone, and the cap and backoff on restarts. docker, colima and ps are stand-ins on PATH whose answers each test sets through STUB_* variables; run_bounded.pl and colima_vm.pl are the real ones. The VM is a fixture Lima instance under COLIMA_HOME, and the stand-in colima's `list` hangs, as it does while the VM's Lima host agent does not answer, so the profile's state has to come from the instance files."""

from __future__ import annotations

import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from docker_context_store import read_contexts, write_contexts

ROOT = Path(__file__).resolve().parents[2]
FILES = ROOT / "roles" / "github_runner_cluster" / "files"
PROFILE = "node"
SOCKET = "unix://{home}/node/docker.sock"
# Above the largest pid Linux (2^22) and macOS (99998) give, so it never names a live process.
DEAD_PID = 2**22 + 1
HOST_AGENT = "20:00:00 /opt/homebrew/bin/limactl hostagent --pidfile ha.pid --socket ha.sock colima-node"

DOCKER = """#!/bin/sh
case "$1 $2" in
  "info --format") exit "${STUB_DOCKER_INFO:-1}" ;;
  "context show") echo "${DOCKER_CONTEXT:-colima-node}" ;;
  "context inspect") printf '%s\\n' "$STUB_ENDPOINT" ;;
  "ps -q") case "$*" in *"service=${STUB_SERVICE:-k3s}"*) case "$*" in *"service=${STUB_SERVICE:-k3s} "*|*"service=${STUB_SERVICE:-k3s}") echo node-id ;; esac ;; esac ;;
  "restart node-id") echo "docker restart node-id" >> "$STUB_CALLS"; exit "${STUB_RESTART:-0}" ;;
  "exec node-id")
    case "$3" in
      kubectl) [ "${STUB_ANNOTATE:-0}" = 0 ] || exit "$STUB_ANNOTATE"; shift 3; printf '%s\n' "$*" >> "$STUB_REPORTS" ;;
      iptables) [ "${STUB_RULES-present}" = unreadable ] && exit 1; [ "${STUB_RULES-present}" = present ] && echo "-N KUBE-SVC-NPX46M4PTMTKRN6Y" || echo "-P PREROUTING ACCEPT" ;;
      df) [ -n "$STUB_USED_KIB" ] && printf 'Filesystem 1024-blocks Used Available Capacity Mounted on\\n/dev/vdb1 123731968 %s 1 50%% /var/lib/rancher/k3s\\n' "$STUB_USED_KIB" ;;
      crictl) echo "docker $*" >> "$STUB_CALLS"; printf '%s' "${STUB_PRUNED:-}" ;;
    esac ;;
esac
"""
COLIMA = """#!/bin/sh
echo "colima $*" >> "$STUB_CALLS"
case "$1" in
  list) exec sleep 30 ;;
  ssh) exec sleep 30 ;;
  stop) "$STUB_PYTHON" "$STUB_CONTEXT_STORE" stop colima-node; case "$*" in *--force*) [ "${STUB_FORCE:-}" = hang ] && exec sleep 30; exit 0 ;; *) exit "${STUB_STOP:-0}" ;; esac ;;
  start) [ "${STUB_START:-0}" = 0 ] || exit "$STUB_START"; "$STUB_PYTHON" "$STUB_CONTEXT_STORE" start colima-node ;;
esac
"""
# `limactl shell --workdir / <instance> <command>`, logged apart from the other calls. The mount table is read by running the script's own program on a stand-in for /proc/mounts; the read of the probe directory answers as STUB_MOUNT_READ says.
LIMACTL = """#!/bin/sh
# One line a call, whatever its arguments hold.
printf 'LIMA_HOME=%s %s' "$LIMA_HOME" "$*" | tr '\\n' ' ' >> "$STUB_LIMACTL_CALLS"; echo >> "$STUB_LIMACTL_CALLS"
shift 4
case "$1" in
  true) [ "${STUB_GUEST:-1}" = hang ] && exec sleep 30; exit "${STUB_GUEST:-1}" ;;
  awk) [ "${STUB_GUEST_ENTRY:-}" = hang ] && exec sleep 30; exec /usr/bin/awk "$2" "$3" "$4" "$STUB_MOUNTS" ;;
  flock) [ "${STUB_MOUNT_READ:-0}" = hang ] && exec sleep 30; exit "${STUB_MOUNT_READ:-0}" ;;
esac
exit 99
"""
# The host agent for `ps -p`, and every process for `ps -axww`: the lines of the file $STUB_PROCESSES, as "<pid> <command line>".
PS = """#!/bin/sh
case "$*" in
  "-axww -o pid=,args=") cat "$STUB_PROCESSES" ;;
  "-axww -o args=") sed 's/^ *[0-9]* //' "$STUB_PROCESSES" ;;
  *) printf '%s\\n' "$STUB_PS" ;;
esac
"""


class Watchdog(unittest.TestCase):
    def setUp(self) -> None:
        self.work = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.work, True)
        self.bin = self.work / "bin"
        self.bin.mkdir()
        for name, body in (("docker", DOCKER), ("colima", COLIMA), ("ps", PS), ("limactl", LIMACTL)):
            path = self.bin / name
            path.write_text(body)
            path.chmod(path.stat().st_mode | stat.S_IXUSR)
        self.install = self.work / "install"
        self.install.mkdir()
        for name in ("colima-watchdog.sh", "run_bounded.pl", "colima_vm.pl", "colima-start.sh"):
            shutil.copy(FILES / name, self.install / name)
        self.state = self.work / "state"
        # The user's Docker CLI configuration, which `colima stop` and `colima start` change as docker_context_store.py describes.
        self.docker_config = self.work / "docker-config"
        write_contexts(self.docker_config, "colima-node", "colima-node", "desktop-linux")
        self.home = self.work / "colima"
        self.instance = self.home / "_lima" / "colima-node"
        self.instance.mkdir(parents=True)
        (self.instance / "ha.pid").write_text("4242\n")
        (self.instance / "lima.yaml").write_text("vmType: vz\ncpus: 4\nmemory: 8GiB\n")
        # The VM's process: the test's own, which lives as long as the test does.
        (self.instance / "vz.pid").write_text(f"{os.getpid()}\n")
        # What the watchdog wrote on its Node, one kubectl command line each.
        self.annotations = self.work / "annotations"
        self.annotations.touch()
        self.calls = self.work / "calls"
        self.calls.touch()
        self.limactl = self.work / "limactl-calls"
        self.limactl.touch()
        # The small directory the mount check reads, in the cluster directory under the home.
        self.probe = self.work / ".github-runner" / "mount-probe"
        self.probe.mkdir(parents=True)
        # The one it reads when the cluster directory is outside what the VM mounts.
        self.home_probe = self.work / ".local" / "share" / "mount-probe"
        self.home_probe.mkdir(parents=True)
        self.mounts = self.work / "mounts"
        self.mounts.write_text(f"rootfs / ext4 rw 0 0\nmount0 {self.work} virtiofs rw 0 0\n")
        self.processes = self.work / "processes"
        self.processes.write_text("1 /sbin/launchd\n")

    def run_watchdog(self, **overrides: str) -> subprocess.CompletedProcess[str]:
        env = {
            "PATH": f"{self.bin}:/usr/bin:/bin",
            "HOME": str(self.work),
            "COLIMA_HOME": str(self.home),
            "WATCHDOG_PROFILE": PROFILE,
            "COLIMA_BRIDGE_PID_DIR": str(self.work / "bridge-pids"),
            "WATCHDOG_STATE_DIR": str(self.state),
            "WATCHDOG_MOUNT_PROBES": f"{self.probe}:{self.home_probe}",
            "WATCHDOG_PROBE_TIMEOUT": "5",
            "WATCHDOG_KILL_GRACE": "1",
            "STUB_CALLS": str(self.calls),
            "STUB_REPORTS": str(self.annotations),
            "STUB_LIMACTL_CALLS": str(self.limactl),
            "STUB_MOUNTS": str(self.mounts),
            "STUB_PYTHON": sys.executable,
            "STUB_CONTEXT_STORE": str(Path(__file__).resolve().parent / "docker_context_store.py"),
            "DOCKER_CONFIG": str(self.docker_config),
            "STUB_PS": HOST_AGENT,
            "STUB_PROCESSES": str(self.processes),
            "STUB_ENDPOINT": SOCKET.format(home=self.home),
            **overrides,
        }
        return subprocess.run(["/bin/bash", str(self.install / "colima-watchdog.sh")], env=env, capture_output=True, text=True, check=False, timeout=60)

    def run_until_acting(self, **overrides: str) -> subprocess.CompletedProcess[str]:
        """Run enough times for the failure threshold to be reached, and return the last run."""
        for _ in range(2):
            self.assertEqual(self.run_watchdog(**overrides).returncode, 0)
        return self.run_watchdog(**overrides)

    def colima_calls(self) -> list[str]:
        return self.calls.read_text().splitlines()

    def reports(self) -> list[str]:
        """The values of the Node annotation the watchdog wrote, oldest first."""
        return [line.partition("colima-watchdog=")[2].removesuffix(" --overwrite") for line in self.annotations.read_text().splitlines()]

    def list_calls(self) -> list[str]:
        return [line for line in self.calls.read_text().splitlines() if line.startswith(("colima list", "colima status"))]

    def restarts(self) -> list[int]:
        return [int(line) for line in (self.state / "restarts").read_text().split()]

DU = """#!/bin/sh
printf '%s\\t%s\\n' "$STUB_ALLOCATED_KIB" "$2"
"""
DF = """#!/bin/sh
printf 'Filesystem 1024-blocks Used Available Capacity Mounted on\\n/dev/disk3s5 971350180 900000000 %s 98%% /System/Volumes/Data\\n' "$STUB_FREE_KIB"
"""
GIB_KIB = 1024**2


class NodeStorage(Watchdog):
    """The healthy runtime's storage check: the node may hold what the host can back now (the data disk's blocks plus the free space less the reserve), whatever it could back when the cluster role last ran, and its unused images are removed once it holds more than the kubelet's own high threshold of that."""

    def setUp(self) -> None:
        super().setUp()
        for name, body in (("du", DU), ("df", DF)):
            path = self.bin / name
            path.write_text(body)
            path.chmod(path.stat().st_mode | stat.S_IXUSR)

    def check(self, *, used: int, allocated: int, free: int, **overrides: str) -> subprocess.CompletedProcess[str]:
        return self.run_watchdog(
            STUB_DOCKER_INFO="0",
            WATCHDOG_STORAGE_RESERVE_GIB="3",
            WATCHDOG_DATADISK="/disks/colima/datadisk",
            WATCHDOG_COMPOSE_PROJECT="github-runner",
            **{"STUB_USED_KIB": str(used * GIB_KIB), "STUB_ALLOCATED_KIB": str(allocated * GIB_KIB), "STUB_FREE_KIB": str(free * GIB_KIB), **overrides},
        )

    def pruned(self) -> list[str]:
        return [line for line in self.calls.read_text().splitlines() if "crictl" in line]

    def test_a_host_with_room_is_left_alone_and_silent(self) -> None:
        result = self.check(used=50, allocated=52, free=200)
        self.assertEqual((result.returncode, result.stdout, self.pruned()), (0, "", []))

    def test_unused_images_go_once_the_host_has_filled_since_the_role_ran(self) -> None:
        # Backed: 64 + 8 - 3 = 69 GiB; the node holds 60, more than 85 per cent of it.
        result = self.check(used=60, allocated=64, free=8, STUB_PRUNED="Deleted: sha256:abc\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.pruned(), ["docker exec node-id crictl rmi --prune"])
        self.assertIn("removed 1 unused image", result.stdout)

    def test_an_agent_node_is_pruned_too(self) -> None:
        self.check(used=60, allocated=64, free=8, STUB_SERVICE="k3s-agent")
        self.assertEqual(len(self.pruned()), 1)

    def test_over_the_bound_with_nothing_to_remove_is_said_once(self) -> None:
        first = self.check(used=60, allocated=64, free=8)
        second = self.check(used=60, allocated=64, free=8)
        self.assertIn("no unused image", first.stdout)
        self.assertEqual(second.stdout, "")
        self.check(used=10, allocated=64, free=200)
        (self.state / "storage-pruned-at").unlink()
        self.assertIn("no unused image", self.check(used=60, allocated=64, free=8).stdout)

    def test_a_node_still_over_the_bound_is_not_pruned_again_before_the_trim_interval(self) -> None:
        self.check(used=60, allocated=64, free=8, STUB_PRUNED="Deleted: sha256:abc\n")
        self.check(used=60, allocated=64, free=8)
        self.assertEqual(len(self.pruned()), 1)
        (self.state / "storage-pruned-at").write_text(f"{int(time.time()) - 301}\n")
        self.check(used=60, allocated=64, free=8)
        self.assertEqual(len(self.pruned()), 2)

    def test_a_host_below_its_reserve_prunes_whatever_the_node_holds(self) -> None:
        self.check(used=1, allocated=1, free=1)
        self.assertEqual(len(self.pruned()), 1)

    def test_no_settings_means_no_check(self) -> None:
        self.run_watchdog(STUB_DOCKER_INFO="0")
        self.assertEqual(self.calls.read_text(), "")

    def test_a_figure_that_cannot_be_read_fails_and_removes_nothing(self) -> None:
        result = self.check(used=60, allocated=64, free=8, STUB_USED_KIB="")
        self.assertEqual((result.returncode, self.pruned()), (1, []))
        self.assertIn("could not be read", result.stdout)

    def test_the_bound_is_the_kubelets_own_high_threshold(self) -> None:
        source = (ROOT / "plugins" / "filter" / "cluster_colima.py").read_text()
        script = (FILES / "colima-watchdog.sh").read_text()
        self.assertEqual(re.search(r"^KUBELET_IMAGE_GC_HIGH_PERCENT = (\d+)$", source, re.M).group(1), re.search(r"^KUBELET_HIGH_PERCENT=(\d+)$", script, re.M).group(1))


class WhenItActs(Watchdog):
    def test_a_healthy_runtime_prints_nothing_and_resets_the_count(self) -> None:
        self.run_watchdog()
        self.assertTrue((self.state / "failures").exists())
        result = self.run_watchdog(STUB_DOCKER_INFO="0")
        self.assertEqual((result.returncode, result.stdout), (0, ""))
        self.assertFalse((self.state / "failures").exists())

    def test_it_waits_for_the_consecutive_failures_before_looking_further(self) -> None:
        first = self.run_watchdog()
        self.assertIn("1 of 3", first.stdout)
        self.assertEqual(self.calls.read_text(), "")

    def test_a_wedged_vm_is_stopped_and_started_and_the_restart_is_logged(self) -> None:
        result = self.run_until_acting()
        self.assertEqual(result.returncode, 0)
        self.assertEqual(self.colima_calls(), ["colima stop --profile node", "colima start --profile node --activate=false"])
        self.assertIn("restarting", result.stdout)
        self.assertIn("restarted", result.stdout)
        self.assertEqual(len(self.restarts()), 1)
        self.assertFalse((self.state / "failures").exists())

    def test_a_vm_whose_host_agent_hangs_is_read_from_its_instance_files(self) -> None:
        # colima list hangs and the guest does not answer, as while the VM's Lima host agent does not, and the VM's process still runs: the profile is read as running from its instance files, and the guest probe, bounded, counts as a guest that does not answer.
        result = self.run_until_acting(STUB_GUEST="hang")
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(self.colima_calls(), ["colima stop --profile node", "colima start --profile node --activate=false"])
        self.assertEqual(self.list_calls(), [])

    def test_a_clean_stop_that_fails_is_followed_by_a_forced_one(self) -> None:
        self.run_until_acting(STUB_STOP="1")
        self.assertEqual(self.colima_calls(), ["colima stop --profile node", "colima stop --profile node --force", "colima start --profile node --activate=false"])

    def test_a_forced_stop_that_hangs_is_ended_and_nothing_is_started(self) -> None:
        result = self.run_until_acting(STUB_STOP="1", STUB_FORCE="hang", WATCHDOG_CLEAN_STOP_TIMEOUT="3")
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertEqual(self.colima_calls(), ["colima stop --profile node", "colima stop --profile node --force"])
        self.assertIn("did not stop", result.stdout)

    def test_a_start_that_fails_exits_1_and_still_counts_against_the_cap(self) -> None:
        result = self.run_until_acting(STUB_START="1")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(len(self.restarts()), 1)


class TheUsersDockerContext(Watchdog):
    """colima stop removes the profile's Docker context, which makes `default` current, and a start with --activate=false leaves `default` current, so a restart must keep the user's configuration out of the stop. The watchdog runs with DOCKER_CONTEXT set, which says nothing of the context the user's configuration has as current."""

    def test_the_current_context_is_the_same_after_a_restart_whichever_it_is(self) -> None:
        for current in ("colima-node", "desktop-linux"):
            for stop in ("0", "1"):
                with self.subTest(current=current, stop=stop):
                    shutil.rmtree(self.state, True)
                    write_contexts(self.docker_config, current, "colima-node", "desktop-linux")
                    result = self.run_until_acting(STUB_STOP=stop, DOCKER_CONTEXT="colima-node")
                    self.assertIn("restarted", result.stdout)
                    self.assertEqual(read_contexts(self.docker_config), (current, ["colima-node", "desktop-linux"]))

    def test_the_current_context_survives_a_start_that_fails(self) -> None:
        self.assertEqual(self.run_until_acting(STUB_START="1", DOCKER_CONTEXT="colima-node").returncode, 1)
        self.assertEqual(read_contexts(self.docker_config), ("colima-node", ["colima-node", "desktop-linux"]))


class WhenItLeavesTheVmAlone(Watchdog):
    def assert_left_alone(self, result: subprocess.CompletedProcess[str], reason: str) -> None:
        self.assertEqual(result.returncode, 0)
        self.assertIn(reason, result.stdout)
        self.assertEqual(self.colima_calls(), [])

    def test_a_guest_that_answers(self) -> None:
        self.assert_left_alone(self.run_until_acting(STUB_GUEST="0"), "a command in the guest works")

    def test_a_hung_mount_does_not_make_a_working_guest_look_wedged(self) -> None:
        # colima ssh enters the mount and would hang; the probe stays outside it.
        self.assert_left_alone(self.run_until_acting(STUB_GUEST="0"), "a command in the guest works")
        self.assertNotIn("colima ssh", self.calls.read_text())
        self.assertIn("shell --workdir / colima-node true", self.limactl.read_text())

    def test_a_host_agent_younger_than_the_boot_grace(self) -> None:
        self.assert_left_alone(self.run_until_acting(STUB_PS="05:00 /opt/homebrew/bin/limactl hostagent --pidfile ha.pid"), "300 seconds")

    def test_a_pid_that_is_not_the_host_agent(self) -> None:
        self.assert_left_alone(self.run_until_acting(STUB_PS="20:00:00 /usr/bin/other --flag"), "could not be read")

    def test_a_dead_pid(self) -> None:
        self.assert_left_alone(self.run_until_acting(STUB_PS=""), "could not be read")

    def test_a_context_that_points_at_another_profiles_socket(self) -> None:
        self.assert_left_alone(self.run_until_acting(STUB_ENDPOINT="unix:///elsewhere/default/docker.sock"), "does not point at the socket")

    def test_a_profile_with_no_lima_instance(self) -> None:
        shutil.rmtree(self.instance)
        self.assert_left_alone(self.run_until_acting(), "no Lima instance")

    def test_an_instance_file_that_cannot_be_read_is_no_verdict_on_the_vm(self) -> None:
        (self.instance / "lima.yaml").write_text("cpus: 4\nmemory: lots\n")
        for _ in range(2):
            self.run_watchdog()
        result = self.run_watchdog()
        self.assertEqual(result.returncode, 2)
        self.assertIn("could not read the profile's Lima instance", result.stdout)
        self.assertEqual(self.colima_calls(), [])

    def test_a_days_old_host_agent_counts_as_old_enough(self) -> None:
        result = self.run_until_acting(STUB_PS="2-03:04:05 /opt/homebrew/bin/limactl hostagent --pidfile ha.pid")
        self.assertIn("183845 seconds", result.stdout)
        self.assertEqual(len(self.colima_calls()), 2)


class AGuestThatDoesNotAnswer(Watchdog):
    def test_ssh_failing_to_reach_it_counts_as_not_answering(self) -> None:
        result = self.run_until_acting(STUB_GUEST="255")
        self.assertIn("restarting", result.stdout)


class AStoppedProfile(Watchdog):
    """A VM that was killed stays stopped until something starts it, so the watchdog does, unless the stop was on purpose: whoever stops the profile first writes, in the state directory, the time (seconds since the epoch) until which it is to be left alone."""

    START = "colima start --profile node --activate=false"

    def setUp(self) -> None:
        super().setUp()
        # A pid file left from before the VM stopped, naming no live process.
        (self.instance / "vz.pid").write_text(f"{DEAD_PID}\n")

    def hold(self, text: str) -> None:
        self.state.mkdir(exist_ok=True)
        (self.state / "stopped-until").write_text(text)

    def test_a_vm_that_was_killed_is_started_and_not_stopped_first(self) -> None:
        for pid_file in (True, False):
            with self.subTest(pid_file=pid_file):
                shutil.rmtree(self.state, True)
                self.calls.write_text("")
                if not pid_file:
                    (self.instance / "vz.pid").unlink()
                result = self.run_until_acting()
                self.assertEqual(result.returncode, 0, result.stdout)
                self.assertEqual(self.colima_calls(), [self.START])
                self.assertIn("the profile's VM is stopped", result.stdout)
                self.assertEqual(len(self.restarts()), 1)

    def test_a_context_that_a_stop_removed_does_not_keep_it_down(self) -> None:
        self.run_until_acting(STUB_ENDPOINT="")
        self.assertEqual(self.colima_calls(), [self.START])

    def test_the_cap_and_the_gap_hold_for_a_start_too(self) -> None:
        self.state.mkdir(exist_ok=True)
        (self.state / "restarts").write_text(f"{int(time.time()) - 100}\n")
        self.assertIn("not restarting yet", self.run_until_acting().stdout)
        self.assertEqual(self.colima_calls(), [])

    def test_a_vm_stopped_on_purpose_is_left_alone_however_long_docker_fails(self) -> None:
        self.hold(f"{int(time.time()) + 600}\n")
        for _ in range(5):
            result = self.run_watchdog()
            self.assertEqual(result.returncode, 0)
            self.assertIn("stopped on purpose", result.stdout)
        self.assertEqual(self.colima_calls(), [])
        # The failures while it was held say nothing of the VM afterwards.
        (self.state / "stopped-until").unlink()
        self.assertIn("1 of 3", self.run_watchdog().stdout)

    def test_a_held_profile_whose_vm_still_runs_is_left_alone_too(self) -> None:
        # The role writes the time before it stops the VM.
        (self.instance / "vz.pid").write_text(f"{os.getpid()}\n")
        self.hold(f"{int(time.time()) + 600}\n")
        self.run_until_acting()
        self.assertEqual(self.calls.read_text(), "")

    def test_a_hold_that_has_run_out_no_longer_counts(self) -> None:
        self.hold(f"{int(time.time()) - 1}\n")
        self.run_until_acting()
        self.assertEqual(self.colima_calls(), [self.START])

    def test_a_hold_that_gives_no_time_does_not_count_and_is_reported(self) -> None:
        for text in ("", "tomorrow\n"):
            with self.subTest(text=text):
                shutil.rmtree(self.state, True)
                self.calls.write_text("")
                self.hold(text)
                self.assertIn("does not give a time", self.run_until_acting().stdout)
                self.assertEqual(self.colima_calls(), [self.START])

    def test_the_node_is_not_restarted_for_its_rules_while_the_profile_comes_back(self) -> None:
        (self.instance / "vz.pid").write_text(f"{os.getpid()}\n")
        self.hold(f"{int(time.time()) + 600}\n")
        for _ in range(4):
            self.run_watchdog(STUB_DOCKER_INFO="0", WATCHDOG_COMPOSE_PROJECT="github-runner", STUB_RULES="missing")
        self.assertNotIn("restart", self.calls.read_text())

    def test_a_hold_written_while_the_guest_was_being_probed_counts(self) -> None:
        (self.instance / "vz.pid").write_text(f"{os.getpid()}\n")
        limactl = self.bin / "limactl"
        limactl.write_text(LIMACTL.replace('  true)', '  true) echo 99999999999 > "$WATCHDOG_STATE_DIR/stopped-until";'))
        self.assertIn("stopped on purpose", self.run_until_acting().stdout)
        self.assertEqual(self.colima_calls(), [])

    def test_a_profile_that_something_else_is_starting_is_left_to_it(self) -> None:
        for command in ("colima start --profile node --activate=false", "/opt/homebrew/bin/colima start node --memory 8", "colima -p node --verbose start", "colima restart --profile=node"):
            with self.subTest(command=command):
                shutil.rmtree(self.state, True)
                self.processes.write_text(f"77 {command}\n")
                self.assertIn("already being started", self.run_until_acting().stdout)
                self.assertEqual(self.colima_calls(), [])

    def test_another_profiles_start_or_colimas_own_daemon_does_not_count_as_one(self) -> None:
        for command in ("colima start --profile other", "colima start", "colima daemon start node --vmnet", "vim colima start --profile node"):
            with self.subTest(command=command):
                shutil.rmtree(self.state, True)
                self.calls.write_text("")
                self.processes.write_text(f"77 {command}\n")
                self.run_until_acting()
                self.assertEqual(self.colima_calls(), [self.START])


class TheNetworkBridge(Watchdog):
    """The bridge of a profile with an address (socket_vmnet) runs as root and outlives a VM and a Colima daemon that were killed. It keeps its pid file locked, so the bridge of the next start exits, and Colima then starts the VM without the address and only warns."""

    def setUp(self) -> None:
        super().setUp()
        self.socket = f"{self.home}/node/daemon/vmnet.sock"
        (self.home / "node").mkdir()
        (self.home / "node" / "colima.yaml").write_text("network:\n  address: true\n  mode: bridged\n")
        self.attached(True)

    def attached(self, attached: bool) -> None:
        (self.instance / "lima.yaml").write_text("vmType: vz\nnetworks:\n    - lima: user-v2\n" + (f"    - socket: {self.socket}\n      interface: col0\n" if attached else ""))

    def test_a_vm_that_comes_up_without_its_address_is_reported(self) -> None:
        (self.instance / "vz.pid").write_text(f"{DEAD_PID}\n")
        self.attached(False)
        colima = self.bin / "colima"
        colima.write_text(COLIMA.replace("  start) ", f"  start) echo {os.getpid()} > '{self.instance}/vz.pid'; "))
        result = self.run_until_acting()
        self.assertEqual(result.returncode, 1)
        self.assertIn("without the network address", result.stdout)

    def test_a_missing_address_is_recorded_on_the_node(self) -> None:
        self.attached(False)
        result = self.run_watchdog(STUB_DOCKER_INFO="0", WATCHDOG_COMPOSE_PROJECT="github-runner", WATCHDOG_NODE_NAME="mac1")
        self.assertEqual(result.returncode, 0)
        self.assertEqual(json.loads(self.reports()[-1])["problems"], ["no_address"])

    def test_a_healthy_runtime_without_its_address_is_reported_once_until_it_has_it_again(self) -> None:
        self.attached(False)
        first = self.run_watchdog(STUB_DOCKER_INFO="0")
        self.assertEqual(first.returncode, 0)
        self.assertIn("without the network address", first.stdout)
        self.assertIn("socket_vmnet", first.stdout)
        self.assertEqual(self.run_watchdog(STUB_DOCKER_INFO="0").stdout, "")
        self.attached(True)
        self.assertEqual(self.run_watchdog(STUB_DOCKER_INFO="0").stdout, "")
        self.attached(False)
        self.assertIn("without the network address", self.run_watchdog(STUB_DOCKER_INFO="0").stdout)
        self.assertEqual(self.colima_calls(), [])


class TheRestartCapAndBackoff(Watchdog):
    def seed(self, *ages_seconds: int) -> None:
        self.state.mkdir(exist_ok=True)
        now = int(time.time())
        (self.state / "restarts").write_text("".join(f"{now - age}\n" for age in ages_seconds))

    def test_a_restart_within_the_minimum_gap_of_the_previous_one_waits(self) -> None:
        self.seed(100)
        result = self.run_until_acting()
        self.assertEqual(result.returncode, 0)
        self.assertIn("not restarting yet", result.stdout)
        self.assertEqual(self.colima_calls(), [])

    def test_the_gap_doubles_for_every_further_restart_in_the_hour(self) -> None:
        self.seed(1500, 700)
        self.assertIn("not restarting yet", self.run_until_acting(WATCHDOG_MAX_RESTARTS="5").stdout)
        self.assertEqual(self.colima_calls(), [])

    def test_a_restart_after_the_gap_goes_ahead(self) -> None:
        self.seed(700)
        self.run_until_acting()
        self.assertEqual(len(self.colima_calls()), 2)
        self.assertEqual(len(self.restarts()), 2)

    def test_the_cap_refuses_a_restart_and_exits_1_with_the_commands_to_recover_by_hand(self) -> None:
        self.seed(3000, 2000, 1000)
        for _ in range(2):
            self.run_watchdog()
        result = self.run_watchdog()
        self.assertEqual(result.returncode, 1)
        self.assertIn("the cap is 3", result.stdout)
        self.assertIn("colima stop --profile node --force", result.stdout)
        self.assertEqual(self.colima_calls(), [])

    def test_restarts_older_than_an_hour_no_longer_count(self) -> None:
        self.seed(7000, 6000, 5000)
        self.run_until_acting()
        self.assertEqual(len(self.restarts()), 1)
        self.assertEqual(len(self.colima_calls()), 2)


class Misuse(Watchdog):
    def test_a_supervisor_that_cannot_run_is_no_verdict_on_the_vm(self) -> None:
        (self.install / "run_bounded.pl").write_text("exit 127\n")
        result = self.run_watchdog()
        self.assertEqual(result.returncode, 2)
        self.assertIn("says nothing about the VM", result.stdout)
        self.assertFalse((self.state / "failures").exists())

    def test_the_profile_and_state_directory_are_required(self) -> None:
        result = subprocess.run(["/bin/bash", str(self.install / "colima-watchdog.sh")], env={"PATH": os.environ["PATH"]}, capture_output=True, text=True, check=False)
        self.assertNotEqual(result.returncode, 0)


class ServiceRules(Watchdog):
    """The healthy runtime's check that kube-proxy's service rules exist in the node."""

    def check(self, **overrides: str) -> subprocess.CompletedProcess[str]:
        return self.run_watchdog(STUB_DOCKER_INFO="0", WATCHDOG_COMPOSE_PROJECT="github-runner", **overrides)

    def restarted(self) -> int:
        return self.calls.read_text().count("docker restart node-id")

    def test_a_node_with_rules_is_left_alone_and_silent(self) -> None:
        for _ in range(4):
            result = self.check()
        self.assertEqual((result.returncode, result.stdout, self.restarted()), (0, "", 0))

    def test_rules_missing_on_consecutive_runs_restart_the_container_once(self) -> None:
        for _ in range(2):
            self.check(STUB_RULES="missing")
        self.assertEqual(self.restarted(), 0)
        result = self.check(STUB_RULES="missing")
        self.assertIn("no service rules", result.stdout)
        for _ in range(3):
            self.check(STUB_RULES="missing")
        self.assertEqual(self.restarted(), 1)

    def test_a_table_that_cannot_be_read_restarts_nothing(self) -> None:
        for _ in range(4):
            self.check(STUB_RULES="unreadable")
        self.assertEqual(self.restarted(), 0)

    def test_a_restart_that_fails_exits_1(self) -> None:
        for _ in range(2):
            self.check(STUB_RULES="missing")
        self.assertEqual(self.check(STUB_RULES="missing", STUB_RESTART="1").returncode, 1)


if __name__ == "__main__":
    unittest.main()


class TheReportOnTheNode(Watchdog):
    """A healthy runtime's run records on the node's own Node that the watchdog ran and what it found, for the heartbeat to publish."""

    def check(self, **overrides: str) -> subprocess.CompletedProcess[str]:
        return self.run_watchdog(**{"STUB_DOCKER_INFO": "0", "WATCHDOG_COMPOSE_PROJECT": "github-runner", "WATCHDOG_NODE_NAME": "mac1", **overrides})

    def problems(self) -> list[list[str]]:
        return [json.loads(report)["problems"] for report in self.reports()]

    def test_it_uses_the_nodes_own_credential_and_says_when_it_ran(self) -> None:
        self.assertEqual(self.check().returncode, 0)
        [line] = self.annotations.read_text().splitlines()
        self.assertTrue(line.startswith("--kubeconfig=/var/lib/rancher/k3s/agent/kubelet.kubeconfig annotate node mac1 github-runner.exadev.com/colima-watchdog="), line)
        self.assertRegex(self.reports()[0], r'^\{"at":"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ","problems":\[\]\}$')

    def test_an_unchanged_report_is_repeated_only_after_the_interval_and_a_changed_one_at_once(self) -> None:
        self.check()
        self.check()
        self.assertEqual(len(self.reports()), 1)
        for _ in range(3):
            self.check(STUB_MOUNT_READ="1")
        self.assertEqual(self.problems(), [[], ["mount_unreadable"]])
        self.check()
        self.assertEqual(self.problems()[-1], [])
        self.check(WATCHDOG_REPORT_INTERVAL="0")
        self.assertEqual(len(self.reports()), 4)

    def test_every_check_that_fails_is_named(self) -> None:
        self.check(WATCHDOG_MOUNT_PROBES="", WATCHDOG_STORAGE_RESERVE_GIB="3", WATCHDOG_DATADISK="/nowhere/datadisk")
        self.assertEqual(self.problems(), [["storage_unreadable", "mount_unchecked"]])

    def test_a_report_that_cannot_be_written_is_said_once_and_tried_again(self) -> None:
        results = [self.check(STUB_ANNOTATE="1") for _ in range(3)]
        self.assertEqual([(result.returncode, "could not be recorded" in result.stdout) for result in results], [(0, True), (0, False), (0, False)])
        self.check()
        self.assertEqual(self.problems(), [[]])

    def test_without_a_node_name_or_a_running_node_nothing_is_written(self) -> None:
        self.check(WATCHDOG_NODE_NAME="")
        self.check(STUB_SERVICE="other")
        self.assertEqual(self.reports(), [])


class TheHostsMount(Watchdog):
    """A VM whose mount of the host's directories hangs goes on answering `docker info`, so the healthy runtime's run also reads one small directory of that mount inside the guest, under a deadline. It never reads the home itself: on macOS a listing of it can wait for a privacy dialog nobody answers, and the share's one queue then holds up everything behind it. It only reports: nothing is ever restarted for it."""

    def check(self, **overrides: str) -> subprocess.CompletedProcess[str]:
        # A read that hangs gets a short deadline; any other run keeps the suite's, so that a loaded machine does not time a stand-in out.
        if overrides.get("STUB_MOUNT_READ") == "hang" or overrides.get("STUB_GUEST_ENTRY") == "hang":
            overrides.setdefault("WATCHDOG_PROBE_TIMEOUT", "4")
        return self.run_watchdog(STUB_DOCKER_INFO="0", **overrides)

    def assert_nothing_was_restarted(self) -> None:
        self.assertEqual(self.calls.read_text(), "")
        self.assertEqual((self.state / "restarts").read_text(), "")

    def test_a_mount_that_reads_is_silent_and_is_read_from_outside_it(self) -> None:
        result = self.check()
        self.assertEqual((result.returncode, result.stdout), (0, ""))
        lima = f"LIMA_HOME={self.home}/_lima shell --workdir / colima-node "
        calls = self.limactl.read_text().splitlines()
        self.assertEqual(len(calls), 2)
        self.assertTrue(all(call.startswith(lima) for call in calls), calls)
        self.assertTrue(calls[1].endswith(f"ls -f -- {self.probe}"), calls)
        self.assert_nothing_was_restarted()

    def test_no_command_names_the_home_or_a_directory_above_it(self) -> None:
        # Every program this run could walk a directory with, in the guest and on the host, whichever way the mount covers the probe's directory.
        host = self.work / "host-calls"
        for name in ("ls", "stat", "find", "du", "df"):
            path = self.bin / name
            path.write_text(f'#!/bin/sh\necho "{name} $*" >> "{host}"\n')
            path.chmod(0o755)
        host.touch()
        home_and_above = {str(self.work), *map(str, self.work.parents)}
        for mounted in (self.work.parent, self.work, self.probe.parent):
            with self.subTest(mounted=mounted):
                self.limactl.write_text("")
                self.mounts.write_text(f"mount0 {mounted} virtiofs rw 0 0\n")
                self.check()
                calls = self.limactl.read_text().splitlines()
                self.assertIn("flock", calls[-1])
                named = [word.rpartition("=")[2] for call in calls for word in call.split("--workdir / ", 1)[1].split()]
                named += host.read_text().split()
                self.assertEqual([word for word in named if os.path.normpath(word) in home_and_above], [])

    def test_a_job_that_names_no_probe_directory_is_reported_once(self) -> None:
        # As a job loaded by an earlier version of the role, which runs this script without the setting.
        results = [self.check(WATCHDOG_MOUNT_PROBES="") for _ in range(2)]
        self.assertEqual([(result.returncode, bool(result.stdout)) for result in results], [(1, True), (1, False)])
        self.assertIn("names no directory", results[0].stdout)
        self.assertNotIn("UNHEALTHY", results[0].stdout)
        self.assertEqual(self.limactl.read_text(), "")

    def read_directory(self, mounts: str, probes: str) -> str | None:
        """The directory the check lists in a guest with these mounts, or None when it lists none."""
        self.limactl.write_text("")
        self.mounts.write_text("rootfs / ext4 rw 0 0\n" + mounts)
        self.check(WATCHDOG_MOUNT_PROBES=probes)
        calls = [call for call in self.limactl.read_text().splitlines() if "flock" in call]
        return calls[-1].partition("ls -f -- ")[2] if calls else None

    def test_a_directory_is_read_only_where_the_mount_over_it_is_a_share_of_the_host(self) -> None:
        home = f"share {self.work} virtiofs rw 0 0\n"
        both = f"{self.probe}:{self.home_probe}"
        self.assertEqual(self.read_directory(f"tmpfs {self.probe.parent} tmpfs rw 0 0\n", str(self.probe)), None)
        # A mount of the guest's own inside the share hides the share there, in whichever order the table names them.
        for mounts in (home + f"tmpfs {self.probe.parent} tmpfs rw 0 0\n", f"tmpfs {self.probe.parent} tmpfs rw 0 0\n" + home):
            self.assertEqual(self.read_directory(mounts, both), str(self.home_probe))
        # Of two at one place the later is on top.
        self.assertEqual(self.read_directory(home + f"tmpfs {self.work} tmpfs rw 0 0\n", both), None)
        for kind in ("virtiofs", "9p", "fuse.sshfs"):
            self.assertEqual(self.read_directory(f"share {self.work} {kind} rw 0 0\n", both), str(self.probe))

    def test_a_mount_point_with_a_space_is_recognised(self) -> None:
        # /proc/mounts writes a space as \\040 and a backslash as \\134.
        for name, written in (("with space", "with\\040space"), ("back\\slash", "back\\134slash")):
            probe = self.work / name / "mount-probe"
            probe.mkdir(parents=True)
            with self.subTest(name=name):
                self.assertEqual(self.read_directory(f"share {self.work}/{written} virtiofs rw 0 0\n", str(probe)), str(probe))

    def test_the_default_profiles_instance_is_colima(self) -> None:
        instance = self.home / "_lima" / "colima"
        shutil.copytree(self.instance, instance)
        self.check(WATCHDOG_PROFILE="default")
        self.assertIn("shell --workdir / colima awk", self.limactl.read_text())

    def test_a_read_that_hangs_is_reported_unhealthy_once_after_the_consecutive_failures(self) -> None:
        results = [self.check(STUB_MOUNT_READ="hang") for _ in range(4)]
        self.assertEqual([result.returncode for result in results], [0, 0, 1, 1])
        self.assertEqual([bool(result.stdout) for result in results], [False, False, True, False])
        self.assertIn("UNHEALTHY", results[2].stdout)
        self.assertIn("nothing is restarted", results[2].stdout)
        self.assert_nothing_was_restarted()

    def test_an_earlier_read_still_stuck_and_a_read_that_errors_count_too(self) -> None:
        for answer in ("75", "1"):
            with self.subTest(answer=answer):
                shutil.rmtree(self.state, True)
                results = [self.check(STUB_MOUNT_READ=answer) for _ in range(3)]
                self.assertEqual(results[-1].returncode, 1)
                self.assert_nothing_was_restarted()

    def test_a_mount_that_reads_again_is_said_and_resets_the_count(self) -> None:
        for _ in range(3):
            self.check(STUB_MOUNT_READ="75")
        result = self.check()
        self.assertEqual(result.returncode, 0)
        self.assertIn("reads again", result.stdout)
        self.assertEqual(self.check(STUB_MOUNT_READ="75").returncode, 0)

    def test_a_probe_directory_mounted_through_any_parent_is_read(self) -> None:
        self.mounts.write_text(f"mount0 {self.work.parent} fuse.sshfs rw 0 0\n")
        self.check()
        self.assertIn("flock", self.limactl.read_text())

    def test_a_cluster_directory_outside_the_mounts_is_checked_through_the_homes_probe(self) -> None:
        outside = f"/opt/example/mount-probe:{self.home_probe}"
        self.check(WATCHDOG_MOUNT_PROBES=outside)
        self.assertTrue(self.limactl.read_text().splitlines()[-1].endswith(f"ls -f -- {self.home_probe}"))

    def test_a_guest_that_mounts_no_probe_directory_is_reported_once_and_not_as_a_hang(self) -> None:
        mounted = self.mounts.read_text()
        self.mounts.write_text(f"rootfs / ext4 rw 0 0\nmount0 {self.probe.parent}-other virtiofs rw 0 0\n")
        results = [self.check(STUB_MOUNT_READ="1") for _ in range(4)]
        self.assertEqual([(result.returncode, bool(result.stdout)) for result in results], [(1, True), (1, False), (1, False), (1, False)])
        self.assertIn("does not mount", results[0].stdout)
        self.assertNotIn("UNHEALTHY", results[0].stdout)
        self.assertNotIn("flock", self.limactl.read_text())
        self.mounts.write_text(mounted)
        self.assertEqual(self.check().returncode, 0)
        self.assertFalse((self.state / "mount-unchecked").exists())
        self.assert_nothing_was_restarted()

    def test_a_missing_probe_directory_is_reported_once_as_missing_and_not_as_a_hang(self) -> None:
        self.probe.rmdir()
        results = [self.check(STUB_MOUNT_READ="2") for _ in range(4)]
        self.assertEqual([(result.returncode, bool(result.stdout)) for result in results], [(1, True), (1, False), (1, False), (1, False)])
        self.assertIn(f"{self.probe} is missing", results[0].stdout)
        self.assertNotIn("UNHEALTHY", results[0].stdout)
        self.assertNotIn("flock", self.limactl.read_text())
        self.assertFalse((self.state / "mount-failures").exists())
        self.probe.mkdir()
        self.assertEqual(self.check().returncode, 0)
        self.assert_nothing_was_restarted()

    def test_a_guest_that_cannot_be_entered_says_nothing_of_the_mount(self) -> None:
        for _ in range(3):
            result = self.check(STUB_GUEST_ENTRY="hang")
        self.assertEqual((result.returncode, result.stdout), (0, ""))
        self.assertNotIn("flock", self.limactl.read_text())

    def test_a_connection_that_drops_says_nothing_of_the_mount(self) -> None:
        results = [self.check(STUB_MOUNT_READ="255") for _ in range(3)]
        self.assertEqual([(result.returncode, result.stdout) for result in results], [(0, "")] * 3)
        self.assertFalse((self.state / "mount-failures").exists())

    def test_a_stopped_vm_is_not_entered(self) -> None:
        (self.instance / "vz.pid").write_text(f"{DEAD_PID}\n")
        self.check()
        self.assertEqual(self.limactl.read_text(), "")
