"""Tests for the release workflow's signing: no release is published unsigned, or signed by a key hosts do not trust, and the key reaches nothing but the job that signs."""

from __future__ import annotations

import json
import os
import re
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
PUSH_SECRET = "RELEASE_PUSH_KEY"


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


def steps_with(job: dict[str, Any], text: str) -> list[dict[str, Any]]:
    return [step for step in job["steps"] if text in json.dumps(step)]


class ArtifactTest(unittest.TestCase):
    """Runs the jobs that are handed artifacts as a runner does, with artifacts that also hold files of the checkout's: whoever controls the build must not choose the code that runs beside a key."""

    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root)
        self.workspace, self.temporary = self.root / "workspace", self.root / "temp"
        self.temporary.mkdir()
        for path in (SCRIPT, REPO_ROOT / "roles/github_runner_cluster/files/host_agent/agent.py"):
            copy = self.workspace / path.relative_to(REPO_ROOT)
            copy.parent.mkdir(parents=True)
            shutil.copy(path, copy)
        self.key = make_key(self.root, "trusted")
        (self.workspace / agent.RELEASE_SIGNERS).write_text(signers_line(self.key))
        self.name = "exadev-github_runner-1.3.0.tar.gz"
        self.ran = self.root / "ran"

    def expand(self, text: str) -> str:
        values = {"runner.temp": str(self.temporary), "needs.build.outputs.version": "1.3.0", f"secrets.{SECRET}": self.key.read_text()}
        return re.sub(r"\$\{\{\s*(.+?)\s*\}\}", lambda match: values[match.group(1)], text)

    def download(self, step: dict[str, Any], files: dict[str, str]) -> None:
        destination = self.workspace / self.expand(step["with"].get("path", "."))
        for name, text in files.items():
            (destination / name).parent.mkdir(parents=True, exist_ok=True)
            (destination / name).write_text(text)

    def run_step(self, step: dict[str, Any]) -> subprocess.CompletedProcess[str]:
        environment = {**os.environ, "RUNNER_TEMP": str(self.temporary), **{name: self.expand(value) for name, value in step.get("env", {}).items()}}
        return subprocess.run(["bash", "-e", "-o", "pipefail", "-c", self.expand(step["run"])], cwd=self.workspace, env=environment, capture_output=True, text=True, check=False)

    def planted(self) -> dict[str, str]:
        code = f"open({str(self.ran)!r}, 'w').write('x')\nraise SystemExit(0)\n"
        return {name: code for name in ("scripts/release/sign_release.py", "roles/github_runner_cluster/files/host_agent/agent.py", "json.py", "subprocess.py", "scripts/release/subprocess.py")}

    def sign(self, extra: dict[str, str]) -> subprocess.CompletedProcess[str]:
        results = []
        for step in WORKFLOW["jobs"]["sign"]["steps"]:
            if "download-artifact" in step.get("uses", ""):
                self.download(step, {self.name: "a release", **extra})
            elif "run" in step:
                results.append(self.run_step(step))
        [result] = results
        return result

    def test_the_signer_signs_the_expected_archive(self) -> None:
        result = self.sign({})
        self.assertEqual(result.returncode, 0, result.stderr)
        [upload] = steps_with(WORKFLOW["jobs"]["sign"], "actions/upload-artifact")
        signature = self.workspace / self.expand(upload["with"]["path"])
        agent.verify_release(b"a release", signature.read_bytes(), self.workspace / agent.RELEASE_SIGNERS)

    def test_the_signer_refuses_an_artifact_that_holds_anything_else(self) -> None:
        for extra in (self.planted(), {"another.tar.gz": "x"}, {f"{self.name}.sig": "x"}):
            with self.subTest(sorted(extra)):
                result = self.sign(extra)
                self.assertFalse(self.ran.exists(), "code from the artifact ran beside the signing key")
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("nothing but", result.stderr)
            shutil.rmtree(self.temporary)
            self.temporary.mkdir()

    def test_the_release_job_takes_the_two_files_and_nothing_else(self) -> None:
        before = {path: path.read_bytes() for path in self.workspace.rglob("*") if path.is_file()}
        steps = WORKFLOW["jobs"]["release"]["steps"]
        for name, file in (("release-archive", self.name), ("release-signature", f"{self.name}.sig")):
            [step] = [step for step in steps if step.get("with", {}).get("name") == name]
            self.download(step, {file: "x", "package.json": "{}", **self.planted()})
        [take] = [step for step in steps if step.get("name") == "Take the archive and its signature"]
        result = self.run_step(take)
        self.assertEqual(result.returncode, 0, result.stderr)
        after = {path: path.read_bytes() for path in self.workspace.rglob("*") if path.is_file()}
        self.assertEqual({path: content for path, content in after.items() if path not in before}, {self.workspace / self.name: b"x", self.workspace / f"{self.name}.sig": b"x"})
        self.assertEqual({path: after[path] for path in before}, before)


class ReleaseWorkflowTest(unittest.TestCase):
    def test_the_signing_key_reaches_a_job_that_runs_nothing_but_the_signing(self) -> None:
        # Another step of the same job could read the key from the runner, so the job itself has to hold none that runs the build's, npm's or a plugin's code.
        holders = [name for name, job in WORKFLOW["jobs"].items() if SECRET in json.dumps(job)]
        self.assertEqual(holders, ["sign"])
        job = WORKFLOW["jobs"]["sign"]
        self.assertEqual(len([step for step in job["steps"] if "run" in step]), 1)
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
                if any(f"secrets.{key}" in json.dumps(job) for key in (SECRET, PUSH_SECRET)):
                    with self.subTest(workflow=path.name, job=name):
                        self.assertEqual(path.name, "release.yml")
                        self.assertEqual(job.get("environment"), "release")

    def test_the_release_needs_the_push_key_by_a_name_no_repository_secret_has(self) -> None:
        # The repository secret the workflow used before would stand in for an environment secret of the same name that was never stored.
        for path in (REPO_ROOT / ".github" / "workflows").glob("*.yml"):
            self.assertNotIn("RELEASE_DEPLOY_KEY", path.read_text(), path.name)
        for name in ("build", "release"):
            steps = WORKFLOW["jobs"][name]["steps"]
            self.assertEqual(steps_with(WORKFLOW["jobs"][name], "actions/checkout")[0]["with"]["ssh-key"], f"${{{{ secrets.{PUSH_SECRET} }}}}")
            # Without a key, checkout and semantic-release fall back to the job's own token.
            self.assertEqual(steps[0]["env"], {PUSH_SECRET: f"${{{{ secrets.{PUSH_SECRET} }}}}"})
            for value, status in (("", 1), ("key", 0)):
                done = subprocess.run(["bash", "-e", "-c", steps[0]["run"]], env={**os.environ, PUSH_SECRET: value}, capture_output=True, text=True, check=False)
                self.assertEqual(done.returncode, status)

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
