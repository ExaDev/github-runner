"""Tests the cluster role's link from the connecting user's default kubeconfig to the cluster's (tasks/kube_config.yml): its defaults, declaration, documentation and wiring, and its runs (tests/kube_config/run.yml) against a stand-in home, so that a plain kubectl on a Compose server reaches the cluster and a kubeconfig of the user's own is never replaced."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[2]
ROLE = ROOT / "roles" / "github_runner_cluster"
RUN = ROOT / "tests" / "kube_config" / "run.yml"
ANSIBLE_PLAYBOOK = os.environ.get("ANSIBLE_PLAYBOOK", "ansible-playbook")
DEFAULTS: dict[str, Any] = yaml.safe_load((ROLE / "defaults" / "main.yml").read_text())
SPECS: dict[str, Any] = yaml.safe_load((ROLE / "meta" / "argument_specs.yml").read_text())["argument_specs"]["main"]["options"]
README = (ROLE / "README.md").read_text()
SWITCH = "github_runner_cluster_kube_config_link"
PATH_VARIABLE = "github_runner_cluster_kube_config_path"


class SettingsTest(unittest.TestCase):
    def test_the_link_is_on_by_default_and_declared_with_the_same_default(self) -> None:
        self.assertIs(DEFAULTS[SWITCH], True)
        self.assertEqual(SPECS[SWITCH]["type"], "bool")
        self.assertIs(SPECS[SWITCH]["default"], True)

    def test_no_declared_option_defaults_to_a_value_read_from_facts(self) -> None:
        # The role validates its declared options against meta/argument_specs.yml before any facts are gathered, and the validation templates each value, so a declared option whose default reads ansible_facts fails every run of the role.
        for name in SPECS:
            with self.subTest(name=name):
                self.assertNotIn("ansible_facts", str(DEFAULTS.get(name, "")))

    def test_the_default_path_is_kubectl_s_own_in_the_target_s_home(self) -> None:
        self.assertEqual(DEFAULTS[PATH_VARIABLE], "{{ ansible_facts['env']['HOME'] }}/.kube/config")

    def test_both_variables_are_described_in_the_readme(self) -> None:
        for name in (SWITCH, PATH_VARIABLE):
            with self.subTest(name=name):
                self.assertIn(f"`{name}`", README)


class WiringTest(unittest.TestCase):
    """A Compose node includes the link once for its role, after its node is started; a native node ends the role before either."""

    def block(self, role: str) -> list[dict[str, Any]]:
        tasks: list[dict[str, Any]] = yaml.safe_load((ROLE / "tasks" / "main.yml").read_text())
        return next(task["block"] for task in tasks if task.get("when") == f'github_runner_cluster_docker_role == "{role}"')

    def includes(self, tasks: list[dict[str, Any]]) -> list[str | None]:
        return [task.get("ansible.builtin.include_tasks") for task in tasks]

    def test_a_server_links_after_its_servers_start_and_an_agent_after_it_starts(self) -> None:
        for role, start in (("server", "start_servers.yml"), ("agent", "start_agent.yml")):
            with self.subTest(role=role):
                includes = self.includes(self.block(role))
                self.assertEqual(includes.count("kube_config.yml"), 1)
                self.assertLess(includes.index(start), includes.index("kube_config.yml"))

    def test_nothing_else_includes_it(self) -> None:
        tasks: list[dict[str, Any]] = yaml.safe_load((ROLE / "tasks" / "main.yml").read_text())
        self.assertNotIn("kube_config.yml", self.includes(tasks))
        for path in (ROLE / "tasks").rglob("*.yml"):
            if path.name not in ("main.yml", "kube_config.yml") or path.parent != ROLE / "tasks":
                with self.subTest(path=str(path.relative_to(ROLE))):
                    self.assertNotIn("kube_config.yml", path.read_text())


class LinkTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="kube-config-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.kubeconfig = self.home / ".github-runner" / "kubeconfig" / "kubeconfig.yaml"
        self.link = self.home / ".kube" / "config"

    def run_role(self, role: str = "server", check: bool = False, caller_gathers_facts: bool = False, **variables: Any) -> subprocess.CompletedProcess[str]:
        inventory = self.tmp / "inventory.yml"
        host = {"ansible_connection": "local", "ansible_become": False, "ansible_python_interpreter": "auto_silent", "github_runner_cluster_kubeconfig_path": str(self.kubeconfig), **variables}
        inventory.write_text(yaml.safe_dump({"all": {"hosts": {"host": host}}}))
        env = {
            **os.environ,
            "ANSIBLE_COLLECTIONS_PATH": str(ROOT / "playbooks" / "collections"),
            "ANSIBLE_NOCOLOR": "1",
            "ANSIBLE_LOCALHOST_WARNING": "false",
            "ANSIBLE_INVENTORY_UNPARSED_WARNING": "false",
            "ANSIBLE_RETRY_FILES_ENABLED": "false",
        }
        extra = {"host_home": str(self.home), "github_runner_cluster_docker_role": role, "caller_gathers_facts": caller_gathers_facts}
        command = [ANSIBLE_PLAYBOOK, "-i", str(inventory), str(RUN), "-e", json.dumps(extra)]
        if check:
            command.append("--check")
        result = subprocess.run(command, env=env, capture_output=True, text=True, timeout=300, check=False, cwd=ROOT / "ansible")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result

    def changed(self, result: subprocess.CompletedProcess[str]) -> int:
        match = re.search(r"changed=(\d+)", result.stdout)
        assert match is not None, result.stdout
        return int(match.group(1))

    def assert_no_warning(self, result: subprocess.CompletedProcess[str]) -> None:
        self.assertNotIn("Warning: ", result.stdout)

    def test_a_server_without_a_kubeconfig_of_the_user_s_own_gets_the_link_in_a_directory_only_it_can_enter(self) -> None:
        result = self.run_role()
        self.assertTrue(self.link.is_symlink())
        self.assertEqual(os.readlink(self.link), str(self.kubeconfig))
        self.assertEqual(self.link.parent.stat().st_mode & 0o777, 0o700)
        self.assert_no_warning(result)

    def test_the_link_is_made_whether_or_not_the_caller_gathered_facts(self) -> None:
        for gathers in (False, True):
            with self.subTest(caller_gathers_facts=gathers):
                self.link.unlink(missing_ok=True)
                self.run_role(caller_gathers_facts=gathers)
                self.assertEqual(os.readlink(self.link), str(self.kubeconfig))

    def test_a_second_run_changes_nothing(self) -> None:
        self.run_role()
        result = self.run_role()
        self.assertEqual(self.changed(result), 0, result.stdout)
        self.assertEqual(os.readlink(self.link), str(self.kubeconfig))
        self.assert_no_warning(result)

    def test_an_existing_directory_keeps_its_mode(self) -> None:
        self.link.parent.mkdir(mode=0o755)
        self.link.parent.chmod(0o755)
        self.run_role()
        self.assertEqual(os.readlink(self.link), str(self.kubeconfig))
        self.assertEqual(self.link.parent.stat().st_mode & 0o777, 0o755)

    def test_a_kubeconfig_of_the_user_s_own_is_left_as_it_is_with_a_warning_naming_it(self) -> None:
        self.link.parent.mkdir()
        self.link.write_text("apiVersion: v1\n# the user's own\n")
        result = self.run_role()
        self.assertFalse(self.link.is_symlink())
        self.assertEqual(self.link.read_text(), "apiVersion: v1\n# the user's own\n")
        self.assertIn(f"Warning: {self.link} on host is not a symlink", result.stdout)

    def test_a_symlink_of_the_user_s_own_is_left_as_it_is_with_a_warning_naming_both(self) -> None:
        self.link.parent.mkdir()
        other = self.home / "other.yaml"
        self.link.symlink_to(other)
        result = self.run_role()
        self.assertEqual(os.readlink(self.link), str(other))
        self.assertIn(f"Warning: {self.link} on host is a symlink to {other}", result.stdout)

    def test_check_mode_writes_nothing(self) -> None:
        self.run_role(check=True)
        self.assertFalse(self.link.parent.exists())

    def test_switched_off_the_path_is_left_alone_on_either_role(self) -> None:
        for role in ("server", "agent"):
            with self.subTest(role=role):
                result = self.run_role(role, **{SWITCH: False})
                self.assertFalse(self.link.parent.exists())
                self.assertEqual(self.changed(result), 0, result.stdout)
        self.run_role()
        result = self.run_role("agent", **{SWITCH: False})
        self.assertTrue(self.link.is_symlink(), "a switched-off agent removed the link")
        self.assertEqual(self.changed(result), 0, result.stdout)

    def test_an_agent_gets_no_link(self) -> None:
        result = self.run_role("agent")
        self.assertFalse(self.link.parent.exists())
        self.assertEqual(self.changed(result), 0, result.stdout)
        self.assert_no_warning(result)

    def test_an_agent_that_was_a_server_loses_the_role_s_link_and_nothing_else(self) -> None:
        self.run_role()
        self.run_role("agent")
        self.assertFalse(self.link.is_symlink())
        self.assertFalse(self.link.exists())

    def test_an_agent_leaves_a_kubeconfig_or_symlink_of_the_user_s_own_without_a_warning(self) -> None:
        self.link.parent.mkdir()
        other = self.home / "other.yaml"
        self.link.symlink_to(other)
        result = self.run_role("agent")
        self.assertEqual(os.readlink(self.link), str(other))
        self.link.unlink()
        self.link.write_text("mine\n")
        result = self.run_role("agent")
        self.assertEqual(self.link.read_text(), "mine\n")
        self.assertEqual(self.changed(result), 0, result.stdout)
        self.assert_no_warning(result)


if __name__ == "__main__":
    unittest.main()
