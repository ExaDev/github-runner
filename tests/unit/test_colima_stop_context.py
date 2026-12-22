"""Every place the cluster role stops a Colima profile keeps the user's Docker configuration out of the stop. `colima stop` removes the profile's Docker context, which resets the current context when it was that one, and the role's starts pass --activate=false, so nothing would set it back. Colima removes the context through the docker CLI, and only when the CLI finds it, so a stop that runs with DOCKER_CONFIG naming an empty directory changes nothing. The behaviour of each place is tested with its own tests; this holds any place added later to the same rule."""

from __future__ import annotations

import re
import unittest
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import yaml

ROLE = Path(__file__).resolve().parents[2] / "roles" / "github_runner_cluster"
DEFAULTS: dict[str, Any] = yaml.safe_load((ROLE / "defaults" / "main.yml").read_text())
STOP_ENVIRONMENT = "{{ github_runner_cluster_runtime_stop_environment }}"


def tasks_in(node: Any) -> Iterator[dict[str, Any]]:
    """Every task in a list of them, those in blocks included."""
    for task in node or []:
        yield task
        for section in ("block", "rescue", "always"):
            yield from tasks_in(task.get(section))


class StopContextTest(unittest.TestCase):
    def test_every_task_that_stops_a_profile_runs_with_the_stop_environment(self) -> None:
        stops = []
        for path in sorted((ROLE / "tasks").rglob("*.yml")):
            for task in tasks_in(yaml.safe_load(path.read_text())):
                command = task.get("ansible.builtin.command") or task.get("ansible.builtin.shell") or {}
                words = re.findall(r"[\w./-]+", str(command))
                if any(pair == ("colima", "stop") for pair in zip(words, words[1:])):
                    stops.append((path.name, task["name"], task.get("environment")))
        self.assertTrue(stops)
        self.assertEqual([stop for stop in stops if stop[2] != STOP_ENVIRONMENT], [])

    def test_every_file_that_stops_a_profile_first_tells_the_watchdog(self) -> None:
        # The watchdog starts a stopped profile unless the stop was announced (tasks/runtime_hold.yml).
        for path in sorted((ROLE / "tasks").rglob("*.yml")):
            steps = []
            for task in tasks_in(yaml.safe_load(path.read_text())):
                words = re.findall(r"[\w./-]+", str(task.get("ansible.builtin.command") or {}))
                if any(pair == ("colima", "stop") for pair in zip(words, words[1:])):
                    steps.append("stop")
                elif task.get("ansible.builtin.include_tasks") == "runtime_hold.yml":
                    steps.append("hold")
            if "stop" in steps:
                with self.subTest(path=path.name):
                    self.assertEqual(steps[0], "hold")

    def test_every_script_line_that_stops_a_profile_sets_the_empty_configuration(self) -> None:
        stops = [line.strip() for path in sorted((ROLE / "files").rglob("*.sh")) for line in path.read_text().splitlines() if re.search(r"\bcolima stop --profile", line) and not line.lstrip().startswith("#")]
        self.assertTrue(stops)
        self.assertEqual([line for line in stops if "DOCKER_CONFIG=/var/empty" not in line], [])

    def test_every_stop_a_message_tells_a_person_to_run_sets_the_empty_configuration(self) -> None:
        lines = [line.strip() for path in sorted((ROLE / "tasks").rglob("*.yml")) for line in path.read_text().splitlines() if "colima stop --profile" in line and not line.lstrip().startswith("#")]
        self.assertTrue(lines)
        self.assertEqual([line for line in lines if line.count("colima stop --profile") != line.count("DOCKER_CONFIG=/var/empty colima stop --profile")], [])

    def test_the_stop_environment_is_the_runtimes_with_an_empty_docker_configuration(self) -> None:
        self.assertEqual(DEFAULTS["github_runner_cluster_runtime_stop_environment"], "{{ github_runner_cluster_runtime_environment | combine({'DOCKER_CONFIG': '/var/empty'}) }}")


if __name__ == "__main__":
    unittest.main()
