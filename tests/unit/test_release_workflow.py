"""Tests for the release workflow: which jobs hold a key and what runs beside it, and the steps that plan, build, sign and publish, run as a runner runs them against a repository of their own."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import textwrap
import unittest
from pathlib import Path
from typing import Any

import yaml
from release_signing_support import make_key, sign, signers_line
from test_host_agent import agent

REPO_ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = {path.name: path.read_text() for path in sorted((REPO_ROOT / ".github" / "workflows").glob("*.yml"))}
WORKFLOW = yaml.safe_load(WORKFLOWS["release.yml"])
JOBS = WORKFLOW["jobs"]
SIGNING, PUSH = "RELEASE_SIGNING_KEY", "RELEASE_PUSH_KEY"
# What a job that holds a key may use: GitHub's own actions, and of them only those that move files.
MOVERS = {"actions/checkout", "actions/download-artifact", "actions/upload-artifact"}
# Code this repository does not hold, or a way to fetch some.
FOREIGN = re.compile(r"\b(npm|npx|node|yarn|pnpm|pip3?|pipx|uvx?|ansible[a-z-]*|docker|helm|apt(-get)?|curl|wget)\b")
RELEASED_FILES = ["CHANGELOG.md", "galaxy.yml", "roles/github_runner_arc/defaults/main.yml", "roles/github_runner_cluster/defaults/main.yml"]
VERSION = "99.1.0"
NOTES = "## [99.1.0](https://example.com) (2027-01-01)\n\n### Features\n\n* something; $(touch ran) `touch ran`\n"


def steps_with(job: dict[str, Any], text: str) -> list[dict[str, Any]]:
    return [step for step in job["steps"] if text in json.dumps(step)]


def holders(secret: str) -> list[str]:
    return [name for name, job in JOBS.items() if secret in json.dumps(job)]


class KeysTest(unittest.TestCase):
    def test_each_key_is_read_by_one_step_of_one_job(self) -> None:
        for secret, job in ((SIGNING, "sign"), (PUSH, "publish")):
            with self.subTest(secret):
                self.assertEqual(holders(secret), [job])
                [step] = steps_with(JOBS[job], secret)
                self.assertIn("run", step)
                self.assertEqual(step["env"][secret], f"${{{{ secrets.{secret} }}}}")
                self.assertEqual(json.dumps(JOBS[job]).count(f"secrets.{secret}"), 1)
        self.assertNotIn("env", WORKFLOW)

    def test_nothing_this_repository_does_not_hold_runs_in_a_job_with_a_key(self) -> None:
        # Another step of the job could read the key from the runner, or leave something behind that does, so the whole job is held to this and not only the step.
        for name in ("sign", "publish"):
            job = JOBS[name]
            with self.subTest(name):
                self.assertEqual(job["environment"], "release")
                self.assertLessEqual({step["uses"].split("@")[0] for step in job["steps"] if "uses" in step}, MOVERS)
                for setting in ("env", "defaults", "container", "services", "uses"):
                    self.assertNotIn(setting, job)
                for step in job["steps"]:
                    self.assertNotRegex(step.get("run", ""), FOREIGN)
        for script in ("publish_release.sh", "prepare_release.py", "stamp_version.py", "sign_release.py"):
            code = "\n".join(line for line in (REPO_ROOT / "scripts" / "release" / script).read_text().splitlines() if not line.lstrip().startswith("#"))
            self.assertNotRegex(re.sub(r'""".*?"""', "", code, flags=re.DOTALL), FOREIGN, script)

    def test_every_job_that_runs_such_code_has_no_key_and_cannot_write_the_repository(self) -> None:
        foreign = [name for name, job in JOBS.items() if any(FOREIGN.search(step.get("run", "")) or step.get("uses", "actions/checkout").split("@")[0] not in MOVERS for step in job["steps"])]
        self.assertLessEqual({"plan", "build", "announce", "build-images"}, set(foreign))
        for name in foreign:
            job = JOBS[name]
            with self.subTest(name):
                self.assertNotIn("environment", job)
                self.assertNotEqual(job["permissions"].get("contents"), "write")
                self.assertLessEqual(set(re.findall(r"secrets\.(\w+)", json.dumps(job))), {"GITHUB_TOKEN", "GALAXY_API_KEY"})

    def test_no_checkout_leaves_a_credential_behind(self) -> None:
        for name, job in JOBS.items():
            for step in steps_with(job, "actions/checkout"):
                with self.subTest(name):
                    self.assertIs(step["with"]["persist-credentials"], False)
                    self.assertFalse({"ssh-key", "token"} & set(step["with"]))

    def test_no_other_workflow_takes_a_release_key_or_the_old_one(self) -> None:
        for name, text in WORKFLOWS.items():
            # Forms that hand over every secret at once, or one whose name is worked out.
            self.assertNotRegex(text, r"toJSON\(\s*secrets|secrets\[|secrets:\s*inherit", name)
            self.assertNotIn("RELEASE_DEPLOY_KEY", text, name)
            if name != "release.yml":
                self.assertNotRegex(text, f"{SIGNING}|{PUSH}|environment: release", name)

    def test_nothing_is_published_but_what_was_planned_built_and_signed(self) -> None:
        self.assertEqual({name: JOBS[name]["needs"] for name in ("build", "sign", "publish")}, {"build": ["plan"], "sign": ["plan", "build"], "publish": ["plan", "sign"]})
        for name in ("build", "sign", "publish"):
            self.assertEqual(JOBS[name]["if"], "needs.plan.outputs.version != ''")
        for name in ("announce", "galaxy", "build-images"):
            self.assertIn("publish", JOBS[name]["needs"])
            self.assertEqual(JOBS[name]["if"], "needs.publish.outputs.published == 'true'")
        plugins = json.loads((REPO_ROOT / ".releaserc.json").read_text())["plugins"]
        self.assertEqual([plugin[0] for plugin in plugins], ["@semantic-release/commit-analyzer", "@semantic-release/release-notes-generator"])


class Runner(unittest.TestCase):
    """A repository with a remote of its own, and the workflow's jobs run on it one step at a time."""

    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.root)
        self.remote, seed = self.root / "remote.git", self.root / "seed"
        self.home = self.root / "home"
        self.home.mkdir()
        self.environment = {name: value for name, value in os.environ.items() if not name.startswith(("GIT_", "GITHUB_", "GH_"))} | {"HOME": str(self.home), "GIT_CONFIG_GLOBAL": str(self.home / ".gitconfig"), "GIT_CONFIG_NOSYSTEM": "1"}
        (self.home / ".gitconfig").write_text(f'[init]\n\tdefaultBranch = main\n[user]\n\tname = t\n\temail = t@example.com\n[url "{self.remote.as_uri()}"]\n\tinsteadOf = git@github.com:ExaDev/github-runner.git\n')
        self.git("init", "--quiet", "--bare", str(self.remote), cwd=self.root)
        self.git("init", "--quiet", str(seed), cwd=self.root)
        for name in [*RELEASED_FILES, "roles/github_runner_cluster/files/host_agent/agent.py", *(f"scripts/release/{path.name}" for path in (REPO_ROOT / "scripts" / "release").iterdir() if path.is_file())]:
            (seed / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(REPO_ROOT / name, seed / name)
        self.key = make_key(self.root, "trusted")
        (seed / agent.RELEASE_SIGNERS).write_text(signers_line(self.key))
        self.git("add", ".", cwd=seed)
        self.git("commit", "--quiet", "--message", "feat: something", cwd=seed)
        self.git("push", "--quiet", str(self.remote), "main", cwd=seed)
        self.sha = self.git("rev-parse", "HEAD", cwd=seed)
        self.seed = seed
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.archive = f"exadev-github_runner-{VERSION}.tar.gz"
        self.releases = self.root / "releases.json"
        self.releases.write_text("{}")
        # Keeps the releases in a file, with the contents of their assets, and fails when told to.
        gh = self.bin / "gh"
        gh.write_text(
            textwrap.dedent(
                """\
                #!/usr/bin/env python3
                import json, os, pathlib, sys
                path, args = pathlib.Path(os.environ["RELEASES"]), sys.argv[1:]
                kept = json.loads(path.read_text())
                if args[:2] == ["api", "meta"]:
                    print("github.com ssh-ed25519 AAAA")
                elif args[:1] == ["api"] and args[1].startswith("repos/ExaDev/github-runner/releases?"):
                    import hashlib
                    print(json.dumps([{"id": tag, "tag_name": tag, "draft": r["draft"], "assets": [{"name": n, "state": "uploaded", "digest": "sha256:" + hashlib.sha256(t.encode()).hexdigest()} for n, t in r["assets"].items()]} for tag, r in kept.items()]))
                elif args[:3] == ["api", "--method", "DELETE"]:
                    del kept[args[3].removeprefix("repos/ExaDev/github-runner/releases/")]
                    path.write_text(json.dumps(kept))
                elif args[:2] == ["release", "create"]:
                    value = lambda name: args[args.index(name) + 1]
                    if args[2] in kept:
                        sys.exit("gh: a release with the same tag name already exists")
                    files = {pathlib.Path(a.split("#")[0]).name: pathlib.Path(a.split("#")[0]).read_text(errors="replace") for a in args if ".tar.gz" in a}
                    # Cut off while it uploads, gh leaves the draft it uploads to.
                    cut = bool(os.environ.get("GH_FAILS"))
                    kept[args[2]] = {"title": value("--title"), "notes": pathlib.Path(value("--notes-file")).read_text(), "latest": next(a for a in args if a.startswith("--latest")), "verify_tag": "--verify-tag" in args, "draft": cut, "assets": dict(list(files.items())[:1]) if cut else files}
                    path.write_text(json.dumps(kept))
                    if cut:
                        sys.exit("gh: HTTP 502")
                else:
                    sys.exit(f"stand-in gh: unexpected {args}")
                """
            )
        )
        gh.chmod(0o755)

    def git(self, *arguments: str, cwd: Path | None = None) -> str:
        done = subprocess.run(["git", *arguments], cwd=cwd or self.remote, env=self.environment, capture_output=True, text=True, check=False)
        self.assertEqual(done.returncode, 0, done.stderr)
        return done.stdout.strip()

    def run_job(self, name: str, artifacts: dict[str, dict[str, str]], outputs: dict[str, str] | None = None, branch: str = "main", **environment: str) -> tuple[subprocess.CompletedProcess[str] | None, dict[str, str], Path]:
        """Run a job's steps in a checkout of the commit, and return the step that failed (None when none did), the steps' outputs and the runner's temporary directory. Checkouts and artifacts are stood in for; a `uses` step of any other kind is passed over."""
        work, temporary = Path(tempfile.mkdtemp(dir=self.root)), Path(tempfile.mkdtemp(dir=self.root))
        self.git("clone", "--quiet", self.remote.as_uri(), str(work), cwd=self.root)
        self.git("checkout", "--quiet", "-B", branch, self.sha, cwd=work)
        self.work = work
        given = {"runner.temp": str(temporary), "github.token": "t", "secrets.GITHUB_TOKEN": "t", "needs.plan.outputs.version": VERSION, f"secrets.{SIGNING}": self.key.read_text(), f"secrets.{PUSH}": "push-key", **(outputs or {})}
        found: dict[str, str] = {}

        def expand(text: str) -> str:
            return re.sub(r"\$\{\{\s*(.+?)\s*\}\}", lambda match: {**given, **found}[match.group(1)], text)

        for index, step in enumerate(JOBS[name]["steps"]):
            if "if" in step:
                left, operator, right = step["if"].split()
                if (found.get(left, "") == right.strip("'")) != (operator == "=="):
                    continue
            if "download-artifact" in step.get("uses", ""):
                destination = Path(expand(step["with"]["path"]))
                for file, text in artifacts.get(step["with"]["name"], {}).items():
                    (destination / file).parent.mkdir(parents=True, exist_ok=True)
                    (destination / file).write_text(text)
            if "run" not in step:
                continue
            output = temporary / f"output-{index}"
            output.touch()
            variables = {
                **self.environment, "PATH": f"{self.bin}{os.pathsep}{os.environ['PATH']}", "RUNNER_TEMP": str(temporary), "GITHUB_OUTPUT": str(output), "GITHUB_SHA": self.sha, "GITHUB_REF_NAME": branch, "GITHUB_REPOSITORY": "ExaDev/github-runner", "RELEASES": str(self.releases),
                **{key: expand(value) for key, value in step.get("env", {}).items()}, **environment,
            }
            done = subprocess.run(["bash", "-e", "-o", "pipefail", "-c", expand(step["run"])], cwd=work, env=variables, capture_output=True, text=True, check=False)
            if done.returncode != 0:
                return done, found, temporary
            found |= {f"steps.{step.get('id')}.outputs.{key}": value for key, value in (line.split("=", 1) for line in output.read_text().splitlines())}
        return None, found, temporary


PLANTED = {name: "raise SystemExit(0)\n" for name in ("scripts/release/sign_release.py", "scripts/release/publish_release.sh", "scripts/release/prepare_release.py", "roles/github_runner_cluster/files/host_agent/agent.py", "json.py", "subprocess.py")}


class SignJobTest(Runner):
    def sign(self, extra: dict[str, str], digest: str | None = None) -> tuple[subprocess.CompletedProcess[str] | None, Path]:
        failed, _, temporary = self.run_job("sign", {"release-archive": {self.archive: "a release", **extra}}, {"needs.build.outputs.sha256": digest or hashlib.sha256(b"a release").hexdigest()})
        return failed, temporary

    def test_it_signs_the_archive_that_was_built(self) -> None:
        failed, temporary = self.sign({})
        self.assertIsNone(failed, failed and failed.stderr)
        [upload] = steps_with(JOBS["sign"], "actions/upload-artifact")
        signature = Path(upload["with"]["path"].replace("${{ runner.temp }}", str(temporary)).replace("${{ needs.plan.outputs.version }}", VERSION))
        agent.verify_release(b"a release", signature.read_bytes(), self.seed / agent.RELEASE_SIGNERS)

    def test_it_refuses_an_artifact_that_is_anything_else(self) -> None:
        for extra, digest, reason in ((PLANTED, None, "nothing but"), ({"another.tar.gz": "x"}, None, "nothing but"), ({f"{self.archive}.sig": "x"}, None, "nothing but"), ({}, "0" * 64, "not the archive the build made")):
            with self.subTest(sorted(extra), digest=digest):
                failed, _ = self.sign(extra, digest)
                assert failed is not None
                self.assertIn(reason, failed.stderr)


class PublishJobTest(Runner):
    def publish(self, branch: str = "main", signature: bytes | None = None, extra: dict[str, str] | None = None, **environment: str) -> tuple[subprocess.CompletedProcess[str] | None, str]:
        signed = (sign(b"a release", self.key) if signature is None else signature).decode()
        failed, outputs, _ = self.run_job(
            "publish", {"release-plan": {"notes.md": NOTES, **(extra or {})}, "release-archive": {self.archive: "a release", **(extra or {})}, "release-signature": {f"{self.archive}.sig": signed, **(extra or {})}}, branch=branch, **environment
        )
        return failed, outputs.get("steps.commit.outputs.published", "")

    def refs(self) -> str:
        return self.git("for-each-ref", "--format=%(refname) %(objectname)")

    def test_it_commits_tags_and_releases_what_was_signed(self) -> None:
        failed, published = self.publish(extra=PLANTED)
        self.assertIsNone(failed, failed and failed.stderr)
        self.assertEqual(published, "true")
        self.assertEqual(self.git("rev-parse", "main^"), self.sha)
        self.assertEqual(self.git("rev-parse", f"v{VERSION}"), self.git("rev-parse", "main"))
        self.assertEqual(self.git("log", "-1", "--format=%an <%ae>|%s", "main"), f"semantic-release-bot <semantic-release-bot@martynus.net>|chore(release): {VERSION} [skip ci]")
        self.assertEqual(self.git("diff", "--name-only", "main^", "main").splitlines(), RELEASED_FILES)
        self.assertIn(f"version: {VERSION}\n", self.git("show", "main:galaxy.yml"))
        self.assertTrue(self.git("show", "main:CHANGELOG.md").startswith(NOTES.strip() + "\n\n## ["))
        # What semantic-release reads a tag's channel from.
        self.assertEqual(json.loads(self.git("notes", "--ref", f"semantic-release-v{VERSION}", "show", f"v{VERSION}")), {"channels": [None]})
        self.assertEqual(json.loads(self.releases.read_text()), {f"v{VERSION}": {"title": f"v{VERSION}", "notes": NOTES, "latest": "--latest=true", "verify_tag": True, "draft": False, "assets": {self.archive: "a release", f"{self.archive}.sig": sign(b"a release", self.key).decode()}}})
        self.assertFalse((self.work / "ran").exists())

    def test_a_maintenance_line_s_release_is_not_the_latest(self) -> None:
        self.git("branch", "3.x", self.sha)
        failed, _ = self.publish(branch="3.x")
        self.assertIsNone(failed, failed and failed.stderr)
        self.assertEqual(self.git("rev-parse", "main"), self.sha)
        self.assertEqual(self.git("rev-parse", "3.x^"), self.sha)
        self.assertEqual(json.loads(self.git("notes", "--ref", f"semantic-release-v{VERSION}", "show", f"v{VERSION}")), {"channels": ["3.x"]})
        self.assertEqual(json.loads(self.releases.read_text())[f"v{VERSION}"]["latest"], "--latest=false")

    def test_an_archive_hosts_would_refuse_changes_nothing(self) -> None:
        before = self.refs()
        for signature in (sign(b"a release", make_key(self.root, "other")), sign(b"another", self.key), b""):
            failed, _ = self.publish(signature=signature)
            assert failed is not None
            self.assertIn("hosts would refuse", failed.stderr)
        self.assertEqual((self.refs(), self.releases.read_text()), (before, "{}"))

    def test_without_the_push_key_nothing_is_pushed(self) -> None:
        before = self.refs()
        failed, _ = self.publish(**{PUSH: ""})
        assert failed is not None
        self.assertIn(PUSH, failed.stderr)
        self.assertEqual((self.refs(), self.releases.read_text()), (before, "{}"))

    def test_a_branch_that_has_moved_on_is_left_to_its_own_run(self) -> None:
        self.git("commit", "--quiet", "--allow-empty", "--message", "fix: later", cwd=self.seed)
        self.git("push", "--quiet", str(self.remote), "main", cwd=self.seed)
        before = self.refs()
        failed, published = self.publish()
        self.assertIsNone(failed, failed and failed.stderr)
        self.assertEqual((published, self.refs(), self.releases.read_text()), ("false", before, "{}"))

    def test_run_again_after_the_push_it_makes_the_release_that_is_missing(self) -> None:
        failed, _ = self.publish(GH_FAILS="1")
        self.assertIsNotNone(failed)
        pushed = self.refs()
        for _ in range(2):
            failed, published = self.publish()
            self.assertIsNone(failed, failed and failed.stderr)
            self.assertEqual((published, self.refs()), ("true", pushed))
            self.assert_released()

    def assert_released(self) -> None:
        [(tag, release)] = json.loads(self.releases.read_text()).items()
        self.assertEqual((tag, release["draft"], sorted(release["assets"])), (f"v{VERSION}", False, [self.archive, f"{self.archive}.sig"]))

    def test_a_release_that_is_not_what_was_signed_is_no_success(self) -> None:
        failed, _ = self.publish()
        self.assertIsNone(failed, failed and failed.stderr)
        whole = json.loads(self.releases.read_text())
        for name, assets in {"no signature": {self.archive: "a release"}, "no assets": {}, "another archive": {self.archive: "x", f"{self.archive}.sig": whole[f"v{VERSION}"]["assets"][f"{self.archive}.sig"]}}.items():
            with self.subTest(name):
                self.releases.write_text(json.dumps({f"v{VERSION}": {**whole[f"v{VERSION}"], "assets": assets}}))
                failed, _ = self.publish()
                assert failed is not None
                self.assertIn("does not hold", failed.stderr)

    def test_a_tag_of_another_commit_is_never_released(self) -> None:
        self.git("tag", f"v{VERSION}", self.sha)
        failed, _ = self.publish()
        assert failed is not None
        self.assertIn(f"v{VERSION}", failed.stderr)
        self.assertEqual(self.releases.read_text(), "{}")


class PrepareTest(Runner):
    def test_only_a_newer_release_version_is_prepared(self) -> None:
        notes = self.root / "notes.md"
        notes.write_text(NOTES)
        for version in ("99.1", "v99.1.0", "99.1.0-rc.1", "0.0.1", "99.1.0\nx: y", ""):
            with self.subTest(version):
                done = subprocess.run(["python3", str(self.seed / "scripts/release/prepare_release.py"), version, str(notes)], capture_output=True, text=True, check=False)
                self.assertNotEqual(done.returncode, 0)
                self.assertEqual(self.git("status", "--porcelain", cwd=self.seed), "")


del Runner


if __name__ == "__main__":
    unittest.main()
