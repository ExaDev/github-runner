"""The Tart runner's Linux guest: what it registers as, what its network refuses, and what the role installs for it."""

from __future__ import annotations

import dataclasses
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import jinja2
import jinja2.nativetypes
import yaml

ROOT = Path(__file__).resolve().parents[2]
ROLE = ROOT / "roles" / "github_runner_macos_tart_runner"
PREFIX = "github_runner_macos_tart_runner_"
sys.path.insert(0, str(ROLE / "files"))
sys.path.insert(0, str(ROOT / "roles" / "github_runner_arc" / "files"))

import supervisor  # noqa: E402

# Every range a guest could use to reach the host, its LAN, a VPN or another guest.
PRIVATE = ["10.0.0.0/8", "100.64.0.0/10", "127.0.0.0/8", "169.254.0.0/16", "172.16.0.0/12", "192.168.0.0/16"]


def resolve(**overrides: object) -> dict[str, object]:
    """The role's defaults, rendered as Ansible would render them."""
    values: dict[str, object] = {**yaml.safe_load((ROLE / "defaults" / "main.yml").read_text()), **overrides, "inventory_hostname": "example-host", "ansible_facts": {"user_dir": "/Users/example", "user_uid": 501}}
    environment = jinja2.nativetypes.NativeEnvironment(undefined=jinja2.StrictUndefined)
    for _ in range(3):
        values = {k: environment.from_string(v).render(**values) if isinstance(v, str) and "{{" in v else v for k, v in values.items()}
    return values


def settings(**overrides: object) -> supervisor.Settings:
    fields: dict[str, object] = {field.name: "" for field in dataclasses.fields(supervisor.Settings)}
    fields.update(slots=1, min_free_disk_gib=0, max_load_per_core=0, admission="load", extra_labels=[], softnet_block=[], guest_os="macos", vm_prefix="unit-", label="exadev-linux-vm", repository="widgets", organization="acme")
    fields.update(overrides)
    return supervisor.Settings(**fields)


def load(**overrides: object) -> supervisor.Settings:
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "settings.json"
        path.write_text(json.dumps(dataclasses.asdict(settings(**overrides))))
        return supervisor.load_settings(path)


class SupervisorTest(unittest.TestCase):
    def test_a_linux_guest_registers_as_linux(self) -> None:
        github = supervisor.GitHub(settings(guest_os="linux"), token_provider=lambda: "t")
        with mock.patch.object(github, "_request", return_value={"runner": {"id": 1}, "encoded_jit_config": "c"}) as request:
            github.generate_jit("unit-x")
        self.assertEqual(request.call_args.args[2]["labels"], ["self-hosted", "Linux", "ARM64", "exadev-linux-vm"])

    def test_the_blocked_ranges_are_enforced_by_tart_outside_the_guest(self) -> None:
        with mock.patch.object(supervisor.subprocess, "Popen") as popen:
            supervisor.Tart("tart", ["10.0.0.0/8", "192.168.0.0/16"]).start("vm")
        argv = popen.call_args.args[0]
        self.assertIn("--net-softnet", argv)
        self.assertIn("--net-softnet-block=10.0.0.0/8,192.168.0.0/16", argv)
        self.assertEqual(argv[-1], "vm")

    def test_only_macos_guests_are_held_to_two_slots(self) -> None:
        self.assertEqual(load(guest_os="linux", slots=3, softnet_block=PRIVATE).slots, 3)
        with self.assertRaises(ValueError):
            load(slots=3)

    def test_a_linux_guest_with_an_open_private_range_is_refused(self) -> None:
        with self.assertRaises(ValueError):
            load(guest_os="linux", softnet_block=PRIVATE[1:])


class RoleTest(unittest.TestCase):
    def test_a_linux_guest_blocks_every_private_range_by_default(self) -> None:
        self.assertEqual(sorted(resolve(**{PREFIX + "guest_os": "linux"})[PREFIX + "softnet_block"]), sorted(PRIVATE))
        self.assertEqual(resolve()[PREFIX + "softnet_block"], [])

    def test_a_linux_guest_shares_no_state_with_the_macos_one(self) -> None:
        macos, linux = resolve(), resolve(**{PREFIX + "guest_os": "linux"})
        for name in ("root", "tart_home", "launchd_label", "plist", "vm_prefix", "template_name", "libexec_dir", "label"):
            self.assertNotEqual(macos[PREFIX + name], linux[PREFIX + name], name)
        # The macOS invocation finds its instances' agents by this pattern, and must not take the Linux one for one of them.
        self.assertFalse(str(linux[PREFIX + "launchd_label"]).startswith(str(macos[PREFIX + "launchd_label"]) + "."))
        self.assertTrue(str(linux[PREFIX + "runner_dir"]).startswith("/home/"))

    def test_the_linux_template_has_the_job_tools_and_takes_no_resolver_from_the_host(self) -> None:
        script = (ROLE / "files" / "prepare_base.sh").read_text()
        for fragment in ("actions-runner-linux-arm64-", "docker.io", " gh ", " jq ", " curl ", "use-dns: false", "systemctl disable --now ssh", "AGENT_TOOLSDIRECTORY=/opt/hostedtoolcache", "build-essential", "libatomic1"):
            self.assertIn(fragment, script)


    def test_the_linux_image_takes_git_from_the_git_core_archive_before_installing_it(self) -> None:
        # Hosted runners ship current git, and jobs use subcommands the distribution's git lacks.
        script = (ROLE / "files" / "prepare_base.sh").read_text(encoding="utf-8")
        self.assertIn("ppa:git-core/ppa", script)
        self.assertLess(script.index("ppa:git-core/ppa"), script.index("apt-get install -y build-essential"))

class GitHubCliTest(unittest.TestCase):
    def test_the_linux_image_takes_gh_from_githubs_archive_before_installing_it(self) -> None:
        # The distribution's gh is too old for `gh attestation`, which jobs use to check an image's provenance.
        script = (ROLE / "files" / "prepare_base.sh").read_text(encoding="utf-8")
        self.assertIn("https://cli.github.com/packages stable main", script)
        self.assertLess(script.index("https://cli.github.com/packages stable main"), script.index("apt-get install -y build-essential"))


class MidJobRestartTest(unittest.TestCase):
    def test_the_linux_image_never_restarts_services_under_a_running_job(self) -> None:
        # An upgrade that restarts the guest agent kills the runner, which is its child.
        script = (ROLE / "files" / "prepare_base.sh").read_text(encoding="utf-8")
        for unit in ("apt-daily.timer", "apt-daily-upgrade.timer", "unattended-upgrades.service"):
            self.assertRegex(script, rf"systemctl mask .*{unit}")

    def test_the_script_the_guest_receives_runs_to_the_end(self) -> None:
        # The host shell expands the heredoc before the guest sees it, so the text in the file is not what runs.
        script = (ROLE / "files" / "prepare_base.sh").read_text(encoding="utf-8")
        body = script[script.index("/bin/bash -s <<REMOTE\n") :]
        body = body[: body.index("\nREMOTE\n") + len("\nREMOTE\n")].split("\n", 1)[1]
        with tempfile.TemporaryDirectory() as directory:
            written = Path(directory) / "written"
            values = f"package=p; RUNNER_DIR={directory}/runner; RUNNER_VERSION=1; RUNNER_SHA256=0"
            guest = subprocess.run(["bash", "-euc", f"{values}\ncat <<REMOTE\n{body}"], capture_output=True, text=True, check=True).stdout
            stubs = f'sudo() {{ if [[ $1 == tee ]]; then cat >> "{written}"; fi; }}; systemctl() {{ return 1; }}; curl() {{ :; }}; sha256sum() {{ cat >/dev/null; }}; tar() {{ :; }}; rm() {{ :; }}; sync() {{ :; }}\n'
            result = subprocess.run(["bash", "-c", stubs + guest], capture_output=True, text=True, stdin=subprocess.DEVNULL)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('$nrconf{restart} = "l";', written.read_text())

    def run_with(self, probes: list[int | BaseException]) -> tuple[bool, int]:
        """Run a runner whose exec never returns by itself, with the guest answering the given pgrep exit statuses; report whether it was killed and how many probes it took."""
        tart = supervisor.Tart("tart", [])
        process = mock.Mock(stdin=mock.Mock(), returncode=1)
        answers = iter(probes)
        process.wait.side_effect = lambda timeout=None: None if process.kill.called or timeout is None else (_ for _ in ()).throw(supervisor.subprocess.TimeoutExpired("tart", timeout))
        used: list[int] = []

        def probe(*args: str, check: bool = True, timeout: float | None = None) -> mock.Mock:
            used.append(next(answers))
            if isinstance(used[-1], BaseException):
                raise used[-1]
            return mock.Mock(returncode=used[-1])

        with mock.patch.object(supervisor.subprocess, "Popen", return_value=process), mock.patch.object(tart, "_run", side_effect=probe):
            try:
                tart.run_runner("vm", "/runner", "/bin", "jit", 3600, lambda _: supervisor.Retirement.KEPT)
            except StopIteration:
                pass
        return process.kill.called, len(used)

    def test_an_exec_that_outlives_its_runner_is_ended(self) -> None:
        self.assertEqual(self.run_with([0, 1, 1, 1]), (True, 4))

    def test_a_guest_probe_that_hangs_does_not_end_it(self) -> None:
        hung = supervisor.subprocess.TimeoutExpired("tart", 60)
        self.assertEqual(self.run_with([1, hung, 1, hung, 0]), (False, 5))

    def test_an_unreachable_guest_agent_or_a_live_runner_does_not_end_it(self) -> None:
        self.assertEqual(self.run_with([1, 1, 0, 1, 1, 14, 1, 1, 0]), (False, 9))


class TemplateInputsTest(unittest.TestCase):
    def test_a_change_to_the_build_script_asks_for_a_new_template(self) -> None:
        contents: list[str] = []

        def walk(tasks: list[dict]) -> None:
            for task in tasks:
                for key in ("block", "rescue", "always"):
                    walk(task.get(key, []))
                copy = task.get("ansible.builtin.copy")
                if isinstance(copy, dict) and str(copy.get("dest", "")).endswith("/template.inputs"):
                    contents.append(copy["content"])

        walk(yaml.safe_load((ROLE / "tasks" / "main.yml").read_text(encoding="utf-8")))
        self.assertEqual(len(contents), 2)
        self.assertEqual(contents[0], contents[1])
        self.assertIn("lookup('ansible.builtin.file', 'prepare_base.sh')", contents[0])


if __name__ == "__main__":
    unittest.main()
