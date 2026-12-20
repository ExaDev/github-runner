"""Tests for the ARC role's node eligibility labels (roles/github_runner_arc/tasks/label_nodes.yml): each node of github_runner_arc_labelled_nodes is labelled and each node of github_runner_arc_unlabelled_nodes has the label removed, so a node taken off the eligible set runs no more of ARC's pods without its label being removed by hand. Nodes in neither list are left as they are, since the role's contract allows nodes labelled some other way."""

from __future__ import annotations

import unittest
from pathlib import Path
from typing import Any

import yaml

ROLE = Path(__file__).resolve().parents[2] / "roles" / "github_runner_arc"
TASKS: list[dict[str, Any]] = yaml.safe_load((ROLE / "tasks" / "label_nodes.yml").read_text())
MAIN = (ROLE / "tasks" / "main.yml").read_text()
VALIDATE = (ROLE / "tasks" / "validate.yml").read_text()
DEFAULTS: dict[str, Any] = yaml.safe_load((ROLE / "defaults" / "main.yml").read_text())
SPECS: dict[str, Any] = yaml.safe_load((ROLE / "meta" / "argument_specs.yml").read_text())


def task_looping_over(variable: str) -> dict[str, Any]:
    return next(task for task in TASKS if task.get("loop") == "{{ " + variable + " }}")


class LabelNodesTest(unittest.TestCase):
    def test_each_listed_node_is_labelled(self) -> None:
        apply = task_looping_over("github_runner_arc_labelled_nodes")["kubernetes.core.k8s"]
        self.assertEqual(apply["state"], "patched")
        self.assertIn("github_runner_arc_node_label_value", apply["definition"]["metadata"]["labels"])

    def test_each_unlabelled_node_loses_the_label(self) -> None:
        removal = task_looping_over("github_runner_arc_unlabelled_nodes")["kubernetes.core.k8s"]
        self.assertEqual(removal["state"], "patched")
        # A null label value is how a merge patch removes a label.
        self.assertEqual(removal["definition"]["metadata"]["labels"], "{{ {github_runner_arc_node_label_key: None} }}")

    def test_the_tasks_run_when_either_list_names_a_node(self) -> None:
        self.assertIn("(github_runner_arc_labelled_nodes + github_runner_arc_unlabelled_nodes) | length > 0", MAIN)

    def test_the_list_defaults_empty_and_is_specified(self) -> None:
        self.assertEqual(DEFAULTS["github_runner_arc_unlabelled_nodes"], [])
        spec = SPECS["argument_specs"]["main"]["options"]["github_runner_arc_unlabelled_nodes"]
        self.assertEqual((spec["type"], spec["elements"], spec["default"]), ("list", "str", []))

    def test_a_node_in_both_lists_is_refused(self) -> None:
        self.assertIn("github_runner_arc_labelled_nodes | intersect(github_runner_arc_unlabelled_nodes) | length > 0", VALIDATE)


if __name__ == "__main__":
    unittest.main()
