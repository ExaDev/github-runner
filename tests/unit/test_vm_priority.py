"""Tests for the cluster role's VM priority daemon (tasks/vm_priority.yml): the defaults and the argument specification that checks them, the launchd property list, files/vm-priority.sh run against stand-in ps and renice, and the tasks run through the role against the launchctl, plutil and sudo stand-ins of runtime_autostart_support.py."""

from __future__ import annotations

import json
import os
import plistlib
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

import yaml
from runtime_autostart_support import ANSIBLE_PLAYBOOK, DEFAULTS, RENDER, ROLE, RoleFixture, ansible_env, failed_task

SCRIPT = ROLE / "files" / "vm-priority.sh"
LABEL = "com.exadev.github-runner.vm-priority"
SPECS: dict[str, Any] = yaml.safe_load((ROLE / "meta" / "argument_specs.yml").read_text())["argument_specs"]
VM = "/System/Library/Frameworks/Virtualization.framework/Versions/A/XPCServices/com.apple.Virtualization.VirtualMachine.xpc/Contents/MacOS/com.apple.Virtualization.VirtualMachine"


class DefaultsTest(unittest.TestCase):
    def test_the_vms_get_nice_minus_ten_re_applied_every_ten_seconds(self) -> None:
        self.assertEqual(DEFAULTS["github_runner_cluster_vm_priority_nice"], -10)
        self.assertEqual(DEFAULTS["github_runner_cluster_vm_priority_interval"], 10)

    def test_it_is_on_for_a_colima_host_only_unless_a_host_says_so(self) -> None:
        self.assertEqual(DEFAULTS["github_runner_cluster_vm_priority"], "{{ github_runner_cluster_effective_runtime.kind == 'colima' }}")

    def test_the_daemon_and_its_script_are_roots_and_outside_any_users_home(self) -> None:
        self.assertEqual(DEFAULTS["github_runner_cluster_vm_priority_label"], LABEL)
        self.assertEqual(DEFAULTS["github_runner_cluster_vm_priority_plist"], "/Library/LaunchDaemons/{{ github_runner_cluster_vm_priority_label }}.plist")
        self.assertEqual(DEFAULTS["github_runner_cluster_vm_priority_dir"], "/Library/Application Support/exadev-github-runner")
        self.assertEqual(DEFAULTS["github_runner_cluster_vm_priority_log"], "/Library/Logs/{{ github_runner_cluster_vm_priority_label }}.log")
        # Only system directories: a Homebrew prefix is writable by its user, and root must not run a program that user can replace.
        self.assertEqual(DEFAULTS["github_runner_cluster_vm_priority_path"], "/usr/bin:/bin:/usr/sbin:/sbin")

    def test_every_variable_is_in_the_readme(self) -> None:
        readme = (ROLE / "README.md").read_text()
        for name in DEFAULTS:
            if name.startswith("github_runner_cluster_vm_priority"):
                with self.subTest(name=name):
                    self.assertIn(f"`{name}`", readme)


class SpecTest(unittest.TestCase):
    def test_the_nice_value_must_be_an_integer_from_minus_twenty_to_minus_one(self) -> None:
        options = SPECS["vm_priority"]["options"]
        nice = options["github_runner_cluster_vm_priority_nice"]
        self.assertEqual(nice["type"], "int")
        self.assertEqual(nice["choices"], list(range(-20, 0)))
        self.assertEqual(nice["default"], DEFAULTS["github_runner_cluster_vm_priority_nice"])
        interval = options["github_runner_cluster_vm_priority_interval"]
        self.assertEqual((interval["type"], interval["default"]), ("int", DEFAULTS["github_runner_cluster_vm_priority_interval"]))

    def test_the_main_entry_point_still_declares_the_native_nodes_variables_only(self) -> None:
        self.assertEqual([name for name in SPECS["main"]["options"] if "vm_priority" in name], [])


class PlistTest(unittest.TestCase):
    @staticmethod
    def render(**role_vars: Any) -> bytes:
        with tempfile.TemporaryDirectory() as work:
            output = Path(work) / "daemon.plist"
            extra = Path(work) / "extra.json"
            extra.write_text(json.dumps({"plist_output": str(output), "plist_template": "vm-priority-launchd.plist.j2", **role_vars}))
            result = subprocess.run([ANSIBLE_PLAYBOOK, str(RENDER), "-e", f"@{extra}"], env=ansible_env(), cwd=work, capture_output=True, text=True, check=False)
            assert result.returncode == 0, result.stdout + result.stderr
            return output.read_bytes()

    def test_it_runs_the_script_as_root_at_load_and_every_interval(self) -> None:
        plist = plistlib.loads(self.render())
        self.assertEqual(plist["Label"], LABEL)
        self.assertNotIn("UserName", plist, "root, which alone may lower a nice value or change another user's process")
        self.assertEqual(plist["ProgramArguments"], ["/bin/bash", "/Library/Application Support/exadev-github-runner/vm-priority.sh"])
        self.assertEqual(plist["EnvironmentVariables"], {"PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "VM_PRIORITY_NICE": "-10"})
        self.assertEqual(plist["StartInterval"], 10)
        self.assertIs(plist["RunAtLoad"], True)
        self.assertNotIn("KeepAlive", plist)
        self.assertEqual((plist["StandardOutPath"], plist["StandardErrorPath"]), (f"/Library/Logs/{LABEL}.log", f"/Library/Logs/{LABEL}.log"))

    def test_it_passes_on_the_configured_value_and_interval(self) -> None:
        plist = plistlib.loads(self.render(github_runner_cluster_vm_priority_nice=-5, github_runner_cluster_vm_priority_interval=30))
        self.assertEqual((plist["EnvironmentVariables"]["VM_PRIORITY_NICE"], plist["StartInterval"]), ("-5", 30))

    @unittest.skipIf(shutil.which("plutil") is None, "plutil is macOS's")
    def test_plutil_accepts_it(self) -> None:
        with tempfile.NamedTemporaryFile(suffix=".plist") as file:
            file.write(self.render())
            file.flush()
            subprocess.run(["plutil", "-lint", file.name], check=True, capture_output=True)


# Stands in for ps and renice. ps prints $VM_STUB/ps, the "<pid> <nice> <command>" lines of `ps -Ao pid=,nice=,comm=`; renice sets a listed pid's nice in that file and logs its arguments to $VM_STUB/renice.log, fails for a pid ps does not list, and fails for every pid listed in $VM_STUB/refuse.
SCRIPT_STUB = """#!{python}
import os, sys
stub = os.environ["VM_STUB"]
name = os.path.basename(sys.argv[0])
args = sys.argv[1:]
listing = os.path.join(stub, "ps")
if name == "ps":
    if args != ["-Ao", "pid=,nice=,comm="]:
        sys.exit("unexpected ps call: " + " ".join(args))
    print(open(listing).read(), end="")
elif name == "renice":
    with open(os.path.join(stub, "renice.log"), "a") as log:
        log.write(" ".join(args) + "\\n")
    if len(args) != 3 or args[1] != "-p":
        sys.exit("unexpected renice call: " + " ".join(args))
    refused = open(os.path.join(stub, "refuse")).read().split() if os.path.exists(os.path.join(stub, "refuse")) else []
    if args[2] in refused:
        sys.exit("renice: " + args[2] + ": setpriority: Permission denied")
    lines = open(listing).read().splitlines()
    found = False
    for index, line in enumerate(lines):
        pid, _, command = line.split(None, 2)
        if pid == args[2]:
            lines[index] = pid + " " + args[0] + " " + command
            found = True
    if not found:
        sys.exit("renice: " + args[2] + ": getpriority: No such process")
    open(listing, "w").write("\\n".join(lines) + "\\n")
else:
    sys.exit("unexpected stand-in: " + name)
"""


class ScriptTest(unittest.TestCase):
    def setUp(self) -> None:
        self.work = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.work)
        self.bin = self.work / "bin"
        self.bin.mkdir()
        for name in ("ps", "renice"):
            tool = self.bin / name
            tool.write_text(SCRIPT_STUB.format(python=sys.executable))
            tool.chmod(0o755)

    def run_script(self, listing: str, nice: str = "-10") -> subprocess.CompletedProcess[str]:
        (self.work / "ps").write_text(listing)
        # The stand-ins, then the system directories for the shell's own tools, as the daemon's PATH has.
        env = {"PATH": f"{self.bin}:/usr/bin:/bin", "VM_STUB": str(self.work), "VM_PRIORITY_NICE": nice}
        return subprocess.run(["/bin/bash", str(SCRIPT)], capture_output=True, text=True, env=env, check=False)

    def renices(self) -> list[str]:
        log = self.work / "renice.log"
        return log.read_text().splitlines() if log.exists() else []

    def nice_of(self, pid: str) -> str:
        return next(line.split()[1] for line in (self.work / "ps").read_text().splitlines() if line.split()[0] == pid)

    def test_it_renices_each_vm_process_by_pid_to_the_value_and_nothing_else(self) -> None:
        listing = "\n".join([
            f"101 0 {VM}",
            "102 0 /usr/local/bin/limactl",
            f"103 5 {VM}",
            # The same name outside the system's Virtualization.framework is any user's program, which must not be given a higher priority.
            "104 0 /Users/example/bin/com.apple.Virtualization.VirtualMachine",
            "105 0 /System/Library/Frameworks/Virtualization.framework/Versions/A/XPCServices/com.apple.Virtualization.Installation.xpc/Contents/MacOS/com.apple.Virtualization.Installation",
            "106 0 /Applications/Some App.app/Contents/MacOS/Some App",
        ]) + "\n"
        result = self.run_script(listing)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.renices(), ["-10 -p 101", "-10 -p 103"])
        self.assertEqual([self.nice_of(pid) for pid in ("101", "102", "103", "104", "105", "106")], ["-10", "0", "-10", "0", "0", "0"])
        self.assertRegex(result.stdout, r"(?m)^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ pid 101 nice 0 -> -10$")
        self.assertRegex(result.stdout, r"(?m) pid 103 nice 5 -> -10$")
        self.assertEqual(len(result.stdout.splitlines()), 2, result.stdout)

    def test_it_sets_the_configured_value_whichever_side_the_current_one_is_on(self) -> None:
        result = self.run_script(f"101 -20 {VM}\n", nice="-5")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.renices(), ["-5 -p 101"])

    def test_it_does_nothing_and_says_nothing_when_every_vm_is_at_the_value_already(self) -> None:
        result = self.run_script(f"101 -10 {VM}\n102 0 /usr/libexec/other\n")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.renices(), [])
        self.assertEqual((result.stdout, result.stderr), ("", ""))

    def test_a_second_run_changes_nothing(self) -> None:
        self.run_script(f"101 0 {VM}\n")
        listing = (self.work / "ps").read_text()
        (self.work / "renice.log").unlink()
        result = self.run_script(listing)
        self.assertEqual((result.returncode, self.renices(), result.stdout), (0, [], ""))

    def test_no_vm_at_all_is_no_error(self) -> None:
        result = self.run_script("1 0 /sbin/launchd\n")
        self.assertEqual((result.returncode, self.renices(), result.stdout), (0, [], ""))

    def test_a_vm_that_exits_before_it_is_reniced_is_logged_and_the_others_still_are(self) -> None:
        # pid 999999 is listed but stands for a process that has gone: renice is refused, and kill -0 finds no such process.
        (self.work / "refuse").write_text("999999\n")
        result = self.run_script(f"999999 0 {VM}\n101 0 {VM}\n")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.renices(), ["-10 -p 999999", "-10 -p 101"])
        self.assertIn("pid 999999 exited before it was reniced", result.stdout)
        self.assertEqual(self.nice_of("101"), "-10")

    def test_a_live_vm_that_cannot_be_reniced_fails_the_run_after_the_others_are_done(self) -> None:
        # This test's own process is live, so kill -0 finds it, and the refusal is a real failure.
        live = str(os.getpid())
        (self.work / "refuse").write_text(live + "\n")
        result = self.run_script(f"{live} 0 {VM}\n101 0 {VM}\n")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.renices(), [f"-10 -p {live}", "-10 -p 101"])
        self.assertIn(f"pid {live}", result.stderr)
        self.assertIn("Permission denied", result.stderr)
        self.assertEqual(self.nice_of("101"), "-10")

    def test_a_value_outside_minus_twenty_to_minus_one_is_refused_before_anything_changes(self) -> None:
        for nice in ("0", "5", "-21", "-1.5", "", "ten", "--10"):
            with self.subTest(nice=nice):
                result = self.run_script(f"101 0 {VM}\n", nice=nice)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(self.renices(), [])
                self.assertIn("VM_PRIORITY_NICE", result.stderr)


class RuntimeIncludeTest(unittest.TestCase):
    def test_the_runtime_tasks_include_it_before_they_fail_on_a_runtime_that_is_down(self) -> None:
        # Before the failure, so a host whose runtime is down still gets the daemon, whose VMs need it as soon as they start again.
        tasks = yaml.safe_load((ROLE / "tasks" / "runtime.yml").read_text())
        names = [task.get("ansible.builtin.include_tasks") or ("fail" if "ansible.builtin.fail" in task else None) for task in tasks]
        self.assertIn("vm_priority.yml", names)
        self.assertEqual(names.index("vm_priority.yml") + 1, names.index("fail"))
        self.assertNotIn("when", tasks[names.index("vm_priority.yml")], "the tasks follow github_runner_cluster_vm_priority, on or off, themselves")


class RoleTest(RoleFixture):
    @property
    def daemon(self) -> Path:
        return self.daemons / f"{LABEL}.plist"

    @property
    def script(self) -> Path:
        return self.work / "vm-priority" / "vm-priority.sh"

    def run_priority(self, *extra: str, on: bool = True, **variables: Any) -> subprocess.CompletedProcess[str]:
        return self.run_role(*extra, tasks="vm_priority", github_runner_cluster_vm_priority=on, **variables)

    def test_the_daemon_is_installed_and_loaded_into_the_system_domain_as_root(self) -> None:
        result = self.run_priority()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.changes(), [f"- launchctl bootstrap system {self.daemon}"])
        self.assertTrue((self.stub / "vm-priority-daemon-loaded").exists())
        plist = plistlib.loads(self.daemon.read_bytes())
        self.assertEqual((plist["Label"], plist["ProgramArguments"][1]), (LABEL, str(self.script)))
        self.assertEqual(self.daemon.stat().st_mode & 0o777, 0o644)
        self.assertEqual(self.script.stat().st_mode & 0o777, 0o755)
        self.assertEqual(self.script.read_bytes(), SCRIPT.read_bytes())
        # The stand-in launchctl refuses the system domain without root, and the run passed, so the load went through sudo.
        self.assertEqual(len(self.system_calls()), 1)

    def test_a_second_run_changes_nothing_and_loads_nothing(self) -> None:
        self.run_priority()
        before = len(self.calls())
        result = self.run_priority()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.recap(result)["changed"], 0, result.stdout)
        self.assertEqual([call for call in self.calls()[before:] if "launchctl print" not in call], [])

    def test_a_changed_daemon_is_unloaded_before_it_is_loaded_again(self) -> None:
        self.run_priority()
        before = len(self.changes())
        result = self.run_priority(github_runner_cluster_vm_priority_nice=-15)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.changes()[before:], [f"- launchctl bootout system/{LABEL}", f"- launchctl bootstrap system {self.daemon}"])
        self.assertEqual(plistlib.loads(self.daemon.read_bytes())["EnvironmentVariables"]["VM_PRIORITY_NICE"], "-15")

    def test_a_daemon_in_place_but_not_loaded_is_loaded(self) -> None:
        self.run_priority()
        (self.stub / "vm-priority-daemon-loaded").unlink()
        before = len(self.changes())
        result = self.run_priority()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.changes()[before:], [f"- launchctl bootstrap system {self.daemon}"])

    def test_a_changed_script_needs_no_reload_since_every_run_reads_it_afresh(self) -> None:
        self.run_priority()
        self.script.write_text("#!/bin/bash\n")
        before = len(self.changes())
        result = self.run_priority()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.changes()[before:], [])
        self.assertEqual(self.script.read_bytes(), SCRIPT.read_bytes())

    def test_turned_off_it_unloads_the_daemon_and_removes_its_files(self) -> None:
        self.run_priority()
        before = len(self.changes())
        result = self.run_priority(on=False)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.changes()[before:], [f"- launchctl bootout system/{LABEL}"])
        self.assertFalse(self.daemon.exists())
        self.assertFalse(self.script.exists())
        self.assertFalse((self.stub / "vm-priority-daemon-loaded").exists())

    def test_turned_off_on_a_host_that_never_had_it_it_does_nothing_and_needs_no_root(self) -> None:
        result = self.run_priority(on=False)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.recap(result)["changed"], 0, result.stdout)
        self.assertEqual(self.changes(), [])
        self.assertFalse((self.stub / "sudo.log").exists())

    def test_it_is_on_by_default_for_colima_and_off_for_any_other_runtime(self) -> None:
        # The role's own default for the switch, which the fixture turns off, with the runtime kind runtime.yml works out stood in for.
        for kind, loaded in (("colima", True), ("docker_desktop", False), ("other", False)):
            with self.subTest(kind=kind):
                self.forget()
                result = self.run_role(tasks="vm_priority", github_runner_cluster_vm_priority=DEFAULTS["github_runner_cluster_vm_priority"], github_runner_cluster_effective_runtime={"kind": kind, "colima_profile": "default"})
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertIs((self.stub / "vm-priority-daemon-loaded").exists(), loaded)
                self.assertIs(self.daemon.exists(), loaded)

    def test_a_nice_value_outside_minus_twenty_to_minus_one_stops_the_run_before_anything_changes(self) -> None:
        for nice in (0, 5, -21, "ten"):
            with self.subTest(nice=nice):
                self.forget()
                result = self.run_priority(github_runner_cluster_vm_priority_nice=nice)
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertEqual(failed_task(result.stdout), "Check the VM priority settings")
                self.assertIn("github_runner_cluster_vm_priority_nice", result.stdout)
                self.assertEqual(self.changes(), [])
                self.assertFalse(self.daemon.exists())

    def test_check_mode_installs_and_loads_nothing(self) -> None:
        result = self.run_priority("--check")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.changes(), [])
        self.assertFalse(self.daemon.exists())
        self.assertGreater(self.recap(result)["changed"], 0)


if __name__ == "__main__":
    unittest.main()
