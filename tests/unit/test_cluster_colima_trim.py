"""Tests for the trim that returns a Colima node's freed blocks to its host (tasks/colima_storage.yml, tasks/colima_vm_timer.yml): the slots that keep any two servers' trims apart, the systemd units that hold a trim to its slot, and the check, read from the VM, that a scheduled trim covers the data disk (plugins/filter/cluster_colima.py)."""

from __future__ import annotations

import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import ModuleType
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[2]
ROLE = ROOT / "roles" / "github_runner_cluster"
RUN = ROOT / "tests" / "colima_storage" / "run.yml"
ANSIBLE_PLAYBOOK = os.environ.get("ANSIBLE_PLAYBOOK", "ansible-playbook")
DEFAULTS: dict[str, Any] = yaml.safe_load((ROLE / "defaults" / "main.yml").read_text())
UNIT: str = DEFAULTS["github_runner_cluster_colima_trim_unit"]
INTERVAL: int = DEFAULTS["github_runner_cluster_kubelet_image_gc_period_seconds"]
# Every interval a systemd calendar expression repeats evenly within the hour, in seconds.
INTERVALS = [60 * minutes for minutes in range(1, 61) if 60 % minutes == 0]
HOUR = 3600
# How far apart two servers' clocks may be: etcd warns of a peer whose clock is off by more (server/etcdserver/api/rafthttp/probing_status.go).
CLOCK_DRIFT = 1
GIB = 1024**3


def load_filter(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(f"{name}_filters", ROOT / "plugins" / "filter" / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


colima = load_filter("cluster_colima")
topology_filters = load_filter("cluster_topology")


def topology(servers: int, agents: int = 0, eligible: int = 0) -> dict[str, Any]:
    """What the role's topology filter makes of a group whose first hosts are servers, then hosts a vote may move to, then plain agents."""
    hostvars: dict[str, dict[str, Any]] = {f"server{index}": {"github_runner_cluster_node_role": "server"} for index in range(servers)}
    hostvars |= {f"standby{index}": {"github_runner_cluster_node_role": "agent", "github_runner_cluster_voter_eligible": True} for index in range(eligible)}
    hostvars |= {f"agent{index}": {"github_runner_cluster_node_role": "agent"} for index in range(agents)}
    result: dict[str, Any] = topology_filters.github_runner_cluster_topology(list(hostvars), hostvars, 5, 6443)
    return result


def starts(calendar: str) -> list[int]:
    """The seconds past the hour a `*-*-* *:<minute>[/<step>]:<second> UTC` calendar expression elapses at."""
    match = re.fullmatch(r"\*-\*-\* \*:(\d\d)(?:/(\d+))?:(\d\d) UTC", calendar)
    assert match is not None, calendar
    minute, step, second = int(match[1]), int(match[2] or 60), int(match[3])
    return [60 * at + second for at in range(minute, 60, step)]


class TrimSlotTest(unittest.TestCase):
    def assert_apart(self, group: dict[str, Any], voters: list[str], interval: int) -> None:
        """No two of the hosts can be trimming at the same instant, whatever either's clock says within the drift, with each trim starting as late and running as long as its unit lets it."""
        windows = []
        for host in voters:
            schedule = colima.cluster_colima_trim_schedule(group, host, interval)
            begins = starts(schedule["calendar"])
            self.assertEqual(len(begins), HOUR // interval)
            # The latest start is within a second after the last one the condition allows, since it compares whole seconds.
            windows += [(begin, begin + schedule["late_seconds"] + 1 + schedule["run_seconds"], host) for begin in begins]
        windows.sort()
        for (_, end, host), (begin, _, other) in zip(windows, windows[1:] + [(windows[0][0] + HOUR, 0, windows[0][2])]):
            self.assertLess(end + CLOCK_DRIFT, begin, f"{host} may still trim when {other} starts, {len(voters)} hosts every {interval}s")

    def test_no_two_servers_slots_overlap_for_any_supported_count_and_interval(self) -> None:
        for interval in INTERVALS:
            supported = interval // colima.TRIM_SLOT_MINIMUM_SECONDS
            for servers in range(1, supported + 1, 2):
                with self.subTest(interval=interval, servers=servers):
                    group = topology(servers, agents=2)
                    self.assert_apart(group, group["servers"], interval)

    def test_a_host_the_vote_may_move_to_has_a_slot_of_its_own(self) -> None:
        group = topology(3, agents=2, eligible=2)
        self.assert_apart(group, [*group["servers"], "standby0", "standby1"], INTERVAL)

    def test_the_default_interval_holds_every_server_the_role_chooses_by_itself(self) -> None:
        self.assertGreaterEqual(INTERVAL // colima.TRIM_SLOT_MINIMUM_SECONDS, DEFAULTS["github_runner_cluster_max_servers"])

    def test_more_servers_than_the_interval_has_slots_for_are_refused(self) -> None:
        count = INTERVAL // colima.TRIM_SLOT_MINIMUM_SECONDS + 1
        with self.assertRaisesRegex(colima.AnsibleFilterError, rf"{count} hosts.*github_runner_cluster_colima_trim_interval_seconds"):
            colima.cluster_colima_trim_schedule(topology(count), "server0", INTERVAL)

    def test_the_slot_follows_the_position_in_the_topology_and_not_the_name(self) -> None:
        group = topology_filters.github_runner_cluster_topology(["zulu", "alpha", "mike"], {"zulu": {}, "alpha": {}, "mike": {}}, 5, 6443)
        self.assertEqual([colima.cluster_colima_trim_schedule(group, host, INTERVAL)["calendar"] for host in ("zulu", "alpha", "mike")], ["*-*-* *:00/5:00 UTC", "*-*-* *:01/5:40 UTC", "*-*-* *:03/5:20 UTC"])

    def test_an_agent_that_never_votes_takes_no_slot_from_the_servers(self) -> None:
        alone, crowded = topology(3), topology(3, agents=20)
        self.assertEqual(colima.cluster_colima_trim_schedule(alone, "server1", INTERVAL), colima.cluster_colima_trim_schedule(crowded, "server1", INTERVAL))
        self.assertEqual(len(starts(colima.cluster_colima_trim_schedule(crowded, "agent19", INTERVAL)["calendar"])), HOUR // INTERVAL)

    def test_an_interval_that_does_not_repeat_evenly_within_the_hour_is_refused(self) -> None:
        for interval in (0, 45, 90, 420, 7200, "often", ""):
            with self.subTest(interval=interval), self.assertRaisesRegex(colima.AnsibleFilterError, "github_runner_cluster_colima_trim_interval_seconds"):
                colima.cluster_colima_trim_schedule(topology(3), "server0", interval)


def shown(timer: dict[str, str] | None = None, service: dict[str, str] | None = None) -> str:
    """What `systemctl show` prints for the trim's timer and service: one block of properties per unit."""
    timer_unit = {"Id": f"{UNIT}.timer", "ActiveState": "active", "SubState": "waiting", "UnitFileState": "enabled", "NeedDaemonReload": "no", "NextElapseUSecRealtime": "Tue 2030-01-01 00:01:40 UTC", "Result": "success"}
    service_unit = {
        "Id": f"{UNIT}.service", "ActiveState": "inactive", "SubState": "dead", "UnitFileState": "static", "NeedDaemonReload": "no", "Result": "success",
        "ExecStart": "{ path=/usr/sbin/fstrim ; argv[]=/usr/sbin/fstrim --all ; ignore_errors=no ; start_time=[n/a] ; stop_time=[n/a] ; pid=0 ; code=(null) ; status=0/0 }",
    }
    return "\n".join("".join(f"{key}={value}\n" for key, value in unit.items()) for unit in (timer_unit | (timer or {}), service_unit | (service or {})))


GUEST = f"Filesystem 1B-blocks Used Avail\n/dev/vdb1 {118 * GIB} {60 * GIB} {52 * GIB}\n"
ROOT_ONLY = "/boot: 0 B (dry run) trimmed on /dev/vda16\n/: 0 B (dry run) trimmed on /dev/vda1\n"
COVERED = "/mnt/lima-colima: 0 B (dry run) trimmed on /dev/vdb1\n" + ROOT_ONLY


class TrimGuardTest(unittest.TestCase):
    def test_a_scheduled_trim_gives_its_own_command_as_a_dry_run(self) -> None:
        self.assertEqual(colima.cluster_colima_trim_dry_run(shown(), UNIT), ["/usr/sbin/fstrim", "--all", "--dry-run", "--verbose"])

    def test_the_command_read_is_the_one_systemd_runs(self) -> None:
        service = {"ExecStart": "{ path=/sbin/fstrim ; argv[]=/sbin/fstrim --listed-in /etc/fstab:/proc/self/mountinfo ; ignore_errors=no ; start_time=[n/a] }"}
        self.assertEqual(colima.cluster_colima_trim_dry_run(shown(service=service), UNIT), ["/sbin/fstrim", "--listed-in", "/etc/fstab:/proc/self/mountinfo", "--dry-run", "--verbose"])

    def test_a_timer_that_will_not_run_the_trim_is_refused(self) -> None:
        cases: list[tuple[dict[str, str], str]] = [
            ({"ActiveState": "inactive"}, "not active"),
            ({"UnitFileState": "disabled"}, "not enabled"),
            ({"UnitFileState": ""}, "not enabled"),
            ({"NextElapseUSecRealtime": ""}, "no next run"),
            ({"NextElapseUSecRealtime": "n/a"}, "no next run"),
            ({"NeedDaemonReload": "yes"}, "daemon-reload"),
            ({"Result": "resources"}, "resources"),
        ]
        for timer, message in cases:
            with self.subTest(timer=timer), self.assertRaisesRegex(colima.AnsibleFilterError, message):
                colima.cluster_colima_trim_dry_run(shown(timer), UNIT)

    def test_a_timer_whose_trim_is_running_now_needs_no_next_run(self) -> None:
        colima.cluster_colima_trim_dry_run(shown({"SubState": "running", "NextElapseUSecRealtime": ""}), UNIT)

    def test_a_last_run_that_failed_is_refused(self) -> None:
        for result in ("exit-code", "signal"):
            with self.subTest(result=result), self.assertRaisesRegex(colima.AnsibleFilterError, f"last run.*{result}"):
                colima.cluster_colima_trim_dry_run(shown(service={"Result": result}), UNIT)

    def test_a_last_run_the_slot_skipped_or_cut_off_did_not_fail(self) -> None:
        for result in ("exec-condition", "timeout"):
            with self.subTest(result=result):
                colima.cluster_colima_trim_dry_run(shown(service={"Result": result}), UNIT)

    def test_a_service_that_runs_something_other_than_one_fstrim_is_refused(self) -> None:
        for start in ("", "{ path=/bin/rm ; argv[]=/bin/rm -rf /x ; ignore_errors=no }"):
            with self.subTest(start=start), self.assertRaisesRegex(colima.AnsibleFilterError, "fstrim"):
                colima.cluster_colima_trim_dry_run(shown(service={"ExecStart": start}), UNIT)

    def test_output_that_names_neither_unit_is_refused(self) -> None:
        with self.assertRaisesRegex(colima.AnsibleFilterError, "systemctl show"):
            colima.cluster_colima_trim_dry_run("", UNIT)

    def test_a_trim_that_reaches_the_data_disks_device_covers_it_wherever_it_is_mounted(self) -> None:
        # fstrim trims a device once, at one of its mounts, so the mount it names need not be Docker's.
        self.assertEqual(colima.cluster_colima_trim_mount(COVERED, GUEST), "/mnt/lima-colima")

    def test_a_trim_that_leaves_the_data_disk_out_is_refused(self) -> None:
        for output in (ROOT_ONLY, ""):
            with self.subTest(output=output), self.assertRaisesRegex(colima.AnsibleFilterError, "/dev/vdb1.*not covered"):
                colima.cluster_colima_trim_mount(output, GUEST)


class TrimGapTest(unittest.TestCase):
    """The figures of a server node: a 120 GiB device whose filesystem df gives as 118 GiB, 16.8 GiB of it used."""

    def gap(self, allocated_gib: float, rate: Any = DEFAULTS["github_runner_cluster_colima_disk_write_rate_gib_per_hour"], servers: int = 3) -> dict[str, Any]:
        df = f"Filesystem 1B-blocks Used Avail\n/dev/vdb1 {118 * GIB} {int(16.8 * GIB)} {95 * GIB}\n"
        result: dict[str, Any] = colima.cluster_colima_trim_gap(f"{int(allocated_gib * GIB) // 1024}\t/datadisk\n", df, f"{120 * GIB}\n", rate, colima.cluster_colima_trim_schedule(topology(servers), "server0", INTERVAL))
        return result

    def test_a_file_just_trimmed_is_accepted(self) -> None:
        self.assertEqual(self.gap(23.4)["problem"], "")

    def test_a_file_that_grew_for_45_minutes_without_a_trim_is_refused(self) -> None:
        self.assertRegex(self.gap(50.4)["problem"], r"50\.4 GiB.*uses 16\.8 GiB: 33\.6 GiB apart")

    def test_the_gap_allowed_is_the_metadata_and_the_writes_of_an_interval_and_a_slot(self) -> None:
        self.assertEqual(self.gap(20, rate=36)["allowed_bytes"], 2 * GIB + 36 * GIB * (300 + 100) // HOUR)
        self.assertEqual(self.gap(20, rate=36, servers=5)["allowed_bytes"], 2 * GIB + 36 * GIB * (300 + 60) // HOUR)
        self.assertEqual((self.gap(22.7, rate=36)["problem"], bool(self.gap(22.9, rate=36)["problem"])), ("", True))

    def test_a_write_rate_that_is_not_set_is_refused(self) -> None:
        with self.assertRaisesRegex(colima.AnsibleFilterError, "github_runner_cluster_colima_disk_write_rate_gib_per_hour"):
            self.gap(20, rate="")


# Stands in for docker (the VM's commands arrive through `docker run ... nsenter ... --`), df and du. The VM is a directory: files/ for its file system, and the properties systemctl shows, which `enable --now` sets.
STUB = """
import json, os, sys
stub, name, args = os.environ["STORAGE_STUB"], os.path.basename(sys.argv[0]), sys.argv[1:]
vm = os.path.join(stub, "vm")
GIB = 1024 ** 3
def path(file):
    return os.path.join(vm, file.lstrip("/"))
if name in ("du", "df") and not os.path.exists(args[-1]):
    sys.exit(name + ": " + args[-1] + ": No such file or directory")
if name == "du":
    # The file's size in GiB at each reading in turn, the last one from then on.
    sizes_file = os.path.join(stub, "file-gib")
    sizes = open(sizes_file).read().split()
    open(sizes_file, "w").write(" ".join(sizes[1:] or sizes))
    with open(os.path.join(stub, "du.log"), "a") as log:
        log.write(sizes[0] + "\\n")
    with open(os.path.join(stub, "du-paths.log"), "a") as log:
        log.write(args[-1] + "\\n")
    print("%d\\t%s" % (int(sizes[0]) * GIB // 1024, args[-1]))
elif name == "df":
    print("Filesystem 1024-blocks Used Available Capacity Mounted\\n/dev/disk3 900000000 1 %d 98%% /" % (500 * GIB // 1024))
elif args[0] == "info":
    print("/var/lib/docker")
else:
    command = args[args.index("--") + 1:]
    with open(os.path.join(stub, "calls.log"), "a") as log:
        log.write(" ".join(command) + "\\n")
    state_file = os.path.join(stub, "units.json")
    state = json.load(open(state_file)) if os.path.exists(state_file) else {"timer": {"ActiveState": "inactive", "UnitFileState": "", "NextElapseUSecRealtime": ""}, "service": {}}
    sudo = command[0] == "sudo"
    command = command[1:] if sudo else command
    if command[0] == "cat":
        if not os.path.exists(path(command[1])):
            sys.exit(1)
        print(open(path(command[1])).read(), end="")
    elif sudo and command[0] == "tee":
        os.makedirs(os.path.dirname(path(command[1])), exist_ok=True)
        open(path(command[1]), "w").write(sys.stdin.read())
    elif sudo and command[:2] == ["systemctl", "daemon-reload"]:
        pass
    elif sudo and command[:3] == ["systemctl", "enable", "--now"]:
        state["timer"] = {}
        json.dump(state, open(state_file, "w"))
    elif command[:2] == ["systemctl", "show"]:
        wanted = command[2].split("=")[1].split(",")
        units = json.load(open(os.path.join(stub, "shown.json")))
        blocks = []
        for unit in command[3:]:
            kind = unit.rsplit(".", 1)[1]
            properties = {**units[kind], **state[kind]}
            blocks.append("".join("%s=%s\\n" % (key, properties[key]) for key in wanted if key in properties))
        print("\\n".join(blocks), end="")
    elif command[0] == "df":
        print(open(os.path.join(stub, "guest-df")).read(), end="")
    elif command[0] == "lsblk":
        print(open(os.path.join(stub, "discard")).read(), 120 * GIB)
    elif command == ["/usr/sbin/fstrim", "--all", "--dry-run", "--verbose"]:
        print(open(os.path.join(stub, "dry-run")).read(), end="")
    else:
        sys.exit("unexpected command in the VM: " + " ".join(command))
"""


class TrimRoleTest(unittest.TestCase):
    def setUp(self) -> None:
        self.work = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.work)
        binaries = self.work / "bin"
        binaries.mkdir()
        for name in ("docker", "df", "du"):
            (binaries / name).write_text(f"#!{sys.executable}\n{STUB}")
            (binaries / name).chmod(0o755)
        timer, service = ({key: value for key, value in (line.split("=", 1) for line in block.splitlines())} for block in shown().split("\n\n"))
        (self.work / "shown.json").write_text(json.dumps({"timer": timer, "service": service}))
        (self.work / "guest-df").write_text(GUEST)
        (self.work / "discard").write_text("4294966784")
        (self.work / "file-gib").write_text("64")
        (self.work / "dry-run").write_text(COVERED)
        self.make_disk(".colima", "colima")
        self.inventory = self.work / "inventory.yml"
        self.inventory.write_text(yaml.safe_dump({"all": {"hosts": {"first": None, "second": None, "third": None}}}))

    def make_disk(self, colima_home: str, profile_id: str) -> Path:
        """The data disk's file where Colima creates it, in a Colima home under the host's home directory."""
        disk = self.work / colima_home / "_lima" / "_disks" / profile_id / "datadisk"
        disk.parent.mkdir(parents=True)
        disk.touch()
        return disk

    def run_role(self, *args: str, host: str = "second", **variables: Any) -> subprocess.CompletedProcess[str]:
        env = {
            **os.environ,
            "PATH": f"{self.work / 'bin'}{os.pathsep}{os.environ['PATH']}",
            "STORAGE_STUB": str(self.work),
            "ANSIBLE_COLLECTIONS_PATH": str(ROOT / "playbooks" / "collections"),
            "ANSIBLE_RETRY_FILES_ENABLED": "false",
            "ANSIBLE_NOCOLOR": "true",
        }
        extra = {
            "storage_home": str(self.work),
            "github_runner_cluster_runtime_environment": {},
            "github_runner_cluster_runtime_colima_home": "",
            "github_runner_cluster_dir": str(self.work / "node"),
            "ansible_python_interpreter": sys.executable,
            **variables,
        }
        return subprocess.run([ANSIBLE_PLAYBOOK, "-i", str(self.inventory), "--limit", host, str(RUN), "-e", json.dumps(extra), *args], capture_output=True, text=True, check=False, cwd=self.work, env=env)

    def unit(self, kind: str) -> str:
        return (self.work / "vm" / "etc" / "systemd" / "system" / f"{UNIT}.{kind}").read_text()

    def changes(self) -> list[str]:
        return [line for line in (self.work / "calls.log").read_text().splitlines() if line.startswith("sudo ")]

    def test_the_trim_is_installed_in_the_servers_slot_and_proved_to_cover_the_data_disk(self) -> None:
        result = self.run_role()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("/usr/sbin/fstrim --all --dry-run --verbose", (self.work / "calls.log").read_text())
        timer, service = self.unit("timer"), self.unit("service")
        self.assertIn("\nOnCalendar=*-*-* *:01/5:40 UTC\n", timer)
        self.assertIn("\nAccuracySec=1s\n", timer)
        # A boot-relative timer would put two voters' trims wherever their boots happened to fall.
        self.assertNotRegex(timer, r"OnBootSec|OnUnitActiveSec|OnActiveSec|RandomizedDelaySec")
        schedule = colima.cluster_colima_trim_schedule(topology(3), "server1", INTERVAL)
        for line in (f"TimeoutStartSec={schedule['run_seconds']}s", "TimeoutStartFailureMode=kill", "ExecStart=/usr/sbin/fstrim --all", "Nice=19", "CPUSchedulingPolicy=idle", "CPUWeight=idle", "IOSchedulingClass=idle"):
            self.assertIn(f"\n{line}\n", service + "\n")

    def test_the_service_starts_only_early_in_its_own_slot(self) -> None:
        self.run_role()
        match = re.search(r"^ExecCondition=/bin/sh -c '(.*)'$", self.unit("service"), re.MULTILINE)
        assert match is not None
        # systemd's own unescaping: %% is a percent sign and $$ a dollar sign.
        condition = match[1].replace("%%", "%").replace("$$", "$")
        schedule = colima.cluster_colima_trim_schedule(topology(3), "server1", INTERVAL)
        date = self.work / "bin" / "date"
        begins = starts(schedule["calendar"])
        late = schedule["late_seconds"]
        for begin in (begins[0], begins[-1]):
            for after, allowed in ((-1, False), (0, True), (late, True), (late + 1, False), (schedule["slot_seconds"], False)):
                with self.subTest(begin=begin, after=after):
                    # An hour well past the epoch, since the clock hour and the epoch's own hours are the same in UTC.
                    date.write_text(f"#!/bin/sh\n[ \"$1\" = +%s ] && echo {500000 * HOUR + begin + after}\n")
                    date.chmod(0o755)
                    done = subprocess.run(["/bin/sh", "-c", condition], check=False, env={"PATH": f"{self.work / 'bin'}:/usr/bin:/bin"}, capture_output=True, text=True)
                    self.assertEqual((done.returncode == 0, done.stderr), (allowed, ""))

    def test_a_second_run_changes_nothing(self) -> None:
        self.run_role()
        before = len(self.changes())
        result = self.run_role()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.changes()[before:], [])

    def test_a_trim_that_leaves_the_data_disk_out_fails_the_run(self) -> None:
        (self.work / "dry-run").write_text(ROOT_ONLY)
        result = self.run_role()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("not covered", result.stdout + result.stderr)

    def test_a_file_the_next_trim_brings_down_is_waited_for(self) -> None:
        (self.work / "file-gib").write_text("100 64")
        result = self.run_role(github_runner_cluster_colima_trim_poll_seconds=1)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual((self.work / "du.log").read_text().split(), ["100", "64"])

    def test_a_file_larger_than_the_guests_use_explains_fails_a_check_run_at_once(self) -> None:
        self.run_role()
        (self.work / "du.log").unlink()
        (self.work / "file-gib").write_text("100")
        result = self.run_role("--check")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("not returning the blocks the node frees", result.stdout + result.stderr)
        self.assertEqual((self.work / "du.log").read_text().split(), ["100"])

    def test_a_disk_that_cannot_discard_needs_no_trim(self) -> None:
        # Nothing returns such a disk's blocks to the host; the role bounds or refuses it by its size instead.
        (self.work / "discard").write_text("0")
        (self.work / "dry-run").write_text(ROOT_ONLY)
        result = self.run_role()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_the_file_measured_is_the_profiles_own_wherever_its_colima_home_is(self) -> None:
        # An empty home is Colima's own default, ~/.colima, which is what most hosts have.
        for home, profile, profile_id in (("", "default", "colima"), ("", "node", "colima-node"), (".colima-node", "default", "colima")):
            with self.subTest(home=home, profile=profile):
                disk = self.work / (home or ".colima") / "_lima" / "_disks" / profile_id / "datadisk"
                if not disk.exists():
                    self.make_disk(home or ".colima", profile_id)
                (self.work / "du-paths.log").unlink(missing_ok=True)
                result = self.run_role("--check", storage_profile=profile, github_runner_cluster_runtime_colima_home=str(self.work / home) if home else "")
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertEqual((self.work / "du-paths.log").read_text().split(), [str(disk)])

    def test_the_ceiling_the_node_runs_with_is_read_back_from_whatever_env_the_host_has(self) -> None:
        node = self.work / "node"
        node.mkdir()
        # The host backs the whole filesystem, so without an applied ceiling there is none.
        none, kept = "second may hold its whole guest filesystem (derived from", "second may hold 108 GiB (kept from"
        for name, text, said in (("without the line", "K3S_NODE_NAME=second\n", none), ("empty", "", none), ("with the line", "K3S_NODE_NAME=second\nK3S_STORAGE_CEILING_GIB=108\nK3S_ROLE=server\n", kept)):
            with self.subTest(env=name):
                (node / ".env").write_text(text)
                result = self.run_role("--check", "-v")
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertIn(said, re.sub(r"\s+", " ", result.stdout))

    def test_a_check_run_before_the_timer_is_there_reports_it_and_passes(self) -> None:
        result = self.run_role("--check")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.changes(), [])
        self.assertIn(f"systemctl enable --now {UNIT}.timer in the VM", result.stdout)
        self.assertNotIn("--dry-run", (self.work / "calls.log").read_text())

    def test_a_check_run_on_an_installed_node_checks_the_coverage(self) -> None:
        self.run_role()
        self.assertEqual(self.run_role("--check").returncode, 0)
        (self.work / "dry-run").write_text(ROOT_ONLY)
        result = self.run_role("--check")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("not covered", result.stdout + result.stderr)

    @unittest.skipUnless(shutil.which("systemd-analyze"), "systemd-analyze reads the units, and only a Linux host has it")
    def test_systemd_reads_the_units_as_they_are_meant(self) -> None:
        self.run_role()
        units = self.work / "vm" / "etc" / "systemd" / "system"
        verified = subprocess.run(["systemd-analyze", "verify", str(units / f"{UNIT}.timer"), str(units / f"{UNIT}.service")], check=False, capture_output=True, text=True)
        self.assertEqual([line for line in verified.stderr.splitlines() if UNIT in line], [])
        for interval in INTERVALS:
            slots = topology(1 if interval < 2 * colima.TRIM_SLOT_MINIMUM_SECONDS else 2)
            for host in slots["servers"]:
                calendar = colima.cluster_colima_trim_schedule(slots, host, interval)["calendar"]
                with self.subTest(calendar=calendar):
                    count = HOUR // interval
                    printed = subprocess.run(["systemd-analyze", "calendar", f"--iterations={count}", calendar], check=True, capture_output=True, text=True, env={**os.environ, "TZ": "UTC", "LC_ALL": "C"}).stdout
                    elapses = [int(minute) * 60 + int(second) for minute, second in re.findall(r"(?:Next elapse|Iteration #\d+|Iter\. #\d+): \w+ [\d-]+ \d\d:(\d\d):(\d\d)", printed)]
                    self.assertEqual(sorted(elapses), starts(calendar), printed)


if __name__ == "__main__":
    unittest.main()
