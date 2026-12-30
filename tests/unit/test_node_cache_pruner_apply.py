"""Tests for how the github_runner_arc role applies the node cache pruner's manifests: in one module call, since a call costs seconds and the pruner has a Role and RoleBinding for every scale set, so a loop grows with the fleet."""

from __future__ import annotations

import unittest
from pathlib import Path

import yaml

TASKS = Path(__file__).resolve().parents[2] / "roles" / "github_runner_arc" / "tasks" / "install_node_cache_pruner.yml"


class PrunerApplyTest(unittest.TestCase):
    def test_every_manifest_is_applied_in_one_call(self) -> None:
        [block] = [item for item in yaml.safe_load(TASKS.read_text()) if "block" in item and any(task["name"].endswith("install/upgrade the pruner") for task in item["block"])]
        [apply] = [task for task in block["block"] if task["name"].endswith("install/upgrade the pruner")]
        self.assertNotIn("loop", apply)
        self.assertEqual(apply["kubernetes.core.k8s"], {"definition": "{{ github_runner_arc_node_cache_pruner_resources }}"})


if __name__ == "__main__":
    unittest.main()
