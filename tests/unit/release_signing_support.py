"""Throwaway release signing keys for the tests, made when they run, so no private key is ever committed."""

from __future__ import annotations

import subprocess
from pathlib import Path

from test_host_agent import agent

SSH_KEYGEN = "/usr/bin/ssh-keygen"


def make_key(directory: Path, name: str) -> Path:
    """Make an unencrypted ed25519 key pair in directory and return the private key's path; the public key is beside it, as .pub."""
    key = directory / name
    subprocess.run([SSH_KEYGEN, "-q", "-t", "ed25519", "-N", "", "-C", name, "-f", str(key)], check=True, stdin=subprocess.DEVNULL)
    return key


def signers_line(key: Path, principal: str | None = None) -> str:
    """Return the release_signers line that trusts key for releases, as docs/releases.md has a maintainer write it."""
    public = " ".join(key.with_name(key.name + ".pub").read_text().split()[:2])
    return f'{principal or agent.RELEASE_SIGNER} namespaces="{agent.RELEASE_NAMESPACE}" {public}\n'


def sign(content: bytes, key: Path, namespace: str | None = None) -> bytes:
    """Return key's detached signature of content."""
    return subprocess.run([SSH_KEYGEN, "-q", "-Y", "sign", "-n", namespace or agent.RELEASE_NAMESPACE, "-f", str(key)], input=content, capture_output=True, check=True).stdout
