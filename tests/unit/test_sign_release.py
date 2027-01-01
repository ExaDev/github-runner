"""Tests for the release workflow's signing: no release is published unsigned, or signed by a key hosts do not trust, and the key reaches nothing but the job that signs."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

import yaml
from release_signing_support import make_key, signers_line
from test_host_agent import agent

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "release" / "sign_release.py"
SIGNERS = REPO_ROOT / agent.RELEASE_SIGNERS
WORKFLOW = yaml.safe_load((REPO_ROOT / ".github" / "workflows" / "release.yml").read_text())
PLUGINS = {plugin[0]: plugin[1] for plugin in json.loads((REPO_ROOT / ".releaserc.json").read_text())["plugins"]}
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
        self.archive = self.root / "exadev-github_runner-1.3.0.tar.gz"
        self.archive.write_bytes(b"a release")
        self.signature = self.archive.with_name(self.archive.name + ".sig")
        self.scratch = self.root / "scratch"
        self.scratch.mkdir()

    def run_script(self, secret: str | None, action: str = "sign") -> subprocess.CompletedProcess[str]:
        environment = {name: value for name, value in os.environ.items() if name != SECRET} | {"TMPDIR": str(self.scratch)}
        if secret is not None:
            environment[SECRET] = secret
        return subprocess.run([sys.executable, str(self.root / "scripts/release/sign_release.py"), action, str(self.archive)], env=environment, capture_output=True, text=True, check=False)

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

    def test_verifying_needs_no_key_and_fails_unless_this_archive_is_signed(self) -> None:
        self.assertNotEqual(self.run_script(None, "verify").returncode, 0)
        self.assertEqual(self.run_script(self.key.read_text()).returncode, 0)
        result = self.run_script(None, "verify")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.archive.write_bytes(b"another build")
        result = self.run_script(None, "verify")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("release_signers", result.stderr)

    def test_it_replaces_an_earlier_signature(self) -> None:
        self.signature.write_text("stale")
        result = self.run_script(self.key.read_text())
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotEqual(self.signature.read_text(), "stale")


def steps_with(job: dict[str, Any], text: str) -> list[dict[str, Any]]:
    return [step for step in job["steps"] if text in json.dumps(step)]


class ReleaseWorkflowTest(unittest.TestCase):
    def test_the_signing_key_reaches_a_job_that_runs_nothing_but_the_signing(self) -> None:
        # Another step of the same job could read the key from the runner, so the job itself has to hold none that runs the build's, npm's or a plugin's code.
        holders = [name for name, job in WORKFLOW["jobs"].items() if SECRET in json.dumps(job)]
        self.assertEqual(holders, ["sign"])
        job = WORKFLOW["jobs"]["sign"]
        self.assertEqual([step["run"] for step in job["steps"] if "run" in step], ['python3 scripts/release/sign_release.py sign "exadev-github_runner-${VERSION}.tar.gz"'])
        used = [step["uses"].split("@")[0] for step in job["steps"] if "uses" in step]
        self.assertEqual(used, ["actions/checkout", "actions/download-artifact", "actions/upload-artifact"])
        self.assertEqual(steps_with(job, SECRET), [step for step in job["steps"] if "run" in step])
        self.assertEqual(job["permissions"], {"contents": "read"})
        self.assertIs(steps_with(job, "actions/checkout")[0]["with"]["persist-credentials"], False)
        for setting in ("env", "defaults", "container", "services"):
            self.assertNotIn(setting, job)
        self.assertNotIn("env", WORKFLOW)

    def test_no_workflow_takes_a_release_key_outside_the_release_environment(self) -> None:
        for path in sorted((REPO_ROOT / ".github" / "workflows").glob("*.yml")):
            text = path.read_text()
            # Forms that hand over every secret at once, or one whose name is worked out.
            self.assertNotRegex(text, r"toJSON\(\s*secrets|secrets\[|secrets:\s*inherit", path.name)
            for name, job in yaml.safe_load(text)["jobs"].items():
                if any(f"secrets.{key}" in json.dumps(job) for key in (SECRET, "RELEASE_DEPLOY_KEY")):
                    with self.subTest(workflow=path.name, job=name):
                        self.assertEqual(path.name, "release.yml")
                        self.assertEqual(job.get("environment"), "release")

    def test_the_archive_is_built_then_signed_then_released(self) -> None:
        jobs = WORKFLOW["jobs"]
        self.assertEqual(jobs["sign"]["needs"], ["build"])
        self.assertEqual(jobs["release"]["needs"], ["build", "sign"])
        self.assertEqual([step["with"]["name"] for step in steps_with(jobs["release"], "actions/download-artifact")], ["release-archive", "release-signature"])
        for name in ("sign", "release"):
            self.assertEqual(jobs[name]["if"], "needs.build.outputs.version != ''")

    def test_nothing_is_tagged_or_published_before_the_signature_is_verified(self) -> None:
        # semantic-release tags and publishes only once every prepare command has succeeded; this one must not build, which would replace what was signed.
        steps = PLUGINS["@semantic-release/exec"]["prepareCmd"].split(" && ")
        self.assertEqual(steps, ["python3 scripts/release/stamp_version.py ${nextRelease.version}", "python3 scripts/release/sign_release.py verify exadev-github_runner-${nextRelease.version}.tar.gz"])

    def test_the_signature_is_a_release_asset(self) -> None:
        self.assertIn("exadev-github_runner-*.tar.gz.sig", [asset["path"] for asset in PLUGINS["@semantic-release/github"]["assets"]])

    def test_the_committed_signers_hold_a_release_key(self) -> None:
        # Without one every release fails at its signing step, so this fails first, on the pull request.
        lines = [line for line in SIGNERS.read_text().splitlines() if line.strip() and not line.startswith("#")]
        self.assertTrue(lines, f"{agent.RELEASE_SIGNERS} holds no public key; docs/releases.md says how a maintainer makes one")
        for line in lines:
            self.assertTrue(line.startswith(f'{agent.RELEASE_SIGNER} namespaces="{agent.RELEASE_NAMESPACE}" ssh-ed25519 '), "a signers line is not a release key's")


if __name__ == "__main__":
    unittest.main()
