"""Tests for scripts/measure-trim-latency.py: what it reads out of etcd's metrics and the VM's diskstats, the order of its windows, and that it changes nothing without --apply and puts back what it changed however it ends. The voter is a stand-in; nothing here reaches a Docker daemon."""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from collections.abc import Sequence
from pathlib import Path
from types import ModuleType
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
PAGES = ROOT / "tests" / "fleet_role" / "etcd-metrics"


def load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("measure_trim_latency", ROOT / "scripts" / "measure-trim-latency.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # dataclasses looks its module up by name while it reads the annotations.
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


script = load()


class FakeVoter:
    """Answers the commands the script runs: a VM whose timer and mount option the commands change, an etcd whose observations turn slow after a given reading, and a disk that discards while either option is on."""

    def __init__(self, slow_after: int = 10**9, leader_moves_after: int = 10**9) -> None:
        self.timer, self.discard, self.reads = True, False, 0
        self.slow_after, self.leader_moves_after = slow_after, leader_moves_after
        self.fast = self.slow = self.discards = 0
        self.changes: list[str] = []
        self.states: list[tuple[bool, bool]] = []

    def page(self) -> str:
        self.reads += 1
        if self.reads > self.slow_after:
            self.slow += 100
        else:
            self.fast += 100
        self.discards += 8 * (self.timer or self.discard)
        self.states.append((self.timer, self.discard))
        lines = []
        for family in (script.WAL, script.COMMIT):
            lines += [f'{family}_bucket{{le="{bound}"}} {count}' for bound, count in (("0.001", 0), ("0.002", self.fast), ("0.512", self.fast), ("1.024", self.fast + self.slow), ("+Inf", self.fast + self.slow))]
        lines += ["etcd_server_has_leader 1", f"etcd_server_leader_changes_seen_total {1 + (self.reads > self.leader_moves_after)}"]
        disk = f" 254 17 vdb1 1 0 8 1 5 0 {2097152 * self.reads} 9 0 5 6 {self.discards} 0 {self.discards * 2048} {self.discards * 3} 0 0"
        return "\n".join([*lines, script.SEPARATOR, " 254 16 vdb 1 0 8 1 5 0 1 9 0 5 6 0 0 0 0 0 0", disk, ""])

    def run(self, argv: Sequence[str]) -> str:
        line = " ".join(argv)
        command = line.split(" -- ", 1)[-1]
        if " info " in line:
            return "/var/lib/docker\n"
        if line.startswith("du "):
            return "24000000\t/datadisk\n"
        if "--network container:github-runner-k3s" in line:
            return self.page()
        if command.startswith("df "):
            return "Filesystem\n/dev/vdb1\n"
        if command.startswith("findmnt -rno TARGET,FSROOT"):
            return "/var/lib/docker /docker\n/mnt/lima-colima /\n"
        if command == "findmnt -rno OPTIONS --mountpoint /mnt/lima-colima":
            return "rw,relatime" + (",discard" if self.discard else "") + "\n"
        if command.startswith("systemctl show"):
            return f"ActiveState={'active' if self.timer else 'inactive'}\n"
        self.changes.append(command)
        if command.startswith("mount -o remount,"):
            self.discard = command == "mount -o remount,discard /mnt/lima-colima"
        elif command in ("systemctl start github-runner-trim.timer", "systemctl stop github-runner-trim.timer"):
            self.timer = " start " in command
        else:
            raise AssertionError(f"unexpected command: {line}")
        return ""


class ParseTest(unittest.TestCase):
    def test_a_real_etcds_page_gives_its_histograms(self) -> None:
        buckets = script.histogram((PAGES / "learner-unstarted.txt").read_text(), script.COMMIT)
        self.assertEqual((buckets[0.016], buckets[0.032], buckets[float("inf")]), (11, 26, 27))
        # Rank 13.5 of 27 lies 2.5 observations into the 15 between 16 and 32 ms.
        self.assertAlmostEqual(script.quantile_ms(buckets, 0.5), 16 + 16 * 2.5 / 15)

    def test_a_quantile_beyond_the_last_bound_is_that_bound_and_nothing_observed_is_zero(self) -> None:
        self.assertEqual(script.quantile_ms({0.008: 0, float("inf"): 5}, 0.99), 8)
        self.assertEqual(script.quantile_ms({0.008: 0, float("inf"): 0}, 0.99), 0)

    def test_a_node_without_etcd_is_named_as_such(self) -> None:
        with self.assertRaisesRegex(SystemExit, "is this node a voter"):
            script.histogram("go_goroutines 5\n", script.WAL)

    def test_the_partitions_own_line_is_read(self) -> None:
        read = script.reading(FakeVoter().page(), "vdb1")
        self.assertEqual((read.written_bytes, read.discards, read.discarded_bytes, read.discard_ms), (2**30, 8, 8 * 2**20, 24))


class PlanTest(unittest.TestCase):
    def test_every_option_lies_between_two_off_windows_and_the_rounds_change_the_order(self) -> None:
        names = [option.name for option in script.plan(3)]
        self.assertEqual(names[::2], ["off"] * 10)
        self.assertEqual([names[1:7:2], names[7:13:2], names[13::2]], [["timer", "discard", "both"], ["discard", "both", "timer"], ["both", "timer", "discard"]])


class MeasureTest(unittest.TestCase):
    def setUp(self) -> None:
        # Putting the state back leaves signals ignored, which is for the script's own process and not for this one.
        for number in script.SIGNALS:
            self.addCleanup(signal.signal, number, signal.getsignal(number))

    def measure(self, fake: FakeVoter, *argv: str) -> tuple[list[dict[str, Any]], str, str]:
        """The windows written to the output file, what was printed, and what stopped it, if anything did."""
        with tempfile.TemporaryDirectory() as directory:
            (Path(directory) / "datadisk").touch()
            voter = script.Voter(["docker"], "busybox:1.37", "github-runner-k3s", "github-runner-trim", f"{directory}/datadisk", fake.run)
            arguments = script.parse(["--window", "30", "--slice", "15", "--minimum-free-gib", "0", *argv])
            printed, output, stopped = io.StringIO(), io.StringIO(), ""
            with contextlib.redirect_stdout(printed):
                try:
                    script.measure_all(voter, arguments, output, sleep=lambda _: None)
                except SystemExit as error:
                    stopped = str(error)
            return [json.loads(line) for line in output.getvalue().splitlines()], printed.getvalue(), stopped

    def test_nothing_is_changed_without_apply(self) -> None:
        fake = FakeVoter()
        rows, printed, _ = self.measure(fake)
        self.assertEqual((rows, fake.changes, fake.reads), ([], [], 0))
        self.assertIn("mount -o remount,nodiscard /mnt/lima-colima", printed)
        self.assertIn("systemctl start github-runner-trim.timer", printed)

    def test_each_window_is_read_under_its_own_option_and_the_state_found_is_put_back(self) -> None:
        for timer, discard in ((True, False), (False, True)):
            with self.subTest(timer=timer, discard=discard):
                fake = FakeVoter()
                fake.timer, fake.discard = timer, discard
                rows, printed, stopped = self.measure(fake, "--apply")
                self.assertEqual(stopped, "")
                self.assertEqual([row["option"] for row in rows], ["off", "timer", "off", "discard", "off", "both", "off"])
                # Three readings a window: one as it opens and one for each slice.
                off, on, online, both = (False, False), (True, False), (False, True), (True, True)
                self.assertEqual(fake.states[::3], [off, on, off, online, off, both, off])
                self.assertEqual([row["discards"] for row in rows], [0, 16, 0, 16, 0, 16, 0])
                self.assertEqual({row["written_gib"] for row in rows}, {2.0})
                self.assertIn("discard: WAL fsync p99 1.99 before, 1.99 during, 1.99 after ms (1.00 times)", printed)
                self.assertEqual((fake.timer, fake.discard), (timer, discard))

    def test_the_disk_is_trimmed_by_the_timer_alone_before_each_window(self) -> None:
        fake = FakeVoter()
        self.measure(fake, "--apply")
        # Four changes a window, two to settle and two for the option, then two to put the state back.
        settling = [fake.changes[at : at + 2] for at in range(0, len(fake.changes) - 2, 4)]
        self.assertEqual(settling, [["mount -o remount,nodiscard /mnt/lima-colima", "systemctl start github-runner-trim.timer"]] * 7)

    def test_a_slow_slice_stops_it_and_the_state_found_is_put_back(self) -> None:
        # Three readings a window, so the eleventh is the first slice of the fourth, the one with discard on.
        fake = FakeVoter(slow_after=10)
        rows, printed, stopped = self.measure(fake, "--apply")
        self.assertRegex(stopped, "above --abort-ms 250")
        self.assertEqual(len(rows), 3)
        self.assertEqual(fake.states[-1], (False, True))
        self.assertEqual((fake.timer, fake.discard), (True, False))
        self.assertIn("The state found is back.", printed)

    def test_a_data_disk_that_is_not_there_is_refused_before_anything_changes(self) -> None:
        fake = FakeVoter()
        with self.assertRaisesRegex(SystemExit, "--datadisk"):
            script.Voter(["docker"], "busybox:1.37", "github-runner-k3s", "github-runner-trim", "/nowhere/datadisk", fake.run)
        self.assertEqual(fake.changes, [])

    def test_the_timer_is_put_back_even_when_the_mount_option_cannot_be(self) -> None:
        fake = FakeVoter(slow_after=10)
        run = fake.run

        def refusing(argv: Sequence[str]) -> str:
            if fake.reads > 10 and "remount,nodiscard" in " ".join(argv):
                raise SystemExit("mount failed")
            return run(argv)

        fake.run = refusing  # type: ignore[method-assign]
        _, printed, stopped = self.measure(fake, "--apply")
        self.assertTrue(fake.timer)
        self.assertRegex(stopped, "NOT back.*mount failed")
        self.assertNotIn("The state found is back.", printed)

    def test_a_change_of_leader_stops_it(self) -> None:
        fake = FakeVoter(leader_moves_after=4)
        _, _, stopped = self.measure(fake, "--apply")
        self.assertRegex(stopped, "leader")
        self.assertEqual((fake.timer, fake.discard), (True, False))


class ProcessTest(unittest.TestCase):
    """The script as a process, with a docker on PATH that keeps the stand-in VM's state in a file."""

    def setUp(self) -> None:
        self.work = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.work)
        (self.work / "datadisk").touch()
        self.state = self.work / "state.json"
        docker = self.work / "docker"
        docker.write_text(
            f"#!{sys.executable}\nimport json, os, sys\nsys.path.insert(0, {str(Path(__file__).parent)!r})\nimport test_measure_trim_latency as t\n"
            f"state = {str(self.state)!r}\nvoter = t.FakeVoter()\nif os.path.exists(state): voter.__dict__.update(json.load(open(state)))\n"
            "print(voter.run(['docker', *sys.argv[1:]]), end='')\njson.dump(voter.__dict__, open(state + '.new', 'w'))\nos.replace(state + '.new', state)\n"
        )
        docker.chmod(0o755)

    def test_a_signal_mid_window_puts_the_state_back_and_a_second_one_does_not_stop_that(self) -> None:
        for number in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            with self.subTest(signal=number.name):
                self.state.unlink(missing_ok=True)
                argv = [sys.executable, str(ROOT / "scripts" / "measure-trim-latency.py"), "--datadisk", str(self.work / "datadisk"), "--settle", "0", "--slice", "1", "--minimum-free-gib", "0", "--apply"]
                process = subprocess.Popen(argv, env={**os.environ, "PATH": f"{self.work}{os.pathsep}{os.environ['PATH']}"}, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, start_new_session=True)
                self.addCleanup(process.kill)
                # The first window has opened, with the timer stopped, once etcd was read.
                while not (self.state.exists() and json.loads(self.state.read_text())["reads"]):
                    self.assertIsNone(process.poll())
                    time.sleep(0.05)
                self.assertFalse(json.loads(self.state.read_text())["timer"])
                process.send_signal(number)
                time.sleep(0.2)
                if process.poll() is None:
                    process.send_signal(number)
                printed, _ = process.communicate(timeout=120)
                self.assertTrue(json.loads(self.state.read_text())["timer"], printed)
                self.assertIn("The state found is back.", printed)
                self.assertIn(f"Stopping on signal {int(number)}", printed)
                self.assertNotIn("Traceback", printed)
                self.assertEqual(process.returncode, 1)

    def test_a_host_without_docker_is_told_so(self) -> None:
        done = subprocess.run([sys.executable, str(ROOT / "scripts" / "measure-trim-latency.py"), "--datadisk", str(self.work / "datadisk")], env={"PATH": "/nowhere"}, capture_output=True, text=True, check=False)
        self.assertEqual((done.returncode, "Traceback" in done.stderr), (1, False))
        self.assertIn("docker is not on PATH", done.stderr)


if __name__ == "__main__":
    unittest.main()
