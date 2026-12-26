"""Structural tests for the Linux VM runner role: its argument spec, and that what it renders is what the supervisor and the guest accept."""

from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import ModuleType

import jinja2
import yaml

ROOT = Path(__file__).resolve().parents[2]
ROLE = ROOT / "roles" / "github_runner_linux_vm_runner"
PREFIX = "github_runner_linux_vm_runner_"


def defaults() -> dict[str, object]:
    values: dict[str, object] = yaml.safe_load((ROLE / "defaults" / "main.yml").read_text())
    return values


def render(file_name: str, **overrides: object) -> str:
    """Render the role template file_name with its defaults, an inventory host and overrides (named without the role's prefix)."""
    environment = jinja2.Environment(undefined=jinja2.StrictUndefined, keep_trailing_newline=True)
    environment.filters["to_json"] = json.dumps
    environment.filters["to_nice_json"] = lambda value: json.dumps(value, indent=4)
    values = {**defaults(), "inventory_hostname": "host", **{PREFIX + key: value for key, value in overrides.items()}}
    settled = {key: environment.from_string(value).render(values) if isinstance(value, str) else value for key, value in values.items()}
    return environment.from_string((ROLE / "templates" / file_name).read_text()).render(settled)


def supervisor() -> ModuleType:
    """The supervisor program, loaded beside the shared modules the role installs with it."""
    for directory in ("github_runner_macos_tart_runner", "github_runner_arc"):
        sys.path.insert(0, str(ROOT / "roles" / directory / "files"))
    spec = importlib.util.spec_from_file_location("linux_vm_supervisor_for_role", ROLE / "files" / "linux_vm_supervisor.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


class LinuxVmRunnerRoleTest(unittest.TestCase):
    def test_argument_spec_covers_exactly_the_defaults(self) -> None:
        spec = yaml.safe_load((ROLE / "meta" / "argument_specs.yml").read_text())
        options = spec["argument_specs"]["main"]["options"]
        self.assertEqual(set(options), set(defaults()))
        self.assertTrue(options[PREFIX + "private_key"]["no_log"])

    def test_the_supervisor_accepts_the_rendered_settings(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            (Path(directory) / "app-key.pem").write_text("key")
            path = Path(directory) / "supervisor.json"
            path.write_text(render("supervisor.json.j2", organization="org", repository="repo", app_id="1", installation_id="2", config_dir=directory, template="/state/template.qcow2"))
            settings = supervisor().load_settings(path)
        self.assertEqual(settings.base_image, "/state/template.qcow2")
        self.assertEqual(list(settings.denied_networks), defaults()[PREFIX + "denied_networks"])
        self.assertEqual(settings.vm_prefix, "exadev-vm-host-")

    def test_the_template_guest_has_the_program_the_supervisor_calls(self) -> None:
        guest = yaml.safe_load(render("template-user-data.j2"))
        job = yaml.safe_load(supervisor().SEED.format(jit="config"))
        program, jit_file = job["runcmd"][0]
        self.assertIn(program, [file["path"] for file in guest["write_files"]])
        self.assertIn(jit_file, [file["path"] for file in job["write_files"]])

    def test_the_guest_resolves_names_outside_the_denied_networks(self) -> None:
        network = yaml.safe_load(render("network-config.j2"))
        interface = network["ethernets"]["any"]
        self.assertFalse(interface["dhcp4-overrides"]["use-dns"])
        self.assertEqual(interface["nameservers"]["addresses"], defaults()[PREFIX + "nameservers"])

    def test_the_build_script_looks_for_the_line_the_guest_prints(self) -> None:
        marker = "TEMPLATE-PREPARED"
        self.assertIn(f"echo {marker}", render("template-user-data.j2"))
        self.assertIn(marker, (ROLE / "files" / "build_template.sh").read_text())


if __name__ == "__main__":
    unittest.main()
