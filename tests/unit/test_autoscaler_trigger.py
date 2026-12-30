"""Tests for when the github_runner_arc role runs an autoscaler pass itself: only a Helm upgrade reverts maxRunners to its floor, so a run that changed no release of a scope has nothing to reconcile and must not pay for a pass."""

from __future__ import annotations

import unittest
from pathlib import Path
from typing import Any

import yaml

TASKS = Path(__file__).resolve().parents[2] / "roles" / "github_runner_arc" / "tasks"


def task(file: str, prefix: str) -> dict[str, Any]:
    [found] = [item for item in yaml.safe_load((TASKS / file).read_text()) if item["name"].startswith(prefix)]
    return found


class AutoscalerTriggerTest(unittest.TestCase):
    def test_a_changed_release_is_noted_for_its_scope_straight_after_the_upgrade(self) -> None:
        names = [item["name"] for item in yaml.safe_load((TASKS / "install_scale_sets.yml").read_text())]
        upgrade = next(index for index, name in enumerate(names) if name.startswith("Install/upgrade the scale-set releases"))
        note = task("install_scale_sets.yml", "Note whether this run changed a release")
        # Straight after, before another task reuses the registered result.
        self.assertEqual(names.index(note["name"]), upgrade + 1)
        self.assertIn("if github_runner_arc_api_call.results | selectattr('changed') | list | length > 0 else []", note["ansible.builtin.set_fact"]["github_runner_arc_upgraded_scopes"])
        self.assertIn("org | exadev.github_runner.arc_scope", note["ansible.builtin.set_fact"]["github_runner_arc_upgraded_scopes"])

    def test_the_pass_runs_only_for_a_scope_with_a_changed_release(self) -> None:
        trigger = task("install_org.yml", "Trigger an immediate autoscaler reconcile")
        self.assertIn("org | exadev.github_runner.arc_scope in github_runner_arc_upgraded_scopes | default([])", trigger["when"])


if __name__ == "__main__":
    unittest.main()
