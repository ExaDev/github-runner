"""Behavioural tests for the Linux VM runner supervisor against fake host commands and a stub GitHub API."""

from __future__ import annotations

import http.server
import json
import os
import re
import shutil
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
# The role installs the Tart supervisor and generate_app_jwt.py beside this one on the host; in the repository each is imported from where it lives.
for directory in ("github_runner_linux_vm_runner", "github_runner_macos_tart_runner", "github_runner_arc"):
    sys.path.insert(0, str(ROOT / "roles" / directory / "files"))

import linux_vm_supervisor as vm  # noqa: E402

PREFIX = "unit-vm-"
JIT = "made-up-jit-configuration"
LEFTOVER = PREFIX + "0123456789abcdef0123456789abcdef"
DENIED = ["10.0.0.0/8", "127.0.0.0/8", "169.254.0.0/16", "::/0"]

# Stands in for every host command: records the call, and for cloud-localds what the seed disk was built from.
FAKE = """#!{python}
import json, os, sys
base = os.environ["FAKE_DIR"]
name = os.path.basename(sys.argv[0])
entry = {{"command": name, "args": sys.argv[1:]}}
if name == "cloud-localds":
    entry["user_data"] = open(sys.argv[4]).read()
    entry["mode"] = oct(os.stat(sys.argv[4]).st_mode & 0o777)
with open(os.path.join(base, "calls.jsonl"), "a") as log:
    log.write(json.dumps(entry) + "\\n")
sys.exit(int(os.environ.get("FAKE_FAIL_" + name.replace("-", "_"), "0")))
"""


class Stub(http.server.ThreadingHTTPServer):
    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), Handler)
        self.requests: list[tuple[str, str, object]] = []
        self.labels: list[str] = ["dependabot"]
        self.job_status = "queued"
        self.runners: list[dict[str, object]] = []


class Handler(http.server.BaseHTTPRequestHandler):
    server: Stub

    def _handle(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(length)) if length else None
        self.server.requests.append((self.command, self.path, body))
        answer: object = {}
        if self.path.endswith("/access_tokens"):
            answer = {"token": "made-up-token"}
        elif self.path.endswith("/generate-jitconfig"):
            answer = {"runner": {"id": 7}, "encoded_jit_config": JIT}
        elif "/actions/runs?" in self.path:
            answer = {"workflow_runs": [{"id": 11}]}
        elif "/actions/runs/11/jobs" in self.path:
            answer = {"jobs": [{"status": self.server.job_status, "labels": self.server.labels}]}
        elif self.command == "GET":
            answer = {"runners": self.server.runners}
        payload = json.dumps(answer).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    do_GET = do_POST = do_DELETE = _handle

    def log_message(self, *_: object) -> None:
        pass


class LinuxVmSupervisorTest(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)
        for command in ("qemu-img", "cloud-localds", "chown", "systemd-run", "systemctl"):
            (self.dir / command).write_text(FAKE.format(python=sys.executable))
            (self.dir / command).chmod(0o755)
        patcher = mock.patch.dict(os.environ, {"FAKE_DIR": str(self.dir), "PATH": f"{self.dir}:{os.environ['PATH']}"})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.key = self.dir / "app-key.pem"
        self.key.touch()
        self.api = Stub()
        threading.Thread(target=self.api.serve_forever, daemon=True).start()
        self.addCleanup(self.api.server_close)
        self.addCleanup(self.api.shutdown)

    def settings(self, **changes: object) -> vm.Settings:
        values: dict[str, object] = {
            "tart_bin": "", "base_image": "/state/template.qcow2", "vm_prefix": PREFIX, "slots": 1, "cpu": 2, "memory_mb": 4096, "disk_gb": 24,
            "organization": "org", "repository": "repo", "label": "dependabot", "extra_labels": [], "runner_group_id": 1, "runner_dir": "", "guest_path": "",
            "app_id": "1", "installation_id": "2", "key_path": str(self.key), "api_url": f"http://127.0.0.1:{self.api.server_port}", "job_timeout_seconds": 5400,
            "ready_attempts": 1, "ready_interval_seconds": 1, "retry_seconds": 1, "reap_interval_seconds": 1, "qemu_bin": "/usr/bin/qemu-system-x86_64",
            "machine_args": ["-enable-kvm", "-cpu", "host"], "state_dir": str(self.dir / "state"), "vm_user": "vm-runner", "denied_networks": DENIED,
            "platform_labels": ["self-hosted", "Linux", "X64"], **changes,
        }
        path = self.dir / "settings.json"
        path.write_text(json.dumps(values))
        return vm.load_settings(path)

    def supervisor(self, **changes: object) -> vm.Supervisor:
        settings = self.settings(**changes)
        with mock.patch.object(vm.base, "build_jwt", return_value="made-up-jwt"):
            github = vm.GitHub(settings)
            github._installation_token()
        return vm.Supervisor(settings, vm.Qemu(settings), github)

    def calls(self, command: str) -> list[dict[str, object]]:
        path = self.dir / "calls.jsonl"
        return [entry for line in (path.read_text().splitlines() if path.exists() else []) if (entry := json.loads(line))["command"] == command]

    def sent(self, method: str, suffix: str) -> list[object]:
        return [body for verb, path, body in self.api.requests if verb == method and path.endswith(suffix)]

    def test_a_queued_job_runs_in_one_guest_that_leaves_nothing_behind(self) -> None:
        supervisor = self.supervisor()
        self.assertTrue(supervisor.cycle())
        self.assertEqual(len(self.calls("systemd-run")), 1)
        self.assertEqual(supervisor.qemu.local_names(), [])
        self.assertEqual(len(self.sent("DELETE", "/actions/runners/7")), 1)

    def test_no_guest_starts_without_a_queued_job_for_the_label(self) -> None:
        for change in ({"labels": ["ubuntu-latest"]}, {"job_status": "in_progress"}):
            with self.subTest(change), mock.patch.multiple(self.api, **change):
                self.assertFalse(self.supervisor().cycle())
        self.assertEqual(self.calls("systemd-run"), [])
        self.assertEqual(self.sent("POST", "/generate-jitconfig"), [])

    def test_the_unit_carries_the_network_filter_and_an_unprivileged_user(self) -> None:
        self.supervisor().cycle()
        arguments = self.calls("systemd-run")[0]["args"]
        assert isinstance(arguments, list)
        self.assertIn("IPAddressDeny=" + " ".join(DENIED), arguments)
        self.assertIn("--uid=vm-runner", arguments)
        self.assertIn("NoNewPrivileges=yes", arguments)
        self.assertIn("RuntimeMaxSec=5400", arguments)

    def test_the_runner_configuration_is_only_on_the_seed_disk(self) -> None:
        self.supervisor().cycle()
        seed = self.calls("cloud-localds")[0]
        self.assertIn(JIT, str(seed["user_data"]))
        self.assertEqual(seed["mode"], "0o600")
        for command in ("systemd-run", "qemu-img", "cloud-localds", "chown", "systemctl"):
            for call in self.calls(command):
                self.assertNotIn(JIT, json.dumps(call["args"]))

    def test_a_guest_that_cannot_be_built_is_cleaned_up(self) -> None:
        with mock.patch.dict(os.environ, {"FAKE_FAIL_qemu_img": "1"}):
            supervisor = self.supervisor()
            with self.assertRaises(vm.subprocess.CalledProcessError):
                supervisor.cycle()
        self.assertEqual(supervisor.qemu.local_names(), [])
        self.assertEqual(len(self.sent("DELETE", "/actions/runners/7")), 1)
        self.assertTrue(supervisor._claim("next"))

    def test_recovery_removes_only_guests_and_registrations_it_made(self) -> None:
        supervisor = self.supervisor()
        for name in (LEFTOVER, "someone-elses"):
            (supervisor.qemu.vms / name).mkdir(parents=True)
        self.api.runners = [{"id": 5, "name": LEFTOVER, "status": "offline"}, {"id": 6, "name": "someone-elses", "status": "offline"}]
        supervisor.recover()
        self.assertEqual(supervisor.qemu.local_names(), ["someone-elses"])
        self.assertEqual([path for verb, path, _ in self.api.requests if verb == "DELETE"], ["/repos/org/repo/actions/runners/5"])

    def test_the_runner_registers_with_the_hosts_labels_and_reads_the_queue(self) -> None:
        self.supervisor().cycle()
        registration = self.sent("POST", "/generate-jitconfig")[0]
        assert isinstance(registration, dict)
        self.assertEqual(registration["labels"], ["self-hosted", "Linux", "X64", "dependabot"])
        self.assertRegex(registration["name"], re.escape(PREFIX) + "[0-9a-f]{32}")
        self.assertEqual(self.sent("POST", "/access_tokens"), [{"permissions": {"administration": "write", "metadata": "read", "actions": "read"}}])

    def test_unusable_settings_are_refused_in_one_line_that_names_the_setting(self) -> None:
        script = [sys.executable, "-c", "import linux_vm_supervisor as s; s.main()", "--config", str(self.dir / "settings.json")]
        environment = {**os.environ, "PYTHONPATH": os.pathsep.join(sys.path[:3]), "PYTHONDONTWRITEBYTECODE": "1"}
        for change in ({"denied_networks": []}, {"slots": 0}, {"key_path": "/none.pem"}, {"typo": 1}):
            with self.subTest(change):
                with self.assertRaises(ValueError):
                    self.settings(**change)
                result = vm.subprocess.run(script, env=environment, capture_output=True, text=True, timeout=30)
                self.assertEqual(result.returncode, 2)
                self.assertIn(next(iter(change)), result.stderr)
                self.assertNotIn("Traceback", result.stderr)


if __name__ == "__main__":
    unittest.main()
