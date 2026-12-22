"""Tests for the inventory's own kubelet image GC and eviction figures on a Compose node that is not on Colima: the .env and overlay they reach the node through (templates/env.j2, defaults/main.yml) and the refusals that precede any change (tasks/kubelet_settings.yml)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[2]
ROLE = ROOT / "roles" / "github_runner_cluster"
ANSIBLE_PLAYBOOK = os.environ.get("ANSIBLE_PLAYBOOK", "ansible-playbook")
HIGH = "github_runner_cluster_kubelet_image_gc_high_percent"
LOW = "github_runner_cluster_kubelet_image_gc_low_percent"
EVICTION = "github_runner_cluster_kubelet_eviction_available"
SETTINGS: dict[str, Any] = {HIGH: 95, LOW: 90, EVICTION: "5%"}
OVERLAY = "docker-compose.kubelet-config.yml"


def ansible_env() -> dict[str, str]:
    return {**os.environ, "ANSIBLE_COLLECTIONS_PATH": str(ROOT / "playbooks" / "collections"), "ANSIBLE_LOCALHOST_WARNING": "false", "ANSIBLE_INVENTORY_UNPARSED_WARNING": "false", "ANSIBLE_RETRY_FILES_ENABLED": "false"}


class WorkDirTest(unittest.TestCase):
    def setUp(self) -> None:
        self.work = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.work)

    def playbook(self, path: Path, variables: dict[str, Any]) -> subprocess.CompletedProcess[str]:
        args = [ANSIBLE_PLAYBOOK, str(path), "-e", json.dumps(variables)]
        return subprocess.run(args, capture_output=True, text=True, check=False, cwd=self.work, env=ansible_env(), timeout=120)


class EnvRenderTest(WorkDirTest):
    def test_the_inventorys_figures_reach_the_env_with_the_overlay_and_no_ceiling(self) -> None:
        env, files = self.work / "env", self.work / "files.json"
        variables = {"env_output": str(env), "compose_files_output": str(files), "github_runner_cluster_dir": "/srv/github-runner", **SETTINGS}
        result = self.playbook(ROOT / "tests" / "cluster_versions" / "render_env.yml", variables)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        lines = env.read_text().splitlines()
        for line in ("K3S_IMAGE_GC_HIGH_PERCENT=95", "K3S_IMAGE_GC_LOW_PERCENT=90", "K3S_EVICTION_AVAILABLE=5%"):
            self.assertIn(line, lines)
        self.assertEqual([line for line in lines if "CEILING" in line], [])
        self.assertIn(OVERLAY, json.loads(files.read_text()))


class RefusalTest(WorkDirTest):
    def check(self, settings: dict[str, Any], system: str = "Linux", kind: str = "other") -> subprocess.CompletedProcess[str]:
        play = self.work / "check.yml"
        play.write_text(yaml.safe_dump([{
            "hosts": "localhost",
            "connection": "local",
            "gather_facts": False,
            "vars_files": [str(ROLE / "defaults" / "main.yml")],
            "tasks": [
                {"ansible.builtin.set_fact": {"ansible_facts": {"system": system}, "github_runner_cluster_effective_runtime": {"kind": kind}}},
                {"ansible.builtin.include_tasks": str(ROLE / "tasks" / "kubelet_settings.yml")},
            ],
        }]))
        return self.playbook(play, settings)

    def assert_refused(self, result: subprocess.CompletedProcess[str], text: str) -> None:
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn(text, result.stdout)

    def test_none_set_and_all_set_pass(self) -> None:
        for settings in ({}, SETTINGS, {**SETTINGS, EVICTION: "2Gi"}):
            with self.subTest(settings=settings):
                result = self.check(settings)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_some_without_the_others_are_refused(self) -> None:
        for name in SETTINGS:
            with self.subTest(only=name):
                self.assert_refused(self.check({name: SETTINGS[name]}), "set together")

    def test_thresholds_out_of_order_or_range_and_a_malformed_eviction_figure_are_refused(self) -> None:
        for change in ({HIGH: 90, LOW: 90}, {HIGH: 101}, {LOW: -1}, {HIGH: "high"}, {EVICTION: "lots"}):
            with self.subTest(change=change):
                self.assert_refused(self.check({**SETTINGS, **change}), "must be")

    def test_a_colima_node_refuses_them_since_the_role_derives_its_own(self) -> None:
        self.assert_refused(self.check(SETTINGS, system="Darwin", kind="colima"), "Colima")

    def test_the_role_checks_them_before_the_colima_vm_is_touched(self) -> None:
        text = (ROLE / "tasks" / "main.yml").read_text()
        self.assertLess(text.index("include_tasks: kubelet_settings.yml"), text.index("include_tasks: colima_size.yml"))


if __name__ == "__main__":
    unittest.main()
