"""Every task of the cluster role that reads containers from a Docker daemon is bounded.

`docker ps` or `docker inspect` can fail to return for one wedged container while the daemon answers everything else, and an unbounded task then holds the run, the host agent's pass and whatever waits on them.
"""

from __future__ import annotations

import pathlib
import re
import unittest
from collections.abc import Iterator

import yaml

TASKS = pathlib.Path(__file__).resolve().parents[2] / "roles" / "github_runner_cluster" / "tasks"
DOCKER_READ = re.compile(r"\bdocker\b[^\n]*\b(ps|inspect)\b")


def tasks_in(entries: list[object] | None) -> Iterator[dict[str, object]]:
    for task in entries or []:
        if not isinstance(task, dict):
            continue
        yield task
        for section in ("block", "rescue", "always"):
            yield from tasks_in(task.get(section))


def script_of(task: dict[str, object]) -> str:
    return "".join(str(value) for key, value in task.items() if key.split(".")[-1] in ("shell", "command"))


class DockerReadTimeoutTest(unittest.TestCase):
    def test_every_docker_read_has_a_timeout(self) -> None:
        reads: list[str] = []
        unbounded: list[str] = []
        for path in sorted(TASKS.rglob("*.yml")):
            for task in tasks_in(yaml.safe_load(path.read_text())):
                if DOCKER_READ.search(script_of(task)):
                    name = f"{path.relative_to(TASKS)}: {task.get('name')}"
                    reads.append(name)
                    if "timeout" not in task:
                        unbounded.append(name)
        self.assertTrue(reads, "found no Docker reads, so the search is broken")
        self.assertEqual([], unbounded)


if __name__ == "__main__":
    unittest.main()
