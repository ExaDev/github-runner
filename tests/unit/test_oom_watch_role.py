"""Tests that the github_runner_arc role grants the oom-watch container (scripts/oom-watch.sh) what it needs and runs it. The kind test runs the script as cluster-admin, where a missing grant would go unseen: a refused watch is only retried."""

from __future__ import annotations

import unittest
from pathlib import Path
from typing import Any

import yaml

TASKS = Path(__file__).resolve().parents[2] / "roles" / "github_runner_arc" / "tasks" / "install_platform.yml"


def definitions() -> list[dict[str, Any]]:
    found = [task.get("kubernetes.core.k8s", {}).get("definition") for task in yaml.safe_load(TASKS.read_text())]
    return [definition for definition in found if isinstance(definition, dict)]


def heartbeat_rules() -> list[dict[str, Any]]:
    """The rules of every Role and ClusterRole bound to the heartbeat ServiceAccount."""
    bound = {d["roleRef"]["name"] for d in definitions() if d["kind"].endswith("RoleBinding") and any(s["name"] == "heartbeat" for s in d["subjects"])}
    return [rule for d in definitions() if d["kind"] in ("Role", "ClusterRole") and d["metadata"]["name"] in bound for rule in d["rules"]]


class GrantTest(unittest.TestCase):
    def granted(self, resource: str, name: str | None = None) -> set[str]:
        return {verb for rule in heartbeat_rules() if resource in rule["resources"] and (name is None or name in str(rule.get("resourceNames", ""))) for verb in rule["verbs"]}

    def test_it_may_watch_the_runner_pods_and_runners(self) -> None:
        self.assertLessEqual({"get", "list", "watch"}, self.granted("pods"))
        self.assertLessEqual({"get", "list", "watch"}, self.granted("ephemeralrunners"))

    def test_it_may_read_and_write_the_record(self) -> None:
        self.assertEqual(self.granted("configmaps", "oom-kills"), {"get", "patch"})

    def test_the_container_runs_the_watcher_in_the_platform_namespace(self) -> None:
        [deployment] = [d for d in definitions() if d["kind"] == "Deployment" and d["metadata"]["name"] == "heartbeat"]
        [container] = [c for c in deployment["spec"]["template"]["spec"]["containers"] if c["name"] == "oom-watch"]
        self.assertEqual(container["command"], ["/app/scripts/oom-watch.sh"])
        self.assertEqual(container["env"], [{"name": "OOM_WATCH_NAMESPACE", "value": "{{ github_runner_arc_platform_namespace }}"}])


if __name__ == "__main__":
    unittest.main()
