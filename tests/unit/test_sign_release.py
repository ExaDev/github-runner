"""Tests for the release workflow's signing: nothing is signed but the archive that was built, and not by a key hosts do not trust."""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from release_signing_support import make_key, signers_line
from test_host_agent import agent

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "release" / "sign_release.py"
SIGNERS = REPO_ROOT / agent.RELEASE_SIGNERS
SECRET = "RELEASE_SIGNING_KEY"


class SignReleaseTest(unittest.TestCase):
    def setUp(self) -> None:
        # A copy of the files the script works from, so that the signers it checks against are the test's.
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root)
        for path in (SCRIPT, REPO_ROOT / "roles/github_runner_cluster/files/host_agent/agent.py"):
            copy = self.root / path.relative_to(REPO_ROOT)
            copy.parent.mkdir(parents=True)
            shutil.copy(path, copy)
        self.key = make_key(self.root, "trusted")
        self.signers = self.root / agent.RELEASE_SIGNERS
        self.signers.write_text(signers_line(self.key))
        self.archive = self.root / "archive" / "exadev-github_runner-1.3.0.tar.gz"
        self.archive.parent.mkdir()
        self.archive.write_bytes(b"a release")
        self.signature = self.archive.with_name(self.archive.name + ".sig")
        self.scratch = self.root / "scratch"
        self.scratch.mkdir()

    def run_script(self, secret: str | None, action: str = "sign", digest: str | None = None) -> subprocess.CompletedProcess[str]:
        environment = {name: value for name, value in os.environ.items() if name != SECRET} | {"TMPDIR": str(self.scratch)}
        if secret is not None:
            environment[SECRET] = secret
        return subprocess.run([sys.executable, str(self.root / "scripts/release/sign_release.py"), action, str(self.archive), *([digest or hashlib.sha256(self.archive.read_bytes()).hexdigest()] if action == "sign" else [])], env=environment, capture_output=True, text=True, check=False)

    def test_it_leaves_a_signature_a_host_accepts_and_no_copy_of_the_key(self) -> None:
        # GitHub's CLI strips a secret's last newline, without which OpenSSH cannot read a private key.
        for secret in (self.key.read_text(), self.key.read_text().strip()):
            with self.subTest(newline=secret.endswith("\n")):
                self.signature.unlink(missing_ok=True)
                result = self.run_script(secret)
                self.assertEqual(result.returncode, 0, result.stderr)
                agent.verify_release(self.archive.read_bytes(), self.signature.read_bytes(), self.signers)
                self.assertEqual(list(self.scratch.iterdir()), [])
                self.assertNotIn(secret.splitlines()[1], result.stdout + result.stderr)
                shutil.rmtree(self.scratch)
                self.scratch.mkdir()

    def test_it_fails_without_the_key(self) -> None:
        # An absent secret reaches the step as an empty value.
        for secret in (None, "", "\n"):
            with self.subTest(secret):
                result = self.run_script(secret)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(SECRET, result.stderr)
                self.assertFalse(self.signature.exists())

    def test_it_fails_with_a_key_hosts_do_not_trust(self) -> None:
        result = self.run_script(make_key(self.root, "other").read_text())
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("release_signers", result.stderr)

    def test_it_signs_only_the_archive_the_build_reported(self) -> None:
        # An artifact can be replaced by anything that holds the run's own token; the digest comes from the build job's output.
        result = self.run_script(self.key.read_text(), digest=hashlib.sha256(b"another build").hexdigest())
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("not the archive the build made", result.stderr)
        self.assertFalse(self.signature.exists())

    def test_verifying_needs_no_key_and_fails_unless_this_archive_is_signed(self) -> None:
        self.assertNotEqual(self.run_script(None, "verify").returncode, 0)
        self.assertEqual(self.run_script(self.key.read_text()).returncode, 0)
        result = self.run_script(None, "verify")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.archive.write_bytes(b"another build")
        result = self.run_script(None, "verify")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("release_signers", result.stderr)


class SignersTest(unittest.TestCase):
    def test_the_committed_signers_hold_a_release_key(self) -> None:
        # Without one every release fails at its signing step, so this fails first, on the pull request.
        lines = [line for line in SIGNERS.read_text().splitlines() if line.strip() and not line.startswith("#")]
        self.assertTrue(lines, f"{agent.RELEASE_SIGNERS} holds no public key; docs/releases.md says how a maintainer makes one")
        for line in lines:
            self.assertTrue(line.startswith(f'{agent.RELEASE_SIGNER} namespaces="{agent.RELEASE_NAMESPACE}" ssh-ed25519 '), "a signers line is not a release key's")


if __name__ == "__main__":
    unittest.main()
