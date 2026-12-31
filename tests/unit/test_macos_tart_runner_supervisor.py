"""Behavioural tests for the Tart runner supervisor against a fake `tart` command and a stub GitHub API."""

from __future__ import annotations

import dataclasses
import fcntl
import http.server
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
FILES = ROOT / "roles" / "github_runner_macos_tart_runner" / "files"
# The role copies generate_app_jwt.py from the ARC role beside the supervisor on the host; in the repository it is imported from where it lives.
sys.path.insert(0, str(FILES))
sys.path.insert(0, str(ROOT / "roles" / "github_runner_arc" / "files"))

import supervisor  # noqa: E402

PREFIX = "unit-tart-"
JIT_CONFIG = "made-up-jit-configuration"
OWNED = PREFIX + "0123456789abcdef0123456789abcdef"

# A stand-in for `tart`: it keeps the VM list in a file, appends every call to a log, blocks `run` until `stop` marks the VM, and records the standard input of `exec -i`.
FAKE_TART = """#!{python}
import json, os, sys, time
base = os.environ["FAKE_TART_DIR"]
args = sys.argv[1:]
# The guest agent answers only once `run` has started the VM, and a readiness poll that fails is not logged, so the log order does not depend on how fast the polls race the VM's start.
if args[0] == "exec" and args[1] != "-i" and (os.environ.get("FAKE_TART_NOT_READY") or not os.path.exists(os.path.join(base, "running-" + args[1]))):
    sys.exit(1)
with open(os.path.join(base, "calls.jsonl"), "a") as log:
    log.write(json.dumps(args) + "\\n")
vms_path = os.path.join(base, "vms.json")
vms = json.load(open(vms_path)) if os.path.exists(vms_path) else []
command = args[0]
if command == "list":
    print(json.dumps([{{"Name": name, "Source": "local"}} for name in vms]))
elif command == "clone":
    vms.append(args[2]); json.dump(vms, open(vms_path, "w"))
elif command == "delete":
    if not os.environ.get("FAKE_TART_KEEP_VMS"):
        json.dump([n for n in vms if n != args[1]], open(vms_path, "w"))
elif command == "stop":
    open(os.path.join(base, "stopped-" + args[1]), "w").close()
elif command == "run":
    open(os.path.join(base, "running-" + args[-1]), "w").close()
    marker = os.path.join(base, "stopped-" + args[-1])
    deadline = time.time() + 20
    while time.time() < deadline and not os.path.exists(marker):
        time.sleep(0.02)
elif command == "exec":
    if args[1] == "-i":
        open(os.path.join(base, "stdin.txt"), "w").write(sys.stdin.readline())
        import select
        if select.select([sys.stdin], [], [], 0.3)[0]:
            open(os.path.join(base, "stdin-closed.txt"), "w").close()
        if os.environ.get("FAKE_TART_JOB_SECONDS"):
            time.sleep(float(os.environ["FAKE_TART_JOB_SECONDS"]))
            with open(os.path.join(base, "calls.jsonl"), "a") as log:
                log.write(json.dumps(["job-over"]) + "\\n")
"""


class StubGitHub(http.server.ThreadingHTTPServer):
    """Records every request and answers the four endpoints the supervisor calls."""

    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), StubHandler)
        self.requests: list[tuple[str, str, dict[str, object] | None, str]] = []
        self.runners: list[dict[str, object]] = []
        self.delete_status = 204


class StubHandler(http.server.BaseHTTPRequestHandler):
    server: StubGitHub

    def _answer(self, status: int, body: object | None = None) -> None:
        payload = json.dumps(body).encode() if body is not None else b""
        self.send_response(status)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def _handle(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(length)) if length else None
        self.server.requests.append((self.command, self.path, body, self.headers.get("Authorization", "")))
        if self.command == "POST" and self.path.endswith("/generate-jitconfig"):
            self._answer(201, {"runner": {"id": 7, "name": body["name"]}, "encoded_jit_config": JIT_CONFIG})
        elif self.command == "DELETE":
            self._answer(self.server.delete_status)
        elif self.command == "GET":
            self._answer(200, {"runners": self.server.runners})
        else:
            self._answer(404)

    do_GET = do_POST = do_DELETE = _handle

    def log_message(self, *_: object) -> None:
        pass


class SupervisorTest(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)
        tart = self.dir / "tart"
        tart.write_text(FAKE_TART.format(python=sys.executable))
        tart.chmod(0o755)
        patcher = mock.patch.dict(os.environ, {"FAKE_TART_DIR": str(self.dir)})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.api = StubGitHub()
        threading.Thread(target=self.api.serve_forever, daemon=True).start()
        self.addCleanup(self.api.server_close)
        self.addCleanup(self.api.shutdown)
        self.settings = supervisor.Settings(
            tart_bin=str(tart),
            base_image="template",
            vm_prefix=PREFIX,
            slots=1,
            cpu=2,
            memory_mb=4096,
            disk_gb=50,
            organization="acme",
            repository="widgets",
            label="vm-label",
            extra_labels=["vm-extra-label"],
            runner_group_id=1,
            runner_dir="/runner",
            guest_path="/guest/bin:/other/bin",
            app_id="1",
            installation_id="2",
            key_path="/unused",
            api_url=f"http://127.0.0.1:{self.api.server_address[1]}",
            job_timeout_seconds=30,
            ready_attempts=500,
            ready_interval_seconds=0,
            retry_seconds=0,
            reap_interval_seconds=60,
        )
        self.supervisor = supervisor.Supervisor(
            self.settings,
            supervisor.Tart(self.settings.tart_bin),
            supervisor.GitHub(self.settings, token_provider=lambda: "stub-token"),
            sleep=lambda _: time.sleep(0.01),
        )

    def calls(self) -> list[list[str]]:
        path = self.dir / "calls.jsonl"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def vms(self) -> list[str]:
        path = self.dir / "vms.json"
        return json.loads(path.read_text()) if path.exists() else []

    def seed_vms(self, names: list[str]) -> None:
        (self.dir / "vms.json").write_text(json.dumps(names))

    def test_a_job_runs_in_a_fresh_vm_that_is_deleted_afterwards(self) -> None:
        self.assertTrue(self.supervisor.cycle())
        commands = [call[0] for call in self.calls() if call[0] != "list"]
        self.assertEqual(commands, ["clone", "set", "run", "exec", "exec", "stop", "delete"])
        clone = next(call for call in self.calls() if call[0] == "clone")
        self.assertEqual(clone[1], "template")
        self.assertRegex(clone[2], re.escape(PREFIX) + "[0-9a-f]{32}$")
        run = next(call for call in self.calls() if call[0] == "run")
        self.assertEqual(run[1:-1], ["--no-graphics", "--no-clipboard", "--no-audio", "--net-softnet"])
        self.assertEqual(self.vms(), [])

    def test_an_empty_repository_registers_lists_and_removes_at_the_organisation(self) -> None:
        settings = dataclasses.replace(self.settings, repository="")
        github = supervisor.GitHub(settings, token_provider=lambda: "made-up-token")
        self.api.runners = [{"id": 9, "name": OWNED, "status": "offline"}]
        github.generate_jit(OWNED)
        self.assertEqual(github.offline_runners(settings.owned_name), [(9, OWNED)])
        github.remove_runner(9)
        self.assertEqual(
            [(method, path) for method, path, _, _ in self.api.requests],
            [
                ("POST", "/orgs/acme/actions/runners/generate-jitconfig"),
                ("GET", "/orgs/acme/actions/runners?per_page=100"),
                ("DELETE", "/orgs/acme/actions/runners/9"),
            ],
        )

    def test_the_token_asks_only_for_the_permission_its_scope_needs(self) -> None:
        expected: dict[str, dict[str, str]] = {
            "widgets": {"administration": "write", "metadata": "read"},
            "": {"organization_self_hosted_runners": "write", "metadata": "read"},
        }
        for repository, permissions in expected.items():
            github = supervisor.GitHub(dataclasses.replace(self.settings, repository=repository))
            with (
                self.subTest(repository=repository),
                mock.patch.object(supervisor, "build_jwt", return_value="made-up-jwt"),
                mock.patch.object(github, "_request", return_value={"token": "made-up-token"}) as request,
            ):
                self.assertEqual(github._mint_installation_token(), "made-up-token")
                self.assertEqual(request.call_args.args[2], {"permissions": permissions})

    def test_pressure_defers_registration_and_clone_until_headroom_recovers(self) -> None:
        self.supervisor.settings = dataclasses.replace(self.settings, min_free_disk_gib=40, max_load_per_core=3.0)
        free_space = [mock.Mock(free=gib * 2**30) for gib in (39, 40, 40)]
        with (
            mock.patch.dict(os.environ, {"TART_HOME": str(self.dir)}),
            mock.patch.object(shutil, "disk_usage", side_effect=free_space) as usage,
            mock.patch.object(os, "cpu_count", return_value=12),
            mock.patch.object(os, "getloadavg", side_effect=[(37, 0, 0), (36, 0, 0), (36, 0, 0)]),
        ):
            self.assertFalse(self.supervisor.cycle())
            self.assertFalse(self.supervisor.cycle())
            self.assertEqual(self.api.requests, [])
            self.assertEqual(self.calls(), [])
            self.assertTrue(self.supervisor.cycle())
            usage.assert_called_with(self.dir)

    def test_declared_disk_is_summed_across_supervisors_sharing_a_tart_home(self) -> None:
        settings = dataclasses.replace(self.settings, min_free_disk_gib=10)
        first, second = (supervisor.Supervisor(settings, self.supervisor.tart, self.supervisor.github) for _ in range(2))
        with mock.patch.dict(os.environ, {"TART_HOME": str(self.dir)}), mock.patch.object(shutil, "disk_usage", return_value=mock.Mock(free=15 * 2**30)):
            self.assertTrue(first._claim("a"))
            self.assertFalse(second._claim("b"))
            first._release("a")
            self.assertTrue(second._claim("b"))

    def test_a_claim_whose_supervisor_has_gone_is_not_counted(self) -> None:
        self.supervisor.settings = dataclasses.replace(self.settings, min_free_disk_gib=10)
        (self.dir / "disk-claims").mkdir()
        (self.dir / "disk-claims" / "dead").write_text("10")
        with mock.patch.dict(os.environ, {"TART_HOME": str(self.dir)}), mock.patch.object(shutil, "disk_usage", return_value=mock.Mock(free=15 * 2**30)):
            self.assertTrue(self.supervisor._claim("a"))
        self.assertFalse((self.dir / "disk-claims" / "dead").exists())

    def run_idle_runner(self, free_gib: list[int], guest_os: str = "macos", need: int = 10) -> bool:
        """Cycle a runner that waits a second for a job, with the host's free space reading each of free_gib in turn and then the last for ever."""
        self.supervisor.settings = dataclasses.replace(self.settings, min_free_disk_gib=need, guest_os=guest_os)
        readings = list(free_gib)

        def usage(_: object) -> mock.Mock:
            return mock.Mock(free=(readings.pop(0) if len(readings) > 1 else readings[0]) * 2**30)

        with (
            mock.patch.dict(os.environ, {"TART_HOME": str(self.dir), "FAKE_TART_JOB_SECONDS": "1"}),
            mock.patch.object(supervisor, "RUNNER_PROBE_SECONDS", 0.1),
            mock.patch.object(shutil, "disk_usage", side_effect=usage),
        ):
            return self.supervisor.cycle()

    def commands(self) -> list[str]:
        return [call[0] for call in self.calls()]

    def deletions(self) -> int:
        return [method for method, *_ in self.api.requests].count("DELETE")

    def test_an_idle_runner_is_withdrawn_once_the_disk_no_longer_has_room(self) -> None:
        for guest_os in ("macos", "linux"):
            with self.subTest(guest_os=guest_os):
                self.api.requests.clear()
                (self.dir / "calls.jsonl").unlink(missing_ok=True)
                self.assertFalse(self.run_idle_runner([15, 15, 9], guest_os))
                self.assertNotIn("job-over", self.commands())
                self.assertEqual(self.deletions(), 1)
                self.assertEqual(self.vms(), [])
                self.assertEqual([path.name for path in (self.dir / "disk-claims").iterdir()], [".lock"])

    def test_a_disk_that_filled_during_boot_withdraws_before_the_runner_starts(self) -> None:
        self.assertFalse(self.run_idle_runner([15, 9]))
        self.assertNotIn(["exec", "-i"], [call[:2] for call in self.calls()])
        self.assertEqual((self.deletions(), self.vms()), (1, []))

    def test_a_runner_github_will_not_remove_is_left_to_finish(self) -> None:
        for status in (422, 404, 500):
            with self.subTest(status=status):
                (self.dir / "calls.jsonl").unlink(missing_ok=True)
                self.api.delete_status = status
                try:
                    self.run_idle_runner([15, 15, 9])
                except urllib.error.HTTPError:
                    self.fail("a refused removal ended the cycle")
                commands = self.commands()
                self.assertLess(commands.index("job-over"), commands.index("stop"))

    def test_a_failure_while_rechecking_the_disk_never_reaches_the_job(self) -> None:
        request = self.supervisor.github._request

        def unreachable(method: str, path: str, *args: object) -> dict[str, object]:
            if method == "DELETE":
                raise urllib.error.URLError("unreachable")
            return request(method, path, *args)  # type: ignore[arg-type]

        with mock.patch.object(self.supervisor.github, "_request", side_effect=unreachable):
            self.assertTrue(self.run_idle_runner([15, 15, 9]))
        commands = self.commands()
        self.assertLess(commands.index("job-over"), commands.index("stop"))

    def test_a_token_that_cannot_be_minted_at_the_recheck_never_reaches_the_job(self) -> None:
        tokens = iter(["stub-token"])

        def mint() -> str:
            for token in tokens:
                return token
            raise subprocess.CalledProcessError(1, "openssl")

        self.supervisor.github = supervisor.GitHub(self.settings, token_provider=mint)
        # Every request mints afresh, as one does once a long wait has outlived the cached token.
        with mock.patch.object(supervisor, "TOKEN_REUSE_SECONDS", 0):
            self.assertTrue(self.run_idle_runner([15, 15, 9]))
        commands = self.commands()
        self.assertIn("job-over", commands)
        self.assertLess(commands.index("job-over"), commands.index("stop"))

    def test_the_recheck_counts_its_own_claim_only_once(self) -> None:
        self.assertTrue(self.run_idle_runner([10]))
        self.assertIn("job-over", self.commands())

    def test_the_recheck_counts_other_supervisors_claims(self) -> None:
        (self.dir / "disk-claims").mkdir()
        with (self.dir / "disk-claims" / "other").open("w") as other:
            fcntl.flock(other, fcntl.LOCK_EX)
            other.write("10")
            other.flush()
            self.assertFalse(self.run_idle_runner([20, 20, 19]))
        self.assertNotIn("job-over", self.commands())

    def test_no_declared_need_asks_nothing_of_github_while_the_runner_waits(self) -> None:
        self.assertTrue(self.run_idle_runner([0], need=0))
        self.assertEqual(self.deletions(), 1)
        self.assertIn("job-over", self.commands())

    def run_past_the_timeout(self, job_seconds: float) -> bool:
        """Cycle a runner whose exec lasts job_seconds against a job timeout of three seconds, long enough that a loaded machine's process start-up does not decide the outcome."""
        self.supervisor.settings = dataclasses.replace(self.settings, job_timeout_seconds=3)
        with mock.patch.dict(os.environ, {"FAKE_TART_JOB_SECONDS": str(job_seconds)}), mock.patch.object(supervisor, "RUNNER_PROBE_SECONDS", 0.1):
            return self.supervisor.cycle()

    def test_a_runner_still_idle_at_the_timeout_is_replaced_without_an_error(self) -> None:
        self.assertTrue(self.run_past_the_timeout(8))
        self.assertNotIn("job-over", self.commands())
        self.assertEqual((self.deletions(), self.vms()), (1, []))

    def test_a_job_taken_late_in_the_idle_wait_gets_its_own_full_timeout(self) -> None:
        self.api.delete_status = 422
        self.assertTrue(self.run_past_the_timeout(4))
        commands = self.commands()
        self.assertLess(commands.index("job-over"), commands.index("stop"))
        # Once at the timeout, once in the cleanup.
        self.assertEqual(self.deletions(), 2)

    def test_a_job_that_outlives_its_own_timeout_is_still_ended(self) -> None:
        self.api.delete_status = 422
        with self.assertRaises(subprocess.TimeoutExpired):
            self.run_past_the_timeout(15)
        self.assertNotIn("job-over", self.commands())
        self.assertEqual(self.vms(), [])

    def test_a_runner_that_cannot_be_asked_about_at_the_timeout_is_left(self) -> None:
        self.api.delete_status = 500
        self.assertTrue(self.run_past_the_timeout(4))
        commands = self.commands()
        self.assertLess(commands.index("job-over"), commands.index("stop"))

    def test_idle_cpu_admission_replaces_the_load_limit(self) -> None:
        self.supervisor.settings = dataclasses.replace(self.settings, admission="idle_cpu", cpu=4, memory_mb=8192, max_load_per_core=3.0)
        roomy = supervisor.HostSample(min_idle_percent=50, available_bytes=8 * 2**30, pressure_level=1, swapouts=0)
        refused = [dataclasses.replace(roomy, min_idle_percent=25), dataclasses.replace(roomy, available_bytes=2**30), dataclasses.replace(roomy, pressure_level=2), dataclasses.replace(roomy, swapouts=1)]
        with (
            mock.patch.object(os, "cpu_count", return_value=12),
            mock.patch.object(os, "getloadavg", return_value=(900, 0, 0)),
            mock.patch.object(supervisor, "sample_host", side_effect=[*refused, roomy]),
        ):
            for _ in refused:
                self.assertFalse(self.supervisor.cycle())
            self.assertEqual(self.calls(), [])
            self.assertTrue(self.supervisor.cycle())

    def test_host_sample_parsers_read_macos_output(self) -> None:
        top = "CPU usage: 9.0% user, 1.0% sys, 90.0% idle\nProcesses: 1\nCPU usage: 60.0% user, 11.5% sys, 28.5% idle\n"
        self.assertEqual(supervisor.parse_idle_percents(top), [28.5])
        stats = "Mach Virtual Memory Statistics: (page size of 16384 bytes)\nPages free: 3.\nPages active: 9.\nPages inactive: 2.\nPages speculative: 1.\n\"Translation faults\": 7.\nSwapouts: 5.\n"
        self.assertEqual(supervisor.parse_vm_stat(stats), (6 * 16384, 5))

    def test_the_runner_configuration_reaches_the_guest_only_through_standard_input(self) -> None:
        self.supervisor.cycle()
        self.assertEqual((self.dir / "stdin.txt").read_text(), JIT_CONFIG + "\n")
        for call in self.calls():
            self.assertNotIn(JIT_CONFIG, " ".join(call))
        runner_call = next(call for call in self.calls() if call[:2] == ["exec", "-i"])
        self.assertEqual(runner_call[-3:], ["runner", "/runner", "/guest/bin:/other/bin"])
        self.assertIn('export PATH="$2:$PATH"', runner_call[-4])

    def test_standard_input_stays_open_while_the_runner_runs(self) -> None:
        # tart exec -i spins on read() once its standard input reaches end-of-file, so the supervisor must not close it early.
        self.supervisor.cycle()
        self.assertFalse((self.dir / "stdin-closed.txt").exists())

    def test_the_registration_is_a_labelled_single_use_runner_removed_afterwards(self) -> None:
        self.supervisor.cycle()
        method, path, body, authorization = self.api.requests[0]
        self.assertEqual((method, path), ("POST", "/repos/acme/widgets/actions/runners/generate-jitconfig"))
        self.assertEqual(authorization, "Bearer stub-token")
        assert body is not None
        self.assertEqual((body["labels"], body["runner_group_id"]), (["self-hosted", "macOS", "ARM64", "vm-label", "vm-extra-label"], 1))
        self.assertRegex(str(body["name"]), re.escape(PREFIX) + "[0-9a-f]{32}$")
        self.assertIn(("DELETE", "/repos/acme/widgets/actions/runners/7"), [(r[0], r[1]) for r in self.api.requests])

    def test_a_vm_that_never_answers_is_still_deleted_and_deregistered(self) -> None:
        os.environ["FAKE_TART_NOT_READY"] = "1"
        self.addCleanup(os.environ.pop, "FAKE_TART_NOT_READY", None)
        self.supervisor.settings = dataclasses.replace(self.settings, ready_attempts=3)
        with self.assertRaises(TimeoutError):
            self.supervisor.cycle()
        self.assertEqual(self.vms(), [])
        self.assertIn("DELETE", [r[0] for r in self.api.requests])

    def test_recovery_after_a_prefix_change_deletes_the_vm_left_under_the_earlier_prefix(self) -> None:
        record = self.dir / "vm-prefixes.json"
        left, other = "earlier-" + "a" * 32, "someone-else-" + "b" * 32
        record.write_text(json.dumps(["earlier-"]))
        self.seed_vms([left, other])
        self.supervisor.prefix_record = record
        self.supervisor.recover()
        self.assertEqual(self.vms(), [other])
        self.assertEqual(json.loads(record.read_text()), [PREFIX])

    def test_recovery_records_the_prefix_so_a_later_change_still_knows_it(self) -> None:
        self.supervisor.prefix_record = self.dir / "vm-prefixes.json"
        self.supervisor.recover()
        self.assertEqual(json.loads((self.dir / "vm-prefixes.json").read_text()), [PREFIX])

    def test_recovery_deletes_only_vms_this_supervisor_owns(self) -> None:
        foreign = ["hand-made", PREFIX + "not-hexadecimal", "other-tart-0123456789abcdef0123456789abcdef"]
        self.seed_vms([OWNED, *foreign])
        self.api.runners = [
            {"id": 11, "name": OWNED, "status": "offline"},
            {"id": 12, "name": PREFIX + "ffffffffffffffffffffffffffffffff", "status": "online"},
            {"id": 13, "name": "someone-else", "status": "offline"},
        ]
        self.supervisor.recover()
        self.assertEqual(self.vms(), foreign)
        deleted = [r[1] for r in self.api.requests if r[0] == "DELETE"]
        self.assertEqual(deleted, ["/repos/acme/widgets/actions/runners/11"])

    def test_the_reaper_deregisters_offline_owned_runners_no_cycle_accounts_for(self) -> None:
        busy = PREFIX + "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
        self.api.runners = [
            {"id": 21, "name": OWNED, "status": "offline"},
            {"id": 22, "name": busy, "status": "offline"},
            {"id": 23, "name": PREFIX + "ffffffffffffffffffffffffffffffff", "status": "online"},
            {"id": 24, "name": "someone-else", "status": "offline"},
        ]
        self.supervisor._active.add(busy)
        self.supervisor.reap()
        deleted = [r[1] for r in self.api.requests if r[0] == "DELETE"]
        self.assertEqual(deleted, ["/repos/acme/widgets/actions/runners/21"])

    def test_a_vm_that_cannot_be_deleted_keeps_its_slot(self) -> None:
        os.environ["FAKE_TART_KEEP_VMS"] = "1"
        self.addCleanup(os.environ.pop, "FAKE_TART_KEEP_VMS", None)
        self.assertTrue(self.supervisor.cycle())
        self.assertEqual(len(self.vms()), 1)
        self.assertFalse(self.supervisor.cycle())
        self.assertEqual([call[0] for call in self.calls()].count("clone"), 1)

    def test_a_deleted_vm_frees_its_slot_again(self) -> None:
        self.assertTrue(self.supervisor.cycle())
        self.assertTrue(self.supervisor.cycle())
        self.assertEqual([call[0] for call in self.calls()].count("clone"), 2)

    def test_more_slots_than_the_macos_guest_limit_are_refused(self) -> None:
        for slots, accepted in ((0, False), (1, True), (supervisor.MAX_MACOS_VMS, True), (supervisor.MAX_MACOS_VMS + 1, False)):
            path = self.dir / "settings.json"
            path.write_text(json.dumps({**self.settings.__dict__, "slots": slots}))
            if accepted:
                self.assertEqual(supervisor.load_settings(path).slots, slots)
            else:
                with self.assertRaises(ValueError):
                    supervisor.load_settings(path)

    def test_a_registration_already_gone_is_not_an_error_but_other_failures_are(self) -> None:
        github = supervisor.GitHub(self.settings, token_provider=lambda: "stub-token")
        with mock.patch.object(github, "_request", side_effect=urllib.error.HTTPError("u", 404, "gone", {}, None)):  # type: ignore[arg-type]
            github.remove_runner(1)
        with mock.patch.object(github, "_request", side_effect=urllib.error.HTTPError("u", 500, "boom", {}, None)):  # type: ignore[arg-type]
            with self.assertRaises(urllib.error.HTTPError):
                github.remove_runner(1)


if __name__ == "__main__":
    unittest.main()
