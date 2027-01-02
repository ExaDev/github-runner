#!/usr/bin/env python3
"""Fail unless hosts would accept a release's collection tarball, by the attestation beside it: `verify_release.py <tarball>`.

Called from .releaserc.json's @semantic-release/exec prepareCmd, before the release commit and tag are made. It checks with the host agent's own code, and the runner's gh.
"""

from __future__ import annotations

import importlib.util
import shutil
import sys
from pathlib import Path

AGENT = Path(__file__).resolve().parents[2] / "roles" / "github_runner_cluster" / "files" / "host_agent" / "agent.py"


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit(f"usage: {sys.argv[0]} <tarball>")
    tarball, gh = Path(sys.argv[1]), shutil.which("gh")
    if gh is None:
        raise SystemExit("gh is not installed")
    spec = importlib.util.spec_from_file_location("host_agent", AGENT)
    assert spec is not None and spec.loader is not None
    agent = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(agent)
    try:
        agent.verify_release(tarball.read_bytes(), tarball.with_name(tarball.name + agent.BUNDLE_SUFFIX).read_bytes(), gh)
    except agent.AgentError as error:
        raise SystemExit(f"hosts would refuse {tarball.name}: {error}") from error
    print(f"{tarball.name} carries an attestation hosts accept")


if __name__ == "__main__":
    main()
