"""A backreference in a regex_replace inside YAML is written with one backslash: Ansible keeps the backslashes of a template's string literals, so two of them put a literal backslash and digit in the result instead of the captured group."""

from __future__ import annotations

import re
import unittest
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[2]
DOUBLED = re.compile(r"\\\\\d")


class Loader(yaml.SafeLoader):
    """SafeLoader that reads Ansible's own tags, such as !unsafe, as plain values."""


Loader.add_multi_constructor("!", lambda loader, suffix, node: loader.construct_scalar(node) if isinstance(node, yaml.ScalarNode) else None)


def strings(value: Any) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from strings(item)


class RegexReplacementTest(unittest.TestCase):
    def test_no_yaml_template_doubles_a_backreference(self) -> None:
        offenders: list[str] = []
        for directory in ("roles", "playbooks"):
            for path in sorted((ROOT / directory).rglob("*.yml")):
                if "collections" in path.relative_to(ROOT).parts:
                    continue
                for document in yaml.load_all(path.read_text(), Loader):
                    offenders.extend(f"{path.relative_to(ROOT)}: {text.strip()[:120]}" for text in strings(document) if "regex_replace" in text and DOUBLED.search(text))
        self.assertEqual(offenders, [])


if __name__ == "__main__":
    unittest.main()
