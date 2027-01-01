#!/usr/bin/env python3
"""Sign a release's collection tarball, leaving the signature beside it as <tarball>.sig, for the host agents that verify it before they install the release.

Called from .releaserc.json's @semantic-release/exec prepareCmd with the tarball as the only argument, after the build and before anything is published, so a failure here publishes nothing. The private key is the RELEASE_SIGNING_KEY environment variable, a secret of the repository's release environment (docs/releases.md). The signature is then verified by the agent's own code against the signers file this release is built from, so a key that hosts would refuse fails the release.
"""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from types import ModuleType

REPO_ROOT = Path(__file__).resolve().parents[2]
AGENT = REPO_ROOT / "roles" / "github_runner_cluster" / "files" / "host_agent" / "agent.py"
KEY_VARIABLE = "RELEASE_SIGNING_KEY"


def load_agent() -> ModuleType:
    spec = importlib.util.spec_from_file_location("host_agent", AGENT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit(f"usage: {sys.argv[0]} <tarball>")
    tarball = Path(sys.argv[1])
    # An absent GitHub secret is an empty variable.
    key = os.environ.get(KEY_VARIABLE, "").strip()
    if not key:
        raise SystemExit(f"{KEY_VARIABLE} is not set, and a release is never published unsigned; docs/releases.md says how a maintainer makes the key")
    agent = load_agent()
    archive = tarball.read_bytes()
    with tempfile.TemporaryDirectory() as scratch:
        key_file = Path(scratch) / "key"
        key_file.touch(mode=0o600)
        # OpenSSH cannot read a private key without its last newline, which `gh secret set` strips.
        key_file.write_text(key + "\n")
        signed = subprocess.run([agent.SSH_KEYGEN, "-q", "-Y", "sign", "-n", agent.RELEASE_NAMESPACE, "-f", str(key_file)], input=archive, capture_output=True, check=False)
    if signed.returncode != 0:
        raise SystemExit(f"ssh-keygen could not sign {tarball.name}: {signed.stderr.decode().strip()}")
    try:
        agent.verify_release(archive, signed.stdout, REPO_ROOT / agent.RELEASE_SIGNERS)
    except agent.AgentError as error:
        raise SystemExit(f"hosts would refuse {tarball.name}, signed with {KEY_VARIABLE} and checked against {agent.RELEASE_SIGNERS}: {error}") from error
    tarball.with_name(tarball.name + agent.SIGNATURE_SUFFIX).write_bytes(signed.stdout)
    print(f"Signed {tarball.name}")


if __name__ == "__main__":
    main()
