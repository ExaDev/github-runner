"""Structural tests for the Tart runner role: its argument spec, its tasks' guards and its rendered templates."""

from __future__ import annotations

import json
import plistlib
import re
import unittest
from pathlib import Path

import jinja2
import yaml

ROOT = Path(__file__).resolve().parents[2]
ROLE = ROOT / "roles" / "github_runner_macos_tart_runner"
PREFIX = "github_runner_macos_tart_runner_"


def defaults() -> dict[str, object]:
    return yaml.safe_load((ROLE / "defaults" / "main.yml").read_text())


def enabled_tasks() -> list[dict[str, object]]:
    """The enabled block of main.yml followed by the tasks it includes for each supervisor."""
    tasks = yaml.safe_load((ROLE / "tasks" / "main.yml").read_text())
    enabled = next(task for task in tasks if task["name"] == "Configure the enabled Tart runner")["block"]
    return [*enabled, *flatten(included("instance_files.yml")), *flatten(included("instance_agent.yml"))]


def included(name: str) -> list[dict[str, object]]:
    return yaml.safe_load((ROLE / "tasks" / name).read_text())


def flatten(tasks: list[dict[str, object]]) -> list[dict[str, object]]:
    """Tasks with each block's tasks following the block."""
    return [inner for task in tasks for inner in (task, *flatten(task.get("block", [])))]


def render(template: str, variables: dict[str, object]) -> str:
    environment = jinja2.Environment(undefined=jinja2.StrictUndefined)
    environment.filters["to_nice_json"] = lambda value: json.dumps(value, indent=2)
    return environment.from_string((ROLE / "templates" / template).read_text()).render(**variables)


def resolved_defaults() -> dict[str, object]:
    """The defaults with every self-referencing value rendered, as Ansible would."""
    values = {**defaults(), "inventory_hostname": "example-host", "ansible_facts": {"user_dir": "/Users/example", "user_uid": 501}}
    environment = jinja2.Environment(undefined=jinja2.StrictUndefined)
    for _ in range(3):
        values = {k: environment.from_string(v).render(**values) if isinstance(v, str) and "{{" in v else v for k, v in values.items()}
    return values


class TartRunnerRoleTest(unittest.TestCase):
    def test_the_app_key_read_follows_the_ssh_forwarding_options(self) -> None:
        tasks = yaml.safe_load((ROLE / "tasks" / "main.yml").read_text())
        read = next(task for block in tasks if "block" in block for task in block["block"] if task["name"].startswith("Read the Tart runner App key"))
        self.assertIn(PREFIX + "op_ssh_host", read["ansible.builtin.command"]["argv"][0])
        self.assertIn("op-over-ssh.sh", read["ansible.builtin.command"]["argv"][0])
        self.assertIn(PREFIX + "op_ssh_account", read["environment"])

    def test_the_argument_spec_covers_exactly_the_defaults(self) -> None:
        spec = yaml.safe_load((ROLE / "meta" / "argument_specs.yml").read_text())["argument_specs"]["main"]["options"]
        self.assertEqual(set(spec), set(defaults()))
        self.assertTrue(spec[PREFIX + "private_key"]["no_log"])

    def test_the_role_is_disabled_by_default_and_every_variable_is_namespaced(self) -> None:
        self.assertIs(defaults()[PREFIX + "enabled"], False)
        self.assertTrue(all(name.startswith(PREFIX) for name in defaults()))

    def test_the_default_slot_count_is_within_the_macos_guest_limit(self) -> None:
        self.assertIn(defaults()[PREFIX + "slots"], (1, 2))

    def test_the_role_asserts_the_digest_pin_slot_limit_and_architecture_before_changing_the_host(self) -> None:
        tasks = yaml.safe_load((ROLE / "tasks" / "main.yml").read_text())
        enabled = next(task for task in tasks if task["name"] == "Configure the enabled Tart runner")["block"]
        names = [task["name"] for task in enabled]
        assertion = enabled[names.index("Require the Tart runner settings")]
        conditions = " ".join(assertion["ansible.builtin.assert"]["that"])
        for fragment in ("'arm64'", "slots | int <= 2", "@sha256:"):
            self.assertIn(fragment, conditions)
        self.assertLess(names.index("Require the Tart runner settings"), names.index("Install Tart"))
        self.assertLess(names.index("Require the Tart runner settings"), names.index("Create the supervisor's programs directory"))
        self.assertTrue(assertion["no_log"])

    def test_secret_bearing_tasks_do_not_log(self) -> None:
        secret = ("Read the Tart runner App key from 1Password", "Set the Tart runner App key", "Read the additional instances' App keys from 1Password", "Install the App key for the supervisor")
        found = {task["name"]: task for task in enabled_tasks() if task["name"] in secret}
        self.assertEqual(set(found), set(secret))
        for name, task in found.items():
            self.assertTrue(task["no_log"], name)

    def test_a_failed_tart_install_on_outdated_command_line_tools_is_repaired_and_retried(self) -> None:
        tasks = yaml.safe_load((ROLE / "tasks" / "main.yml").read_text())
        enabled = next(task for task in tasks if task["name"] == "Configure the enabled Tart runner")["block"]
        install = next(task for task in enabled if task["name"] == "Install Tart")
        self.assertEqual(install["block"][-1]["name"], "Install Tart through Homebrew")
        rescue = [task["name"] for task in install["rescue"]]
        self.assertEqual(rescue[0], "Require that Homebrew failed on outdated Command Line Tools")
        self.assertEqual(rescue[-2:], ["Install the Command Line Tools update", "Install Tart through Homebrew with the updated Command Line Tools"])
        self.assertIn("Command Line Tools are too outdated", install["rescue"][0]["ansible.builtin.assert"]["that"])

    def test_the_programs_and_their_parent_are_root_owned_and_traversable_by_the_connecting_user(self) -> None:
        tasks = yaml.safe_load((ROLE / "tasks" / "main.yml").read_text())
        enabled = next(task for task in tasks if task["name"] == "Configure the enabled Tart runner")["block"]
        names = [task["name"] for task in enabled]
        directories = enabled[names.index("Create the supervisor's programs directory")]
        self.assertEqual((directories["ansible.builtin.file"]["owner"], directories["ansible.builtin.file"]["mode"]), ("root", "0755"))
        self.assertTrue(any("dirname" in entry for entry in directories["loop"]))
        self.assertLess(names.index("Create the supervisor's programs directory"), names.index("Install the supervisor programs"))
        self.assertTrue(enabled[names.index("Install the supervisor programs")]["become"])

    def test_the_supervisor_runs_in_the_connecting_users_session_without_privilege(self) -> None:
        tasks = {task["name"]: task for task in [*enabled_tasks(), *included("stop_supervisors.yml")]}
        for name in ("Build the VM template from the pinned image", "Install the supervisor launch agent", "Install the App key for the supervisor", "Start the Tart runner supervisor", "Stop Tart runner supervisors with no job running"):
            self.assertNotIn("become", tasks[name], name)
            self.assertNotIn("become_user", tasks[name], name)
        self.assertIn("gui/", " ".join(tasks["Start the Tart runner supervisor"]["ansible.builtin.command"]["argv"]))

    def test_the_tap_is_trusted_only_where_homebrew_has_the_command(self) -> None:
        tasks = yaml.safe_load((ROLE / "tasks" / "main.yml").read_text())
        enabled = next(task for task in tasks if task["name"] == "Configure the enabled Tart runner")["block"]
        install = next(task for task in enabled if task["name"] == "Install Tart")
        names = [task["name"] for task in install["block"]]
        self.assertLess(names.index("List the Homebrew commands"), names.index("Trust the Homebrew repository that holds Tart"))
        self.assertLess(names.index("Trust the Homebrew repository that holds Tart"), names.index("Install Tart through Homebrew"))
        trust = install["block"][names.index("Trust the Homebrew repository that holds Tart")]
        self.assertIn("'trust' in", trust["when"])

    def test_the_homebrew_tap_is_added_before_tart_is_installed(self) -> None:
        tasks = yaml.safe_load((ROLE / "tasks" / "main.yml").read_text())
        enabled = next(task for task in tasks if task["name"] == "Configure the enabled Tart runner")["block"]
        install = next(task for task in enabled if task["name"] == "Install Tart")
        names = [task["name"] for task in install["block"]]
        self.assertEqual(names[0], "Tap the Homebrew repository that holds Tart")
        self.assertEqual(names[-1], "Install Tart through Homebrew")

    def test_the_template_build_is_polled_rather_than_held_on_one_connection(self) -> None:
        tasks = yaml.safe_load((ROLE / "tasks" / "main.yml").read_text())
        enabled = next(task for task in tasks if task["name"] == "Configure the enabled Tart runner")["block"]
        build = next(task for task in enabled if task["name"] == "Build the VM template from the pinned image")
        self.assertGreater(build["async"], 0)
        self.assertGreater(build["poll"], 0)

    def test_the_template_script_turns_services_off_through_launchctl_only(self) -> None:
        script = (ROLE / "files" / "prepare_base.sh").read_text()
        self.assertNotIn("systemsetup", script)
        for service in ("com.openssh.sshd", "com.apple.screensharing"):
            self.assertIn(service, script)
        self.assertIn("launchctl disable", script)
        self.assertIn("launchctl print-disabled", script)

    def test_the_template_script_removes_a_stale_prepare_vm_before_cloning(self) -> None:
        script = (ROLE / "files" / "prepare_base.sh").read_text()
        trap = script.index("trap cleanup EXIT")
        clone = script.index('clone "${BASE_IMAGE}"')
        self.assertIn("\ncleanup\n", script[trap:clone])

    def test_the_supervisor_start_is_retried_while_launchd_removes_the_old_agent(self) -> None:
        start = next(task for task in enabled_tasks() if task["name"] == "Start the Tart runner supervisor")
        self.assertGreater(start["retries"], 1)
        self.assertIn(".rc == 0", start["until"])

    def test_nothing_but_the_idle_stop_ever_boots_a_supervisor_out(self) -> None:
        for path in (ROLE / "tasks").glob("*.yml"):
            self.assertNotIn("bootout", "".join(line for line in path.read_text().splitlines() if "argv" in line), path.name)
        self.assertFalse((ROLE / "handlers").exists())

    def test_a_changed_template_input_deletes_the_template_before_it_is_built_again(self) -> None:
        tasks = yaml.safe_load((ROLE / "tasks" / "main.yml").read_text())
        enabled = next(task for task in tasks if task["name"] == "Configure the enabled Tart runner")["block"]
        names = [task["name"] for task in enabled]
        order = ["Check whether the template's inputs changed", "List the host's local Tart VMs", "Stop every supervisor before the template is built", "Record what the template is built from", "Delete a template built from other inputs", "Build the VM template from the pinned image"]
        self.assertEqual([names.index(name) for name in order], sorted(names.index(name) for name in order))
        record = enabled[names.index("Record what the template is built from")]
        for variable in ("base_image", "runner_version", "runner_sha256", "template_commands"):
            self.assertIn("github_runner_macos_tart_runner_" + variable, record["ansible.builtin.copy"]["content"])
        build = enabled[names.index("Build the VM template from the pinned image")]
        self.assertIn("template_inputs is changed", " ".join(build["when"]))
        check = enabled[names.index("Check whether the template's inputs changed")]
        self.assertTrue(check["check_mode"])
        self.assertEqual(check["ansible.builtin.copy"], record["ansible.builtin.copy"])
        self.assertIn("TEMPLATE_COMMANDS", build["environment"])

    def test_the_guest_path_reaches_the_supervisor_settings(self) -> None:
        template = (ROLE / "templates" / "supervisor.json.j2").read_text()
        self.assertIn("github_runner_macos_tart_runner_guest_path", template)

    def test_each_host_registers_runners_under_its_own_prefix(self) -> None:
        defaults = yaml.safe_load((ROLE / "defaults" / "main.yml").read_text())
        self.assertIn("inventory_hostname", defaults[PREFIX + "vm_prefix"])
        spec = yaml.safe_load((ROLE / "meta" / "argument_specs.yml").read_text())["argument_specs"]["main"]["options"]
        self.assertEqual(spec[PREFIX + "vm_prefix"]["default"], defaults[PREFIX + "vm_prefix"])

    def test_a_host_with_only_the_roles_own_supervisor_keeps_its_paths_label_and_prefix(self) -> None:
        variables = resolved_defaults()
        self.assertEqual(variables[PREFIX + "instances"], [])
        self.assertEqual(variables[PREFIX + "root"], "/Users/example/.exadev-tart-runner")
        self.assertEqual(variables[PREFIX + "tart_home"], "/Users/example/.exadev-tart-runner/tart")
        self.assertEqual(variables[PREFIX + "launchd_label"], "io.exadev.tart-runner")
        self.assertEqual(variables[PREFIX + "plist"], "/Users/example/Library/LaunchAgents/io.exadev.tart-runner.plist")
        self.assertEqual(variables[PREFIX + "vm_prefix"], "exadev-tart-example-host-")

    def test_the_launch_agent_runs_the_root_owned_supervisor_in_the_login_session(self) -> None:
        variables = resolved_defaults()
        plist = plistlib.loads(render("supervisor.plist.j2", variables).encode())
        libexec = variables[PREFIX + "libexec_dir"]
        self.assertEqual(plist["ProgramArguments"][:3], ["/usr/bin/env", "python3", f"{libexec}/supervisor.py"])
        self.assertNotIn("UserName", plist)
        self.assertEqual(plist["LimitLoadToSessionType"], "Aqua")
        self.assertEqual(plist["EnvironmentVariables"]["TART_HOME"], variables[PREFIX + "tart_home"])
        self.assertTrue(plist["KeepAlive"])
        self.assertEqual(plist["ExitTimeOut"], variables[PREFIX + "exit_timeout_seconds"])
        self.assertTrue(variables[PREFIX + "plist"].startswith("/Users/example/Library/LaunchAgents/"))

    def test_the_rendered_settings_load_into_the_supervisor(self) -> None:
        import sys

        sys.path.insert(0, str(ROLE / "files"))
        sys.path.insert(0, str(ROOT / "roles" / "github_runner_arc" / "files"))
        import supervisor

        variables = {**resolved_defaults(), PREFIX + "app_id": "1", PREFIX + "installation_id": "2", PREFIX + "organization": "acme", PREFIX + "repository": "widgets"}
        rendered = json.loads(render("supervisor.json.j2", variables))
        self.assertEqual(set(rendered), set(supervisor.Settings.__dataclass_fields__))
        self.assertEqual(rendered["base_image"], variables[PREFIX + "template_name"])
        self.assertNotIn("PRIVATE KEY", json.dumps(rendered))

    def test_the_prepare_script_refuses_an_image_that_is_not_pinned_by_digest(self) -> None:
        text = (ROLE / "files" / "prepare_base.sh").read_text()
        self.assertIn("@sha256:", text)
        self.assertIn("exit 1", text)


if __name__ == "__main__":
    unittest.main()
