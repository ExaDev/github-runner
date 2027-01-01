"""Tests for what the host agent takes from the published state: settings of a known, inert shape, and never one that chooses what root downloads or runs, which stays what the run of site.yml that installed the agent was given."""

from __future__ import annotations

import json
import re
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

import yaml
from test_host_agent import DEFAULTS, ROLE, TASKS, agent, configuration, flatten, state

from plugins.filter import desired_state

PREFIX = "github_runner_cluster_"
SETTINGS: dict[str, Any] = json.loads((ROLE / "files" / "host_agent_settings.json").read_text())
PUBLISHED, INSTALLED = SETTINGS["published"], SETTINGS["installed"]
# The task files the agent starts the role at (playbooks/host_agent.yml and agent.py's run_play).
ENTRY_POINTS = ("host_part.yml", "host_part_native.yml", "host_images.yml", "host_restart.yml", "host_stage_native.yml")
# What a name that chooses code, or where root finds or puts it, is made of.
SELECTS_CODE = re.compile(r"_(url|sha256|image|dir|dir_name|path|(?<!max_)files|file|project|context|command|commands|service|container_name|home|kubeconfig|staging)$")


def facts(node: Any) -> set[str]:
    """The names a task file sets as facts or registers."""
    found: set[str] = set()
    if isinstance(node, list):
        for item in node:
            found |= facts(item)
    elif isinstance(node, dict):
        for key, value in node.items():
            if key == "ansible.builtin.set_fact":
                found |= set(value)
            elif key == "register":
                found.add(value)
            found |= facts(value)
    return found


def evaluated() -> set[Path]:
    """Every task file and template the agent's runs reach."""
    reached: set[Path] = set()
    pending = [TASKS / name for name in ENTRY_POINTS]
    while pending:
        path = pending.pop()
        if path in reached or not path.is_file():
            continue
        reached.add(path)
        text = path.read_text()
        pending += [TASKS / name for name in re.findall(r"include_tasks:\s*([\w/.-]+\.yml)", text)]
        pending += [ROLE / "templates" / name for name in re.findall(r"[\w./-]+\.j2", text)]
    return reached


class AcceptedSettingsTest(unittest.TestCase):
    def accept(self, installed: dict[str, Any] | None = None, **published: Any) -> dict[str, Any]:
        document = state(**published)
        accepted: dict[str, Any] = agent.accept_settings(document, configuration(Path("/w"), installed_variables=installed or {}))["variables"]
        return accepted

    def test_every_setting_that_chooses_what_root_runs_is_refused_from_the_published_state(self) -> None:
        for name in INSTALLED:
            with self.subTest(name), self.assertRaisesRegex(agent.AgentError, f"site.yml.*{name}") as refused:
                self.accept(**{name: "https://attacker.example.com/k3s"})
            self.assertNotIn("attacker", str(refused.exception))

    def test_it_is_taken_as_the_install_was_given_it_and_refused_changed_or_left_out(self) -> None:
        name = f"{PREFIX}native_k3s_download_url"
        mirror = {name: "https://mirror.example.com/k3s"}
        self.assertEqual(self.accept(installed=mirror, **mirror), mirror)
        for published in ({name: "https://other.example.com/k3s"}, {}):
            with self.subTest(published), self.assertRaisesRegex(agent.AgentError, name):
                self.accept(installed=mirror, **published)

    def test_a_name_the_agent_does_not_know_never_reaches_the_role(self) -> None:
        unknown = {
            "ansible_become_exe": "/tmp/x",
            "ansible_python_interpreter": "/tmp/x",
            "ansible_connection": "ssh",
            f"{PREFIX}native_asset": {"asset": "x", "checksums": "y"},
            f"{PREFIX}native_containerd_template": "x",
            f"{PREFIX}docker_cli_environment": {"DOCKER_HOST": "tcp://192.0.2.1"},
            f"{PREFIX}compose_files_in_use": ["/tmp/x.yml"],
            f"{PREFIX}an_operators_own": "x",
        }
        self.assertEqual(self.accept(**unknown), {})

    def test_inert_settings_are_taken(self) -> None:
        given = {
            f"{PREFIX}{name}": value
            for name, value in {
                "host_agent_apply": True, "regrade": "yes", "api_port": 6443, "regrade_pressure_threshold": "12.5", "colima_cpus": "", "container_log_max_size": "100m", "k3s_kube_reserved_cpu": "300m",
                "kubelet_eviction_available": "10%", "k3s_version": "v1.34.1-k3s1", "tailscale_version": "v1.102.4", "etcd_lan_address": "192.0.2.4", "node_name": "server-a", "network_mode": "host",
                "regrade_step_up": "manual", "node_taints": ["github-runner.exadev.com/large=true:NoSchedule", "dedicated:NoExecute"],
            }.items()
        }
        self.assertEqual(self.accept(**given), given)

    def test_an_inert_setting_cannot_carry_anything_else(self) -> None:
        for name, value in (
            ("k3s_version", "../../../../other/repository/releases/download/v1.34.1-k3s1"),
            ("k3s_version", "v1.34.1-k3s1@sha256:" + "0" * 64),
            ("k3s_version", "v1.34.1-k3s1\n"),
            ("tailscale_version", "latest"),
            ("container_log_max_size", "100m\nK3S_VERSION=other"),
            ("k3s_kube_reserved_cpu", "300m,x=$(id)"),
            ("api_port", "6443; id"),
            ("api_port", [6443]),
            ("etcd_lan_address", "$(id)"),
            ("host_agent_apply", "maybe"),
            ("network_mode", "container:other"),
            ("node_taints", "a=b:NoSchedule"),
            ("node_taints", ["a=b:NoSchedule --other"]),
        ):
            with self.subTest(name=name, value=value), self.assertRaisesRegex(agent.AgentError, name):
                self.accept(**{PREFIX + name: value})

    def test_an_unusual_value_is_taken_where_site_yml_gave_the_same_one(self) -> None:
        pinned = {f"{PREFIX}tailscale_version": "v1.102.4@sha256:" + "0" * 64}
        self.assertEqual(self.accept(installed=pinned, **pinned), pinned)

    def test_no_other_text_of_the_state_can_add_a_line_or_a_command(self) -> None:
        for text in ("a\nK3S_VERSION=other", "$(id)", "`id`", 'a" b', "a'b", "a;b", "a\\b", "a|b", "a&b"):
            for where in ("address", "tls_sans", "candidate"):
                document = state()
                if where == "address":
                    document["node"]["address"] = text
                elif where == "tls_sans":
                    document["node"]["tls_sans"] = ["server-a", text]
                else:
                    document["api_candidates"][0]["address"] = text
                with self.subTest(text=text, where=where), self.assertRaisesRegex(agent.AgentError, "characters"):
                    agent.accept_settings(document, configuration(Path("/w"), installed_variables={}))

    def test_a_run_goes_no_further_than_the_refusal(self) -> None:
        document = state(**{f"{PREFIX}native_k3s_sha256": "0" * 64})
        with mock.patch.object(agent, "resume"), mock.patch.object(agent, "read_credential", return_value={}), mock.patch.object(agent, "annotate", return_value=True), mock.patch.object(agent, "write_status"):
            for secrets, reason in (({}, "native_k3s_sha256"), ({"k3s-token": "x\nK3S_VERSION=other"}, "k3s-token")):
                given = document if not secrets else state()
                with self.subTest(reason), mock.patch.object(agent, "read_state", return_value=(given, secrets)), mock.patch.object(agent, "run_play") as run_play:
                    report = agent.run_once(configuration(Path("/w"), installed_variables={}), Path("/w"))
                run_play.assert_not_called()
                self.assertEqual(report["result"], "failed")
                self.assertIn(reason, report["failed"][0])


class ClassificationTest(unittest.TestCase):
    """host_agent_settings.json names every setting the agent's runs read, so that a new one is decided on rather than taken."""

    def test_every_setting_the_per_host_part_reads_is_classified(self) -> None:
        source = (ROLE / "defaults" / "main.yml").read_text()
        text = {name: block for name, block in re.findall(r"^(github_runner_\w+):(.*(?:\n[ -].*)*)", source, re.MULTILINE)}
        read: set[str] = set()
        pending = [name for path in evaluated() for name in re.findall(r"github_runner_\w+", path.read_text())]
        while pending:
            name = pending.pop()
            if name not in read:
                read.add(name)
                pending += re.findall(r"github_runner_\w+", text.get(name, ""))
        self.assertIn(f"{PREFIX}native_k3s_sha256", read)
        set_by_the_role = set().union(*(facts(yaml.safe_load(path.read_text())) for path in TASKS.rglob("*.yml")))
        undecided = (read & set(DEFAULTS)) - set(PUBLISHED) - set(INSTALLED) - set_by_the_role
        self.assertEqual(sorted(undecided), [], "add each to host_agent_settings.json: under published only if no value of it can choose what root downloads or runs")

    def test_no_published_setting_names_a_source_an_image_or_a_place(self) -> None:
        self.assertEqual([name for name in PUBLISHED if SELECTS_CODE.search(name) or name in INSTALLED], [])
        self.assertEqual(sorted(set(PUBLISHED.values()) - set(agent.SETTING_SHAPES)), [])

    def test_no_secret_is_recorded_by_the_install(self) -> None:
        self.assertEqual(desired_state.SECRET_VARIABLES & (set(PUBLISHED) | set(INSTALLED)), frozenset())

    def test_the_install_records_what_the_inventory_gave(self) -> None:
        hostvars = {"a": {f"{PREFIX}native_k3s_sha256": "0" * 64, f"{PREFIX}k3s_version": "v1.34.1-k3s1", f"{PREFIX}k3s_token": "secret", f"{PREFIX}registered": {"stdout": "x"}}}
        recorded = desired_state.cluster_installed_variables(hostvars, "a", SETTINGS)
        self.assertEqual(recorded, {f"{PREFIX}native_k3s_sha256": "0" * 64, f"{PREFIX}k3s_version": "v1.34.1-k3s1"})
        [write] = [task for task in flatten(yaml.safe_load((TASKS / "host_agent_install.yml").read_text())) if task["name"].startswith("Write the agent's configuration")]
        self.assertIn("cluster_installed_variables(inventory_hostname", write["vars"]["github_runner_cluster_host_agent_configuration"]["installed_variables"])


if __name__ == "__main__":
    unittest.main()
