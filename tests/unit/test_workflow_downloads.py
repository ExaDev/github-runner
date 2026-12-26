"""Guards how the workflows fetch scripts: a download fed straight to a shell through process substitution or a pipe can fail without failing its step, so the error surfaces later as a missing file."""

from __future__ import annotations

import re
import unittest
from pathlib import Path

WORKFLOWS = Path(__file__).resolve().parents[2] / ".github" / "workflows"
UNCHECKED = re.compile(r"<\(\s*(?:curl|wget)\b|\b(?:curl|wget)\b[^|\n]*\|\s*(?:ba)?sh\b")


class DownloadTest(unittest.TestCase):
    def test_no_workflow_runs_a_download_it_has_not_checked(self) -> None:
        found = [f"{path.name}: {line.strip()}" for path in sorted(WORKFLOWS.glob("*.yml")) for line in path.read_text().splitlines() if UNCHECKED.search(line)]
        self.assertEqual(found, [])


if __name__ == "__main__":
    unittest.main()
