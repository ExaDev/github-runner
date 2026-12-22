"""Where the github_runner_arc role lets its own workloads run: with github_runner_arc_node_label_key set, each control Deployment is restricted to the nodes carrying the label, like the controller and the listeners, so none lands on a node the fleet keeps work off (a removable agent on removable storage, say), where it can sit unstarted while the scale sets go unmanaged."""

from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[2]
ROLE = ROOT / "roles" / "github_runner_arc"
# Renders one template file with the role's defaults and constants.
EXPRESSION = ROOT / "tests" / "node_cache_pruner" / "kept.yml"
SELECTOR = "github_runner_arc_platform_node_selector"
LABEL_KEY = "example.com/ci-eligible"
SET = {"github_runner_arc_node_label_key": LABEL_KEY, "github_runner_arc_node_label_value": "true"}

# Every workload the role installs, as (file, kind) in file order. A workload added to the role fails the inventory test below until it is listed in one of the two tables. Restricted to eligible nodes: these keep the fleet working.
RESTRICTED_TEMPLATES = (("node-recovery.yaml.j2", "Deployment"), ("fleet-role.yaml.j2", "Deployment"))
RESTRICTED_TASKS = (("install_platform.yml", "Deployment"), ("install_platform.yml", "Deployment"))
# Placed by a rule of their own.
PLACED_OTHERWISE = (
    ("fleet-role.yaml.j2", "DaemonSet"),  # the probe: wherever an etcd voter or voter candidate is
    ("install_psi_reporter.yml", "DaemonSet"),  # each eligible node, and its removal
    ("install_psi_reporter.yml", "DaemonSet"),
    ("node-cache-pruner.yaml.j2", "DaemonSet"),  # each eligible node
    ("pull-secret-renewal.yaml.j2", "CronJob"),  # eligible nodes, covered by test_pull_secret_source
    ("reconciler.yaml.j2", "CronJob"),  # eligible nodes, off the voters where it can be, covered by test_reconciler_arc
    ("registry-cache.yaml.j2", "Deployment"),  # github_runner_arc_registry_cache_node_selector
    ("runner-reaper.yaml.j2", "CronJob"),  # eligible nodes, covered by test_runner_reaper_role
)
WORKLOAD = re.compile(r"^\s*kind: (Deployment|DaemonSet|StatefulSet|CronJob|Job)$", re.MULTILINE)


def render(template: str, **role_vars: Any) -> str:
    with tempfile.TemporaryDirectory() as work:
        source = Path(work) / "template.j2"
        source.write_text(template)
        output = Path(work) / "output"
        extra = Path(work) / "extra.json"
        extra.write_text(json.dumps({"kept_template": str(source), "kept_output": str(output), **role_vars}))
        env = {**os.environ, "ANSIBLE_COLLECTIONS_PATH": str(ROOT / "playbooks" / "collections"), "ANSIBLE_LOCALHOST_WARNING": "false", "ANSIBLE_INVENTORY_UNPARSED_WARNING": "false", "ANSIBLE_HOME": str(Path(work) / "home")}
        completed = subprocess.run([os.environ.get("ANSIBLE_PLAYBOOK", "ansible-playbook"), str(EXPRESSION), "-e", f"@{extra}"], env=env, cwd=work, capture_output=True, text=True, stdin=subprocess.DEVNULL, check=False)
        assert completed.returncode == 0, completed.stdout + completed.stderr
        return output.read_text()


def manifests(name: str, **role_vars: Any) -> list[dict[str, Any]]:
    text = render(f"{{{{ lookup('ansible.builtin.template', '{ROLE / 'templates' / name}') }}}}", **role_vars)
    return [document for document in yaml.safe_load_all(text) if document]


def task_definitions(tasks: Any) -> list[dict[str, Any]]:
    """The inline Kubernetes definitions of a task list, blocks included."""
    found: list[dict[str, Any]] = []
    for task in tasks:
        for section in ("block", "rescue", "always"):
            found += task_definitions(task.get(section, []))
        definition = task.get("kubernetes.core.k8s", {}).get("definition")
        if isinstance(definition, dict):
            found.append(definition)
    return found


class InventoryTest(unittest.TestCase):
    def test_every_workload_the_role_installs_has_a_placement_rule(self) -> None:
        installed = sorted((path.name, kind) for directory in ("tasks", "templates") for path in (ROLE / directory).iterdir() for kind in WORKLOAD.findall(path.read_text()))
        self.assertEqual(installed, sorted(RESTRICTED_TEMPLATES + RESTRICTED_TASKS + PLACED_OTHERWISE))


class EligibleNodesTest(unittest.TestCase):
    def test_each_templated_control_deployment_selects_the_eligible_nodes(self) -> None:
        for name, kind in RESTRICTED_TEMPLATES:
            with self.subTest(name):
                [workload] = [m for m in manifests(name, **SET) if m["kind"] == kind]
                self.assertEqual(workload["spec"]["template"]["spec"].get("nodeSelector"), {LABEL_KEY: "true"})

    def test_a_pruning_watcher_needs_a_node_that_is_both_control_plane_and_eligible(self) -> None:
        [workload] = [m for m in manifests("node-recovery.yaml.j2", github_runner_arc_node_recovery_prune_after_seconds=600, **SET) if m["kind"] == "Deployment"]
        pod = workload["spec"]["template"]["spec"]
        self.assertEqual(list(pod["nodeSelector"]), [LABEL_KEY])
        self.assertIn("nodeAffinity", pod["affinity"])

    def test_without_a_label_key_the_templated_deployments_are_unrestricted(self) -> None:
        for name, kind in RESTRICTED_TEMPLATES:
            with self.subTest(name):
                [workload] = [m for m in manifests(name) if m["kind"] == kind]
                self.assertNotIn("nodeSelector", workload["spec"]["template"]["spec"])

    def test_each_inline_control_deployment_takes_the_platform_selector(self) -> None:
        for name in sorted({name for name, _ in RESTRICTED_TASKS}):
            tasks = yaml.safe_load((ROLE / "tasks" / name).read_text())
            deployments = [d for d in task_definitions(tasks) if d["kind"] == "Deployment"]
            self.assertEqual(len(deployments), RESTRICTED_TASKS.count((name, "Deployment")))
            for deployment in deployments:
                with self.subTest(deployment["metadata"]["name"]):
                    self.assertEqual(deployment["spec"]["template"]["spec"].get("nodeSelector"), "{{ " + SELECTOR + " }}")

    def test_the_platform_selector_is_the_eligibility_label_or_empty(self) -> None:
        expression = "{{ " + SELECTOR + " | to_json }}"
        self.assertEqual(json.loads(render(expression, **SET)), {LABEL_KEY: "true"})
        self.assertEqual(json.loads(render(expression)), {})


if __name__ == "__main__":
    unittest.main()
