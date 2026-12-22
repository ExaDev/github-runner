"""Shell tasks that use bash syntax ask for bash: Ansible runs a shell task with /bin/sh, which is dash on Debian and Ubuntu and refuses `set -o pipefail`."""
from __future__ import annotations

import unittest
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import yaml

REPO = Path(__file__).resolve().parents[2]
SHELL_KEYS = ("ansible.builtin.shell", "shell")


def shell_tasks(node: Any) -> Iterator[tuple[str, str, str | None]]:
    """The name, command and executable of every shell task in a parsed task file, those inside blocks included."""
    if isinstance(node, list):
        for item in node:
            yield from shell_tasks(item)
    elif isinstance(node, dict):
        for key in SHELL_KEYS:
            if key in node:
                module = node[key]
                options = module if isinstance(module, dict) else {"cmd": module}
                arguments = {**options, **(node.get("args") or {})}
                yield str(node.get("name")), str(arguments.get("cmd")), arguments.get("executable")
        for value in node.values():
            yield from shell_tasks(value)


class RoleShellTasksTest(unittest.TestCase):
    def test_a_task_that_sets_pipefail_runs_in_bash(self) -> None:
        found = [
            (path.relative_to(REPO), name, executable)
            for folder in ("tasks", "handlers")
            for path in sorted((REPO / "roles").glob(f"*/{folder}/**/*.yml"))
            for name, command, executable in shell_tasks(yaml.safe_load(path.read_text()))
            if "pipefail" in command
        ]
        self.assertTrue(found, "no shell task sets pipefail, so this checks nothing")
        for path, name, executable in found:
            with self.subTest(path=str(path), task=name):
                self.assertEqual(Path(executable or "/bin/sh").name, "bash")


if __name__ == "__main__":
    unittest.main()
