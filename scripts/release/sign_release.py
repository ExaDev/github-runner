#!/usr/bin/env python3
"""Sign a release's collection tarball (`sign <tarball> <sha256>`), leaving the signature beside it as <tarball>.sig, or check the one there (`verify <tarball>`).

The release workflow signs in a job of its own, which is given the archive and nothing that built it, with the private key in the RELEASE_SIGNING_KEY environment variable, a secret of the repository's release environment (docs/releases.md). The SHA-256 is the one the build job reported of the archive it made. The publish job then verifies, which needs no key, before the release commit and tag are made. Both check with the host agent's own code against the signers file this release is built from, so a signature that hosts would refuse fails the release with nothing published.
"""

from __future__ import annotations

import hashlib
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


def verify(agent: ModuleType, tarball: Path, signature: bytes) -> None:
    """Exit with the reason unless hosts that trust this checkout's signers would accept signature for tarball."""
    try:
        agent.verify_release(tarball.read_bytes(), signature, REPO_ROOT / agent.RELEASE_SIGNERS)
    except agent.AgentError as error:
        raise SystemExit(f"hosts would refuse {tarball.name}, checked against {agent.RELEASE_SIGNERS}: {error}") from error


def sign(agent: ModuleType, tarball: Path) -> bytes:
    """Return the signature of tarball by the key in KEY_VARIABLE."""
    # An absent GitHub secret is an empty variable.
    key = os.environ.get(KEY_VARIABLE, "").strip()
    if not key:
        raise SystemExit(f"{KEY_VARIABLE} is not set, and a release is never published unsigned; docs/releases.md says how a maintainer makes the key")
    with tempfile.TemporaryDirectory() as scratch:
        key_file = Path(scratch) / "key"
        key_file.touch(mode=0o600)
        # OpenSSH cannot read a private key without its last newline, which `gh secret set` strips.
        key_file.write_text(key + "\n")
        signed = subprocess.run([agent.SSH_KEYGEN, "-q", "-Y", "sign", "-n", agent.RELEASE_NAMESPACE, "-f", str(key_file)], input=tarball.read_bytes(), capture_output=True, check=False)
    if signed.returncode != 0:
        raise SystemExit(f"ssh-keygen could not sign {tarball.name}: {signed.stderr.decode().strip()}")
    return signed.stdout


def main() -> None:
    if (sys.argv[1:2], len(sys.argv)) not in ((["sign"], 4), (["verify"], 3)):
        raise SystemExit(f"usage: {sys.argv[0]} sign <tarball> <sha256> | verify <tarball>")
    agent, tarball = load_agent(), Path(sys.argv[2])
    signature_file = tarball.with_name(tarball.name + agent.SIGNATURE_SUFFIX)
    if sys.argv[1] == "sign":
        # The archive comes from the job that built it, so nothing else that job may have put beside it is accepted, a link in the signature's place included.
        if tarball.is_symlink() or not tarball.is_file() or [path.name for path in tarball.parent.iterdir()] != [tarball.name]:
            raise SystemExit(f"{tarball.parent} must hold {tarball.name} and nothing but that")
        if hashlib.sha256(tarball.read_bytes()).hexdigest() != sys.argv[3]:
            raise SystemExit(f"{tarball.name} is not the archive the build made")
        signature = sign(agent, tarball)
        verify(agent, tarball, signature)
        signature_file.write_bytes(signature)
    elif signature_file.is_file():
        verify(agent, tarball, signature_file.read_bytes())
    else:
        raise SystemExit(f"{tarball.name} has no signature, so hosts would refuse it")
    print(f"{tarball.name} carries a signature hosts accept")


if __name__ == "__main__":
    main()
