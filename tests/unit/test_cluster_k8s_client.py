"""Every task file of the cluster role that calls the Kubernetes API from its own host gives that host the client first."""

from __future__ import annotations

import unittest
from pathlib import Path
from typing import Any

import yaml

TASKS = Path(__file__).resolve().parents[2] / "roles" / "github_runner_cluster" / "tasks"
# Reached only on a host that waits for the nodes, which tasks/main.yml gives the client before the first of them.
WAITING_HOST_ONLY = {"main.yml", "wait_for_nodes.yml", "cluster_dns.yml", "cluster_dns_pass.yml"}


def block_lists(tasks: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    nested = [block_lists(task[key]) for task in tasks for key in ("block", "rescue", "always") if key in task]
    return [tasks, *(found for group in nested for found in group)]


def calls_the_api(task: dict[str, Any]) -> bool:
    return any(key.startswith("kubernetes.core.") for key in task)


def gives_the_client(task: dict[str, Any]) -> bool:
    return task.get("ansible.builtin.include_role", {}).get("name") == "github_runner_k8s_client"


class ClientBeforeApiTest(unittest.TestCase):
    def test_every_call_follows_the_client(self) -> None:
        for path in sorted(TASKS.rglob("*.yml")):
            if path.relative_to(TASKS).as_posix() in WAITING_HOST_ONLY:
                continue
            for tasks in block_lists(yaml.safe_load(path.read_text())):
                given = False
                for task in tasks:
                    given = given or gives_the_client(task)
                    if calls_the_api(task):
                        with self.subTest(file=path.name, task=task["name"]):
                            self.assertTrue(given, "no github_runner_k8s_client include before this call")


if __name__ == "__main__":
    unittest.main()
