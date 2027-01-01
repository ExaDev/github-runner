"""Guard against doubled backslashes reaching Jinja from task YAML."""

from __future__ import annotations

import re
import unittest
from collections.abc import Iterator
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
# A Jinja string literal inside an expression that holds two consecutive backslashes.
DOUBLED = re.compile(r"\{\{(?:(?!\}\}).)*?'[^']*\\\\[^']*'", re.DOTALL)


def strings(value: object) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from strings(item)


class JinjaBackslashTest(unittest.TestCase):
    def test_no_regex_literal_keeps_a_doubled_backslash_after_yaml_parsing(self) -> None:
        # ansible-core passes the parsed scalar's backslashes to the filter as written, so a block scalar's '\\.' matches a literal backslash and the filter silently does nothing.
        offenders = [
            f"{path.relative_to(ROOT)}: {text.strip()}"
            for path in sorted(ROOT.glob("roles/*/tasks/**/*.yml"))
            for text in strings(yaml.safe_load(path.read_text()))
            if "regex" in text and DOUBLED.search(text)
        ]
        self.assertEqual(offenders, [])


if __name__ == "__main__":
    unittest.main()
