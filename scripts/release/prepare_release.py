#!/usr/bin/env python3
"""Make this checkout that of a release: `prepare_release.py <version> <notes file>` puts the notes at the top of CHANGELOG.md and stamps the version (stamp_version.py).

The release workflow's build job runs it before it builds the archive, so that the archive holds what the release commit will: semantic-release's own changelog plugin and the same stamping write that commit. The version and the notes come from the plan job, which runs npm packages, so the version must be a release's and newer than the one here before anything is written.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
VERSION = re.compile(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)")


def parsed(version: str) -> tuple[int, ...]:
    match = VERSION.fullmatch(version)
    if match is None:
        raise SystemExit(f"{version!r} is not a release version")
    return tuple(int(part) for part in match.groups())


def main() -> None:
    if len(sys.argv) != 3:
        raise SystemExit(f"usage: {sys.argv[0]} <version> <notes file>")
    version, notes = sys.argv[1], Path(sys.argv[2]).read_text()
    current = re.search(r"^version: (.+)$", (REPO_ROOT / "galaxy.yml").read_text(), re.MULTILINE)
    if current is None:
        raise SystemExit("galaxy.yml names no version")
    if parsed(version) <= parsed(current.group(1)):
        raise SystemExit(f"{version} is not newer than {current.group(1)}, the last release of this branch")
    changelog = REPO_ROOT / "CHANGELOG.md"
    changelog.write_text(f"{notes.strip()}\n\n{changelog.read_text().strip()}\n")
    subprocess.run([sys.executable, str(REPO_ROOT / "scripts" / "release" / "stamp_version.py"), version], check=True)


if __name__ == "__main__":
    main()
