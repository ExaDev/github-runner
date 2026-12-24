"""Tests for additional Tart runner instances: how the role resolves them, the files it writes for each, and the restart that waits for a runner to have no job.

The role's own task files are run by ansible-playbook on this machine, with `launchctl` and `tart` replaced by stand-ins and the supervisor by a process that has a `tart exec -i`-shaped child while its stand-in VM holds a runner.
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
ROLE = ROOT / "roles" / "github_runner_macos_tart_runner"
PREFIX = "github_runner_macos_tart_runner_"
ANSIBLE_PLAYBOOK = os.environ.get("ANSIBLE_PLAYBOOK", "ansible-playbook")
LABEL = "io.example.tart"
VM = "unit-0123456789abcdef0123456789abcdef"

# `launchctl`: a label is loaded while its pid file exists; bootout ends that process; bootstrap is only recorded.
FAKE_LAUNCHCTL = """#!{python}
import os, signal, sys
base = os.environ["FAKE_DIR"]
command = sys.argv[1]
with open(os.path.join(base, "launchctl.log"), "a") as log:
    log.write(" ".join(sys.argv[1:]) + "\\n")
if command in ("print", "bootout"):
    path = os.path.join(base, "pid-" + sys.argv[2].rsplit("/", 1)[1])
    if not os.path.exists(path):
        sys.exit(113)
    pid = int(open(path).read())
    if command == "print":
        print("\\tpid = %d" % pid)
    else:
        os.kill(pid, signal.SIGTERM)
        os.unlink(path)
"""

# `tart exec <vm> /bin/sh -c <script> sh <args>`: runs the role's own script here, with the guest's processes and log described by the VM's state file; no state means the guest cannot be reached.
FAKE_TART = """#!{python}
import os, subprocess, sys, time
base = os.environ["FAKE_DIR"]
name, script = sys.argv[2], sys.argv[5]
with open(os.path.join(base, "guest.log"), "a") as log:
    log.write(name + " " + ("freeze" if "-STOP" in script else "thaw") + "\\n")
state_path = os.path.join(base, "guest-" + name)
if not os.path.exists(state_path):
    sys.exit(1)
state = open(state_path).read()
if state == "hang" and "-STOP" in script:
    time.sleep(120)
env = {**os.environ, "GUEST_STATE": state}
sys.exit(subprocess.run(["/bin/sh", *sys.argv[4:]], env=env).returncode)
"""

FAKE_PGREP = """#!/bin/sh
case "$2" in
  *Listener*) [ "$GUEST_STATE" != starting ] ;;
  *Worker*) [ "$GUEST_STATE" = working ] ;;
esac
"""

# A supervisor with a runner started in each VM named on its command line.
FAKE_SUPERVISOR = """import subprocess, sys, time
children = [subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)", "exec", "-i", name, "/bin/bash"]) for name in sys.argv[1:]]
import signal
def end(*_):
    for child in children:
        child.kill()
        child.wait()
    sys.exit(0)
signal.signal(signal.SIGTERM, end)
print("ready", flush=True)
time.sleep(120)
"""


class Host(unittest.TestCase):
    """A temporary home with the stand-ins first on PATH."""

    def setUp(self) -> None:
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)
        for name, body in (("launchctl", FAKE_LAUNCHCTL), ("tart", FAKE_TART), ("pgrep", FAKE_PGREP), ("pkill", "#!/bin/sh\nexit 0\n"), ("plutil", "#!/bin/sh\nexit 0\n")):
            path = self.dir / name
            path.write_text(body.replace("{python}", sys.executable))
            path.chmod(0o755)
        self.env = {**os.environ, "PATH": f"{self.dir}{os.pathsep}{os.environ['PATH']}", "FAKE_DIR": str(self.dir), "ANSIBLE_LOCALHOST_WARNING": "False"}

    def supervisor(self, label: str, *vms: str) -> subprocess.Popen[str]:
        process = subprocess.Popen([sys.executable, "-c", FAKE_SUPERVISOR, *vms], stdout=subprocess.PIPE, text=True)
        assert process.stdout is not None
        process.stdout.readline()
        (self.dir / f"pid-{label}").write_text(str(process.pid))

        def end() -> None:
            if process.poll() is None:
                process.send_signal(signal.SIGCONT)
                process.send_signal(signal.SIGTERM)
                process.wait(timeout=30)
            process.stdout.close()

        self.addCleanup(end)
        return process

    def guest_is(self, vm: str, state: str) -> None:
        """Put vm's guest in state: idle, starting, working, taken (a job logged with no worker yet) or hang."""
        (self.dir / f"guest-{vm}").write_text(state)
        log = self.dir / "runner" / "_diag" / "Runner_1.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text("Listening for Jobs\n" + ("Job request 7 for plan p job j received.\n" if state == "taken" else ""))

    def log(self, name: str) -> str:
        path = self.dir / name
        return path.read_text() if path.exists() else ""


class StopSupervisorsTest(Host):
    def command(self, *labels: str) -> list[str]:
        return [sys.executable, str(ROLE / "files" / "stop_supervisors.py"), "--uid", "501", "--tart-bin", str(self.dir / "tart"), "--tart-home", str(self.dir), "--runner-dir", str(self.dir / "runner"), "--timeout", "10", *labels]

    def stop(self, *labels: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(self.command(*labels), env=self.env, capture_output=True, text=True, timeout=120)

    def test_a_vm_with_a_job_is_never_stopped(self) -> None:
        # A worker running, a job taken whose worker has not started, and a runner not yet listening, which could take one.
        process = self.supervisor(LABEL, VM)
        for state in ("working", "taken", "starting"):
            with self.subTest(state=state):
                (self.dir / "guest.log").unlink(missing_ok=True)
                self.guest_is(VM, state)
                result = self.stop(LABEL)
                self.assertEqual(result.returncode, 75, result.stdout + result.stderr)
                self.assertNotIn("bootout", self.log("launchctl.log"))
                self.assertIsNone(process.poll())
                self.assertEqual(self.log("guest.log"), f"{VM} freeze\n{VM} thaw\n")

    def test_an_interrupted_stop_thaws_what_it_froze(self) -> None:
        process = self.supervisor(LABEL, VM)
        self.guest_is(VM, "hang")
        stopping = subprocess.Popen(self.command(LABEL), env=self.env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(stopping.kill)
        deadline = time.monotonic() + 60
        while "freeze" not in self.log("guest.log") and time.monotonic() < deadline:
            time.sleep(0.1)
        stopping.send_signal(signal.SIGHUP)
        stopping.wait(timeout=60)
        self.assertIn(f"{VM} thaw", self.log("guest.log"))
        state = subprocess.run(["ps", "-o", "state=", "-p", str(process.pid)], capture_output=True, text=True).stdout.strip()
        self.assertFalse(state.startswith("T"), state)

    def test_a_guest_that_cannot_answer_counts_as_a_job(self) -> None:
        self.supervisor(LABEL, VM)
        self.assertEqual(self.stop(LABEL).returncode, 75)
        self.assertNotIn("bootout", self.log("launchctl.log"))

    def test_an_idle_supervisor_is_stopped(self) -> None:
        process = self.supervisor(LABEL, VM)
        self.guest_is(VM, "idle")
        result = self.stop(LABEL)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn(f"stopped {LABEL}", result.stdout)
        self.assertEqual(process.wait(timeout=30), 0)

    def test_one_busy_supervisor_leaves_every_supervisor_running(self) -> None:
        idle = self.supervisor(LABEL, VM)
        busy = self.supervisor(LABEL + ".two", VM[::-1])
        self.guest_is(VM, "idle")
        self.guest_is(VM[::-1], "working")
        self.assertEqual(self.stop(LABEL, LABEL + ".two").returncode, 75)
        self.assertNotIn("bootout", self.log("launchctl.log"))
        self.assertIsNone(idle.poll())
        self.assertIsNone(busy.poll())

    def test_a_supervisor_that_is_not_loaded_needs_no_stopping(self) -> None:
        self.assertEqual(self.stop(LABEL).returncode, 0)


def instance(**overrides: object) -> dict[str, object]:
    return {"name": "second", "organization": "other", "app_id": "3", "installation_id": "4", "private_key": "made-up-second-key", "label": "second-label", **overrides}


@unittest.skipIf(shutil.which(ANSIBLE_PLAYBOOK) is None, "ansible-playbook is not installed")
class InstancesTest(Host):
    def play(self, tasks: list[dict[str, object]], check: bool = False, **variables: object) -> subprocess.CompletedProcess[str]:
        defaults = yaml.safe_load((ROLE / "defaults" / "main.yml").read_text())
        values = {
            **defaults,
            PREFIX + "organization": "acme",
            PREFIX + "repository": "widgets",
            PREFIX + "app_id": "1",
            PREFIX + "installation_id": "2",
            PREFIX + "private_key": "made-up-first-key",
            PREFIX + "root": str(self.dir / "root"),
            PREFIX + "plist": str(self.dir / "agents" / f"{LABEL}.plist"),
            PREFIX + "launchd_label": LABEL,
            PREFIX + "vm_prefix": "unit-",
            PREFIX + "tart_bin": str(self.dir / "tart"),
            PREFIX + "runner_dir": str(self.dir / "runner"),
            PREFIX + "drain_timeout_seconds": 1,
            PREFIX + "drain_interval_seconds": 1,
            PREFIX + "exit_timeout_seconds": 1,
            **variables,
        }
        play = self.dir / "play.yml"
        play.write_text(yaml.safe_dump([{"hosts": "localhost", "connection": "local", "gather_facts": True, "vars": {"ansible_python_interpreter": sys.executable}, "tasks": tasks}]))
        # The role's defaults rank below the inventory, so they are given as variables of the inventory's rank.
        inventory = self.dir / "inventory.yml"
        inventory.write_text(yaml.safe_dump({"all": {"hosts": {"localhost": values}}}))
        # The role's templates and files are found from the playbook's directory.
        for name in ("templates", "files"):
            if not (self.dir / name).exists():
                (self.dir / name).symlink_to(ROLE / name)
        return subprocess.run([ANSIBLE_PLAYBOOK, "-i", str(inventory), str(play), "-e", f"role_path={ROLE}", *(["--check"] if check else [])], env=self.env, capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=300)

    def resolve(self, *instances: dict[str, object], **variables: object) -> subprocess.CompletedProcess[str]:
        dump = {"name": "Dump", "ansible.builtin.copy": {"content": "{{ " + PREFIX + "resolved | to_json }}", "dest": str(self.dir / "resolved.json")}}
        return self.play([{"name": "Resolve", "ansible.builtin.include_tasks": str(ROLE / "tasks" / "resolve_instances.yml")}, dump], **{PREFIX + "instances": list(instances)}, **variables)

    def resolved(self) -> list[dict[str, object]]:
        return json.loads((self.dir / "resolved.json").read_text())

    def test_an_instance_has_its_own_registration_state_label_and_prefix(self) -> None:
        result = self.resolve(instance(cpu=2))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        first, second = self.resolved()
        self.assertEqual((first["root"], first["launchd_label"], first["vm_prefix"]), (str(self.dir / "root"), LABEL, "unit-"))
        self.assertEqual((second["root"], second["launchd_label"], second["vm_prefix"]), (str(self.dir / "root") + "-second", LABEL + ".second", "unit_second-"))
        self.assertEqual(second["plist"], str(self.dir / "agents" / f"{LABEL}.second.plist"))
        self.assertEqual((str(second["organization"]), second["repository"], str(second["installation_id"])), ("other", "", "4"))
        self.assertEqual((first["private_key"], second["private_key"]), ("made-up-first-key", "made-up-second-key"))
        self.assertEqual((int(first["cpu"]), int(second["cpu"])), (4, 2))

    def test_an_instance_inherits_the_admission_limits_it_does_not_set(self) -> None:
        limits = (PREFIX + "min_free_disk_gib", PREFIX + "max_load_per_core")
        result = self.resolve(instance(), instance(name="gone", state="absent", min_free_disk_gib=0, max_load_per_core=0), **dict(zip(limits, (50, 2.5))))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        resolved = [(int(entry["min_free_disk_gib"]), float(entry["max_load_per_core"])) for entry in self.resolved()]
        self.assertEqual(resolved, [(50, 2.5), (50, 2.5), (0, 0.0)])

    def test_three_guests_on_one_host_are_refused(self) -> None:
        for slots, instances in ((2, [instance()]), (1, [instance(slots=2)]), (1, [instance(), instance(name="third")])):
            with self.subTest(slots=slots, instances=len(instances)):
                self.assertNotEqual(self.resolve(*instances, **{PREFIX + "slots": slots}).returncode, 0)

    def test_an_absent_instance_holds_no_slot(self) -> None:
        result = self.resolve({"name": "gone", "state": "absent"}, instance())
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_an_instance_without_its_own_key_or_name_is_refused_without_printing_a_key(self) -> None:
        for bad in (instance(private_key=""), instance(name="Has Space"), instance(label=""), instance(extra_labels=["has space"])):
            with self.subTest(bad=bad["name"]):
                result = self.resolve(bad)
                self.assertNotEqual(result.returncode, 0)
                self.assertNotIn("made-up", result.stdout + result.stderr)
        self.assertNotEqual(self.resolve(instance(), instance(), **{PREFIX + "slots": 0}).returncode, 0)

    def install_files(self, *instances: dict[str, object], **variables: object) -> subprocess.CompletedProcess[str]:
        """Resolve, then run main.yml's own include of each instance's key and settings."""
        for directory in ("root", "root-second"):
            (self.dir / directory).mkdir(exist_ok=True)
        tasks = yaml.safe_load((ROLE / "tasks" / "main.yml").read_text())
        enabled = next(task for task in tasks if task["name"] == "Configure the enabled Tart runner")["block"]
        include = next(task for task in enabled if task["name"] == "Install each supervisor's key and settings")
        include["ansible.builtin.include_tasks"] = str(ROLE / "tasks" / include["ansible.builtin.include_tasks"])
        resolve = {"name": "Resolve", "ansible.builtin.include_tasks": str(ROLE / "tasks" / "resolve_instances.yml")}
        return self.play([resolve, include], **{PREFIX + "instances": list(instances)}, **variables)

    def test_a_host_without_instances_gets_the_files_it_already_has(self) -> None:
        # A key that ends in a newline and identifiers that look like numbers are the values a detour through facts could change.
        key = "made-up-first-key\n"
        (self.dir / "root").mkdir()
        before = [
            {"name": "Key", "ansible.builtin.copy": {"content": "{{ " + PREFIX + "private_key }}", "dest": "{{ " + PREFIX + "root }}/app-key.pem", "mode": "0400"}},
            {"name": "Settings", "ansible.builtin.template": {"src": "supervisor.json.j2", "dest": "{{ " + PREFIX + "root }}/supervisor.json", "mode": "0400"}},
        ]
        result = self.play(before, **{PREFIX + "private_key": key})
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        result = self.install_files(**{PREFIX + "private_key": key})
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual((self.dir / "root" / "app-key.pem").read_text(), key)
        self.assertFalse((self.dir / "root" / "restart.pending").exists(), result.stdout)

    def test_a_check_run_stops_nothing_and_does_not_fail(self) -> None:
        process = self.supervisor(LABEL, VM)
        facts = {"name": "Facts", "ansible.builtin.set_fact": {"ansible_facts": {"user_uid": 501}}}
        stop = {"name": "Stop", "ansible.builtin.include_tasks": str(ROLE / "tasks" / "stop_supervisors.yml")}
        result = self.play([facts, stop], check=True, **{PREFIX + "stop_labels": [LABEL]})
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.log("launchctl.log"), "")
        self.assertIsNone(process.poll())

    def test_a_host_without_instances_keeps_the_launch_agent_it_has(self) -> None:
        (self.dir / "root").mkdir()
        (self.dir / "agents").mkdir()
        facts = {"name": "Facts", "ansible.builtin.set_fact": {"ansible_facts": {"user_uid": 501, "user_dir": str(self.dir)}}}
        before = {"name": "Agent as it was", "ansible.builtin.template": {"src": "supervisor.plist.j2", "dest": "{{ " + PREFIX + "plist }}", "mode": "0644"}}
        result = self.play([facts, before])
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        tasks = yaml.safe_load((ROLE / "tasks" / "main.yml").read_text())
        enabled = next(task for task in tasks if task["name"] == "Configure the enabled Tart runner")["block"]
        include = next(task for task in enabled if task["name"] == "Install each launch agent and restart its supervisor when it must")
        include["ansible.builtin.include_tasks"] = str(ROLE / "tasks" / include["ansible.builtin.include_tasks"])
        resolve = {"name": "Resolve", "ansible.builtin.include_tasks": str(ROLE / "tasks" / "resolve_instances.yml")}
        result = self.play([facts, resolve, include])
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertFalse((self.dir / "root" / "restart.pending").exists(), result.stdout)
        self.assertEqual(self.log("launchctl.log"), "")

    def test_each_instance_is_written_its_own_key_and_settings(self) -> None:
        result = self.install_files(instance(cpu=2))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        first, second = (self.dir / "root", self.dir / "root-second")
        self.assertEqual((first / "app-key.pem").read_text(), "made-up-first-key")
        self.assertEqual((second / "app-key.pem").read_text(), "made-up-second-key")
        written = json.loads((second / "supervisor.json").read_text())
        self.assertEqual((written["organization"], written["repository"], written["label"], written["vm_prefix"], written["cpu"]), ("other", "", "second-label", "unit_second-", 2))
        self.assertEqual(written["key_path"], f"{second}/app-key.pem")
        self.assertEqual(written["extra_labels"], [])
        self.assertEqual(written["base_image"], json.loads((first / "supervisor.json").read_text())["base_image"])

    def test_extra_labels_belong_to_the_supervisor_they_are_set_on(self) -> None:
        result = self.install_files(instance(extra_labels=["second-extra"]), **{PREFIX + "extra_labels": ["first-extra", "first-other"]})
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        labels = [json.loads((self.dir / directory / "supervisor.json").read_text())["extra_labels"] for directory in ("root", "root-second")]
        self.assertEqual(labels, [["first-extra", "first-other"], ["second-extra"]])

    def test_each_instance_is_written_its_own_admission_limits(self) -> None:
        result = self.install_files(instance(min_free_disk_gib=0, max_load_per_core=1.5))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        written = [json.loads((self.dir / root / "supervisor.json").read_text()) for root in ("root", "root-second")]
        self.assertEqual([(entry["min_free_disk_gib"], entry["max_load_per_core"]) for entry in written], [(40, 3.0), (0, 1.5)])

    def test_the_argument_spec_admits_every_setting_an_instance_has(self) -> None:
        # Role argument validation refuses a key in an instance entry that the spec does not declare.
        tasks = yaml.safe_load((ROLE / "tasks" / "resolve_instances.yml").read_text())
        add = next(task for task in tasks if task["name"] == "Add each additional instance to the list")
        spec = yaml.safe_load((ROLE / "meta" / "argument_specs.yml").read_text())
        options = spec["argument_specs"]["main"]["options"][PREFIX + "instances"]["options"]
        self.assertEqual(set(add["vars"][PREFIX + "instance_defaults"]) - set(options), set())
        self.assertLessEqual({"min_free_disk_gib", "max_load_per_core"}, set(options))

    def agent(self, **variables: object) -> subprocess.CompletedProcess[str]:
        root = self.dir / "root"
        root.mkdir(exist_ok=True)
        (self.dir / "agents").mkdir(exist_ok=True)
        include = {"name": "Agent", "ansible.builtin.include_tasks": str(ROLE / "tasks" / "instance_agent.yml")}
        facts = {"name": "Facts", "ansible.builtin.set_fact": {"ansible_facts": {"user_uid": 501, "user_dir": str(self.dir)}}}
        return self.play([facts, include], **variables)

    def test_a_restart_waits_out_a_job_and_a_later_run_makes_it(self) -> None:
        process = self.supervisor(LABEL, VM)
        self.guest_is(VM, "working")
        pending = self.dir / "root" / "restart.pending"
        result = self.agent()
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertTrue(pending.exists())
        self.assertIsNone(process.poll())
        self.assertNotIn("bootstrap", self.log("launchctl.log"))

        # Nothing has changed since, yet the restart is still owed.
        self.guest_is(VM, "idle")
        result = self.agent()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertFalse(pending.exists())
        self.assertEqual(process.wait(timeout=30), 0)
        self.assertIn("bootstrap", self.log("launchctl.log"))

        # A run with nothing to change restarts nothing.
        before = self.log("launchctl.log")
        self.assertEqual(self.agent().returncode, 0)
        self.assertEqual(self.log("launchctl.log"), before)


if __name__ == "__main__":
    unittest.main()
