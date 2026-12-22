"""Checks that every task in the collection's roles that runs a kubectl command which can stream or block is bounded, so one stuck call cannot hold up a whole play.

A kubectl exec, attach, port-forward, run, `logs --follow` or `get --watch` holds a stream open for as long as the API server and the far end keep it, and a wait, `rollout status` or drain blocks until its condition holds. failed_when does nothing for a task that never returns, so each such task needs a bound: the task's own `timeout:` (on it or on an enclosing block), or, for the commands that take one, kubectl's own non-zero --timeout. The streaming commands take only the task's timeout, since kubectl's --request-timeout does not bound a stream once it is open.

kubectl is found as the word itself (a literal command, `docker exec <container> kubectl`, `k3s kubectl`) and as any variable a role's tasks set to a command ending in kubectl, such as github_runner_cluster_native_api_argv, to which a task appends its arguments.
"""

from __future__ import annotations

import functools
import re
import unittest
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[2]

# Commands that hold a stream open until the far end ends it: only the task's own timeout bounds them.
STREAMING = frozenset({"exec", "attach", "port-forward", "run"})
# Commands that block until a condition holds and take their own --timeout (0 meaning no limit for rollout status and drain).
WAITING = frozenset({"wait", "drain"})
# Global flags that take their value as the next word, so the word after one is not the command.
VALUE_FLAGS = frozenset({"-n", "--namespace", "--kubeconfig", "--context", "--cluster", "--user", "-s", "--server", "--as", "--token", "--request-timeout", "-v", "--v"})
# The modules that run a command, and whether each runs it through a shell, where a pipe, list operator or line end ends one command.
COMMAND_MODULES = {"command": False, "ansible.builtin.command": False, "shell": True, "ansible.builtin.shell": True, "raw": True, "ansible.builtin.raw": True}
NESTED = ("block", "rescue", "always")
# A shell command ends at a pipe, a list operator, a subshell's close or an unescaped line end.
SEGMENT_END = re.compile(r"\|\||&&|[|;)]|(?<!\\)\n")


class _TolerantLoader(getattr(yaml, "CSafeLoader", yaml.SafeLoader)):  # type: ignore[misc]
    """Reads Ansible's tagged scalars (!unsafe, !vault) as plain strings."""


_TolerantLoader.add_multi_constructor("!", lambda loader, _suffix, node: loader.construct_scalar(node))


@functools.cache
def _load(path: Path) -> Any:
    return yaml.load(path.read_text(), Loader=_TolerantLoader)  # noqa: S506 - a SafeLoader subclass


def _tasks(entries: Any, bounded: bool = False) -> Iterator[tuple[dict[str, Any], bool]]:
    """Every task in a task list, blocks' tasks included: (task, whether an enclosing block sets a timeout)."""
    if not isinstance(entries, list):
        return
    for task in entries:
        if not isinstance(task, dict):
            continue
        if any(key in task for key in NESTED):
            for key in NESTED:
                yield from _tasks(task.get(key), bounded or "timeout" in task)
        else:
            yield task, bounded


def task_files(root: Path) -> list[Path]:
    """Every tasks and handlers file of every role, at any depth."""
    return sorted({*root.glob("roles/*/tasks/**/*.yml"), *root.glob("roles/*/handlers/**/*.yml")})


def kubectl_variables(files: list[Path]) -> frozenset[str]:
    """Names the roles' tasks give to a command that ends in kubectl, to which tasks append their arguments."""
    names: set[str] = set()
    for path in files:
        for task, _ in _tasks(_load(path)):
            for module in ("set_fact", "ansible.builtin.set_fact"):
                facts = task.get(module)
                if isinstance(facts, dict):
                    names.update(name for name, value in facts.items() if isinstance(value, str) and re.search(r"['\"]kubectl['\"]\s*\]", value))
    return frozenset(names)


def _command_text(task: dict[str, Any]) -> tuple[str, bool] | None:
    """The command a command, shell or raw task runs, as one string, and whether a shell runs it; None for any other task."""
    for module, shell in COMMAND_MODULES.items():
        if module in task:
            args = task[module]
            if isinstance(args, dict):
                args = args.get("argv", args.get("cmd", ""))
            return (" ".join(map(str, args)) if isinstance(args, list) else str(args)), shell
    return None


def _subcommand(words: list[str]) -> tuple[str, list[str]] | None:
    """kubectl's command and the words after it, skipping global flags and their values."""
    index = 0
    while index < len(words):
        word = words[index]
        if word.startswith("-"):
            index += 2 if word in VALUE_FLAGS else 1
            continue
        return word, words[index + 1 :]
    return None


def _has_timeout(words: list[str]) -> bool:
    """Whether the words carry kubectl's own --timeout, set to more than nothing."""
    for index, word in enumerate(words):
        value = word.removeprefix("--timeout=") if word.startswith("--timeout=") else (words[index + 1] if word == "--timeout" and index + 1 < len(words) else None)
        if value is not None and not re.fullmatch(r"0+[a-z]*", value):
            return True
    return False


def unbounded_calls(text: str, variables: frozenset[str], task_timeout: bool, shell: bool = True) -> list[str]:
    """The kubectl calls in one task's command that can stream or block with nothing to bound them."""
    marker = re.compile(r"\bkubectl\b|" + "|".join(rf"\b{re.escape(name)}\b" for name in sorted(variables))) if variables else re.compile(r"\bkubectl\b")
    found = []
    for match in marker.finditer(text):
        rest = text[match.end() :]
        # Without a shell (the command module, an argv list or a template building one) the whole rest is the one command, line ends included.
        end = SEGMENT_END.search(rest) if shell else None
        segment = rest[: end.start()] if end else rest
        # Template punctuation around argv lists and shell quoting are not words of the command.
        words = [word for word in re.split(r"[\s'\",\[\]+]+", segment.replace("\\\n", " ")) if word and word not in ("}}", "{{")]
        parsed = _subcommand(words)
        if parsed is None:
            continue
        command, args = parsed
        follows = command == "logs" and any(word in ("-f", "--follow") or word.startswith("--follow=true") for word in args)
        watches = command == "get" and any(word in ("-w", "--watch", "--watch-only") for word in args)
        status = command == "rollout" and args[:1] == ["status"]
        if command in STREAMING or follows or watches:
            if not task_timeout:
                found.append(segment.strip())
        elif command in WAITING or status:
            if not task_timeout and not _has_timeout(args):
                found.append(segment.strip())
    return found


def violations(root: Path) -> tuple[int, list[str]]:
    """(how many tasks run kubectl, one line per unbounded call that can stream or block)."""
    files = task_files(root)
    variables = kubectl_variables(files)
    count = 0
    found = []
    for path in files:
        for task, block_timeout in _tasks(_load(path)):
            command = _command_text(task)
            if command is None:
                continue
            text, shell = command
            if not (re.search(r"\bkubectl\b", text) or any(name in text for name in variables)):
                continue
            count += 1
            for call in unbounded_calls(text, variables, block_timeout or "timeout" in task, shell):
                found.append(f"{path.relative_to(root)}: {task.get('name')}: {call[:120]}")
    return count, found


class KubectlTaskBoundsTest(unittest.TestCase):
    def test_every_streaming_or_blocking_kubectl_task_is_bounded(self) -> None:
        count, found = violations(ROOT)
        self.assertGreater(count, 0)
        self.assertEqual(found, [])

    def test_the_roles_publish_a_kubectl_command_variable(self) -> None:
        self.assertIn("github_runner_cluster_native_api_argv", kubectl_variables(task_files(ROOT)))

    def check(self, command: str, timeout: bool = False) -> list[str]:
        # A template building an argv list runs without a shell; the literal commands here stand for shell tasks.
        return unbounded_calls(command, frozenset({"example_api_argv"}), timeout, shell=not command.startswith("{{"))

    def test_flags_streaming_commands_without_a_task_timeout(self) -> None:
        for command in (
            "kubectl exec deploy/autoscaler -n platform -- /app/scripts/autoscaler.sh",
            "kubectl -n platform attach pod/x",
            "kubectl --kubeconfig /k port-forward svc/x 8080",
            "kubectl run x --image=busybox --rm -i",
            "kubectl logs -f deploy/x",
            "kubectl get pods --watch",
            'docker exec "$container" kubectl exec x -- true',
            "{{ example_api_argv + ['exec', 'x', '--', 'true'] }}",
            # kubectl's --request-timeout does not bound an open stream.
            "kubectl exec x --request-timeout=10s -- true",
        ):
            with self.subTest(command=command):
                self.assertEqual(len(self.check(command)), 1)
                self.assertEqual(self.check(command, timeout=True), [])

    def test_flags_waiting_commands_without_their_own_timeout(self) -> None:
        for command in (
            "kubectl wait --for=condition=Ready node/x",
            "kubectl rollout status deploy/x",
            "kubectl rollout status deploy/x --timeout=0s",
            "{{ example_api_argv + ['drain', node, '--ignore-daemonsets'] }}",
        ):
            with self.subTest(command=command):
                self.assertEqual(len(self.check(command)), 1)
                self.assertEqual(self.check(command, timeout=True), [])

    def test_accepts_waiting_commands_with_their_own_timeout_and_reads(self) -> None:
        for command in (
            "kubectl wait --for=condition=Ready --timeout=120s node/x",
            "kubectl rollout status deploy/x --timeout 5m",
            "{{ example_api_argv + ['drain', node, '--timeout=' ~ limit ~ 's'] }}",
            "{{ example_api_argv + ['drain', node,\n   '--timeout=' ~ limit ~ 's'] }}",
            "kubectl get nodes -o json",
            "kubectl logs deploy/x",
            'docker exec "$container" kubectl get lease x',
        ):
            with self.subTest(command=command):
                self.assertEqual(self.check(command), [])

    def test_a_block_timeout_bounds_its_tasks(self) -> None:
        tasks = [{"block": [{"ansible.builtin.command": "kubectl exec x -- true"}], "timeout": 5}, {"ansible.builtin.command": "kubectl exec y -- true"}]
        self.assertEqual([bounded for _, bounded in _tasks(tasks)], [True, False])


if __name__ == "__main__":
    unittest.main()
