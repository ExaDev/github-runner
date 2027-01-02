"""Tests for the release workflow: what is attested is the archive the build made and nothing else, by a job no other code runs in, before anything is published, and as hosts ask for it."""

from __future__ import annotations

import hashlib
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
from attestation_support import attest, make_gh
from test_host_agent import agent

REPO_ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = {path.name: yaml.safe_load(path.read_text()) for path in sorted((REPO_ROOT / ".github" / "workflows").glob("*.yml"))}
WORKFLOW = WORKFLOWS["release.yml"]
JOBS = WORKFLOW["jobs"]
PLUGINS = {plugin[0]: plugin[1] for plugin in json.loads((REPO_ROOT / ".releaserc.json").read_text())["plugins"]}
VERSION = "99.1.0"
ARCHIVE = f"exadev-github_runner-{VERSION}.tar.gz"


def steps_with(job: dict[str, Any], text: str) -> list[dict[str, Any]]:
    return [step for step in job["steps"] if text in json.dumps(step)]


class AttestationTest(unittest.TestCase):
    def test_only_the_attesting_job_can_have_an_identity_token(self) -> None:
        for name, workflow in WORKFLOWS.items():
            scopes = {"(the workflow)": workflow, **workflow["jobs"]}
            for job, given in scopes.items():
                permissions = given.get("permissions", {})
                self.assertNotIn(permissions, ("write-all", "read-all"), f"{name} {job}")
                if (name, job) != ("release.yml", "attest"):
                    self.assertFalse({"id-token", "attestations"} & set(permissions), f"{name} {job}")
        self.assertEqual(JOBS["attest"]["permissions"], {"id-token": "write", "attestations": "write"})

    def test_nothing_but_github_s_own_actions_runs_in_it_and_no_code_of_the_repository(self) -> None:
        job = JOBS["attest"]
        self.assertEqual([step["uses"].split("@")[0] for step in job["steps"] if "uses" in step], ["actions/download-artifact", "actions/attest", "actions/upload-artifact"])
        self.assertEqual([step["run"].split()[0] for step in job["steps"] if "run" in step], ["test", "cp"])
        for step in job["steps"]:
            self.assertNotRegex(step.get("run", ""), r"python|node|npm|npx|curl|scripts/|\./|;|&&")
        self.assertEqual(job["runs-on"], "ubuntu-latest")
        for setting in ("env", "defaults", "container", "services", "uses", "environment"):
            self.assertNotIn(setting, job)
        self.assertNotIn("secrets.", json.dumps(job))

    def test_every_job_that_takes_the_deploy_key_is_in_the_environment_that_holds_it(self) -> None:
        # Outside it the secret is empty, and the checkout falls back to a token that cannot push past the branch rules.
        takers = [(name, job, given.get("environment")) for name, workflow in WORKFLOWS.items() for job, given in workflow["jobs"].items() if "secrets.RELEASE_DEPLOY_KEY" in json.dumps(given)]
        self.assertEqual(takers, [("release.yml", "release", "release")])

    def test_the_archive_is_built_then_attested_then_released(self) -> None:
        self.assertEqual({name: JOBS[name]["needs"] for name in ("build", "attest", "release")}, {"build": ["plan"], "attest": ["plan", "build"], "release": ["plan", "attest"]})
        for name in ("build", "attest", "release"):
            self.assertEqual(JOBS[name]["if"], "needs.plan.outputs.version != ''")
        # The build runs no npm package, so what is attested is this repository's own doing.
        self.assertNotRegex(json.dumps(JOBS["build"]), r"setup-node|npm|npx|node ")
        for name in ("plan", "build"):
            self.assertEqual(JOBS[name]["permissions"], {"contents": "read"})
            self.assertNotIn("secrets.", json.dumps(JOBS[name]))

    def test_nothing_is_tagged_or_published_before_the_attestation_is_verified(self) -> None:
        # semantic-release tags and publishes only once every prepare command has succeeded; this one must not build, which would replace what was attested.
        self.assertEqual(
            PLUGINS["@semantic-release/exec"]["prepareCmd"].split(" && "),
            ["python3 scripts/release/stamp_version.py ${nextRelease.version}", "python3 scripts/release/verify_release.py exadev-github_runner-${nextRelease.version}.tar.gz"],
        )

    def test_planning_loads_no_plugin_that_wants_a_credential(self) -> None:
        # Even a dry run has every plugin it loads check that it could publish, and the plan job holds nothing to publish with.
        [planning] = re.findall(r"^const planning = (\[.*\]);$", (REPO_ROOT / "scripts" / "release" / "plan_release.mjs").read_text(), re.MULTILINE)
        self.assertEqual(json.loads(planning), ["@semantic-release/commit-analyzer", "@semantic-release/release-notes-generator"])
        self.assertLessEqual(set(json.loads(planning)), set(PLUGINS))

    def test_the_bundle_is_a_release_asset_under_the_name_hosts_ask_for(self) -> None:
        self.assertIn(f"exadev-github_runner-*.tar.gz{agent.BUNDLE_SUFFIX}", [asset["path"] for asset in PLUGINS["@semantic-release/github"]["assets"]])

    def test_hosts_ask_for_the_branch_this_line_is_released_from(self) -> None:
        # YAML reads the key `on` as true.
        self.assertEqual([f"refs/heads/{branch}" for branch in WORKFLOW[True]["push"]["branches"]], [agent.RELEASE_REF])


class StepsTest(unittest.TestCase):
    """The attesting and releasing jobs' own steps, run as a runner runs them, with artifacts that may also hold files of the checkout's."""

    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root)
        self.temporary, self.workspace = self.root / "temp", self.root / "workspace"
        self.workspace.mkdir()

    def run_step(self, job: str, name: str, artifacts: dict[str, dict[str, str]], sha256: str = "") -> subprocess.CompletedProcess[str]:
        shutil.rmtree(self.temporary, ignore_errors=True)
        values = {"runner.temp": str(self.temporary), "needs.plan.outputs.version": VERSION, "needs.build.outputs.sha256": sha256}

        def expand(text: str) -> str:
            return re.sub(r"\$\{\{\s*(.+?)\s*\}\}", lambda match: values[match.group(1)], text)

        for step in steps_with(JOBS[job], "actions/download-artifact"):
            for file, text in artifacts[step["with"]["name"]].items():
                path = self.workspace / expand(step["with"]["path"]) / file
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text)
        [step] = [step for step in JOBS[job]["steps"] if step.get("name") == name]
        environment = {**os.environ, "RUNNER_TEMP": str(self.temporary), **{key: expand(value) for key, value in step["env"].items()}}
        return subprocess.run(["bash", "-e", "-o", "pipefail", "-c", step["run"]], cwd=self.workspace, env=environment, capture_output=True, text=True, check=False)

    def test_only_the_archive_the_build_reported_is_attested(self) -> None:
        good = hashlib.sha256(b"a release").hexdigest()
        for files, sha256, passes in (({ARCHIVE: "a release"}, good, True), ({ARCHIVE: "another"}, good, False), ({ARCHIVE: "a release"}, "", False), ({"another.tar.gz": "a release"}, good, False)):
            with self.subTest(files=files, sha256=sha256):
                done = self.run_step("attest", "Check the archive is the one that was built", {"release-archive": files}, sha256)
                self.assertEqual(done.returncode == 0, passes, done.stderr)
        [attesting] = steps_with(JOBS["attest"], "actions/attest@")
        self.assertEqual(attesting["with"], {"subject-path": "${{ runner.temp }}/release-archive/exadev-github_runner-${{ needs.plan.outputs.version }}.tar.gz"})

    def test_the_release_job_takes_the_two_files_and_nothing_else(self) -> None:
        planted = {"package.json": "{}", "scripts/release/verify_release.py": "x"}
        done = self.run_step("release", "Take the archive and its attestation", {"release-archive": {ARCHIVE: "a", **planted}, "release-attestation": {f"{ARCHIVE}{agent.BUNDLE_SUFFIX}": "b", **planted}})
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual({path.name: path.read_text() for path in self.workspace.rglob("*")}, {ARCHIVE: "a", f"{ARCHIVE}{agent.BUNDLE_SUFFIX}": "b"})


class ScriptsTest(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root)

    def verify(self, bundle: bytes | None) -> subprocess.CompletedProcess[str]:
        make_gh(self.root)
        archive = self.root / ARCHIVE
        archive.write_bytes(b"a release")
        kept = archive.with_name(archive.name + agent.BUNDLE_SUFFIX)
        kept.unlink(missing_ok=True)
        if bundle is not None:
            kept.write_bytes(bundle)
        environment = {**os.environ, "PATH": f"{self.root}{os.pathsep}{os.environ['PATH']}"}
        return subprocess.run([sys.executable, str(REPO_ROOT / "scripts" / "release" / "verify_release.py"), str(archive)], env=environment, capture_output=True, text=True, check=False)

    def test_a_release_hosts_would_refuse_fails(self) -> None:
        self.assertEqual(self.verify(attest(b"a release")).returncode, 0)
        for bundle in (attest(b"another"), attest(b"a release", ref="refs/heads/feature"), None):
            self.assertNotEqual(self.verify(bundle).returncode, 0)

    def test_only_a_newer_release_version_is_prepared(self) -> None:
        for name in ("CHANGELOG.md", "galaxy.yml", "scripts/release/prepare_release.py", "scripts/release/stamp_version.py", "roles/github_runner_arc/defaults/main.yml", "roles/github_runner_cluster/defaults/main.yml"):
            (self.root / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(REPO_ROOT / name, self.root / name)
        notes = self.root / "notes.md"
        notes.write_text("## notes $(x)\n")
        before = (self.root / "galaxy.yml").read_text(), (self.root / "CHANGELOG.md").read_text()

        def prepare(version: str) -> int:
            return subprocess.run([sys.executable, str(self.root / "scripts/release/prepare_release.py"), version, str(notes)], capture_output=True, text=True, check=False).returncode

        for version in ("99.1", "v99.1.0", "99.1.0-rc.1", "0.0.1", "99.1.0\nx: y", ""):
            with self.subTest(version):
                self.assertNotEqual(prepare(version), 0)
                self.assertEqual(((self.root / "galaxy.yml").read_text(), (self.root / "CHANGELOG.md").read_text()), before)
        self.assertEqual(prepare(VERSION), 0)
        self.assertIn(f"\nversion: {VERSION}\n", (self.root / "galaxy.yml").read_text())
        self.assertEqual((self.root / "CHANGELOG.md").read_text(), "## notes $(x)\n\n" + before[1].strip() + "\n")


if __name__ == "__main__":
    unittest.main()
