"""Tests for scripts/release/release_environment.sh, run against a stand-in gh that keeps the repository's settings in a file: no key is stored before the release branches are seen to be protected and the environment to admit them alone, and the old credential goes only once both branches have released without it."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import textwrap
import unittest
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "release" / "release_environment.sh"
SIGNERS = "roles/github_runner_cluster/files/release_signers"
RULES = [{"type": "deletion"}, {"type": "non_fast_forward"}, {"type": "pull_request", "parameters": {"allowed_merge_methods": ["rebase"]}}, {"type": "required_status_checks", "parameters": {"required_status_checks": [{"context": "Required Checks"}]}}]
BYPASS = [{"actor_id": None, "actor_type": "DeployKey", "bypass_mode": "always"}]

STUB = textwrap.dedent(
    '''\
    #!/usr/bin/env python3
    import fcntl, json, os, subprocess, sys
    path = os.environ["GH_STATE"]
    args = sys.argv[1:]
    # The script pipes one gh into another, and both keep the one file. What is sent is read before the lock is taken, since the sender needs the lock to finish.
    sent = json.load(sys.stdin) if "--input" in args else {}
    lock = open(path + ".lock", "w")
    fcntl.flock(lock, fcntl.LOCK_EX)
    state = json.load(open(path))
    def option(*names, default=None):
        return next((args[i + 1] for i, a in enumerate(args) if a in names), default)
    def done(value=None, status=0):
        with open(path, "w") as file:
            json.dump(state, file)
        if value is not None:
            text = json.dumps(value)
            jq = option("--jq", "-q")
            print(subprocess.run(["jq", "-r", jq], input=text, text=True, capture_output=True, check=True).stdout if jq else text, end="")
        sys.exit(status)
    def missing():
        print("gh: Not Found (HTTP 404)", file=sys.stderr)
        done(status=1)
    method = option("--method", default="GET")
    endpoint = next((a for a in args if a.startswith("repos/")), "")
    name = " ".join([method, endpoint.split("?")[0].removeprefix("repos/ExaDev/github-runner/")]) if args[0] == "api" else " ".join(args[:3] if args[0] == "repo" else args[:2])
    if name.split()[0] != "GET" and name not in ("secret list", "release view"):
        state["calls"].append(f"{name} {args[2]}" if args[0] == "secret" else name)
    if name in state["fail"]:
        print("gh: refused", file=sys.stderr)
        done(status=1)
    fields = dict(args[i + 1].split("=", 1) for i, a in enumerate(args) if a == "-f")
    def rules(branch):
        return [{**rule, "ruleset_id": r["id"]} for r in state["rulesets"] if r["enforcement"] == "active" and ({"main": "~DEFAULT_BRANCH"}.get(branch, "refs/heads/" + branch) in r["conditions"]["ref_name"]["include"]) for rule in r["rules"]]
    if name == "GET rulesets":
        done([{"id": r["id"], "name": r["name"]} for r in state["rulesets"]])
    if name.startswith("GET rulesets/"):
        done(next(r for r in state["rulesets"] if str(r["id"]) == name.split("/")[1]))
    if name == "POST rulesets":
        if not state["rulesets_ignored"]:
            state["rulesets"].append({**sent, "id": 100 + len(state["rulesets"])})
        done({})
    if name.startswith("GET rules/branches/"):
        done(rules(name.split("/")[2]))
    if name == "GET environments":
        done({"environments": [{"name": "release", **state["environment"]}] if state["environment"] else []})
    if name == "PUT environments/release":
        state["environment"] = sent
        done({})
    if name == "GET environments/release/deployment-branch-policies":
        done({"total_count": len(state["policies"]), "branch_policies": state["policies"]}) if state["environment"] else missing()
    if name == "POST environments/release/deployment-branch-policies":
        state["policies"].append({"name": fields["name"], "type": fields.get("type", "branch")})
        done({})
    if name == "secret list":
        done([{"name": n} for n in state["environment_secrets" if option("--env") else "repository_secrets"]])
    if name == "secret set":
        state["environment_secrets" if option("--env") else "repository_secrets"][args[2]] = sys.stdin.read()
        done()
    if name == "secret delete":
        del state["environment_secrets" if option("--env") else "repository_secrets"][args[2]]
        done()
    if name == "repo deploy-key add":
        state["keys"].append({"id": 900, "title": option("--title"), "last_used": None, "read_only": "--allow-write" not in args, "key": open(args[3]).read()})
        done()
    if name == "GET keys":
        done(state["keys"])
    if name.startswith("DELETE keys/"):
        state["keys"] = [k for k in state["keys"] if str(k["id"]) != name.split("/")[1]]
        done()
    if name.startswith("GET contents/"):
        ref = endpoint.split("ref=")[1]
        print(state["branches"][ref][name.removeprefix("GET contents/")], end="")
        done()
    if name == "release view":
        done({"assets": [{"name": a} for a in state["releases"][args[2]]]}) if args[2] in state["releases"] else missing()
    print("stand-in gh: unexpected " + " ".join(args), file=sys.stderr)
    sys.exit(97)
    '''
)


def ruleset(number: int, name: str, include: str, **changes: Any) -> dict[str, Any]:
    return {"id": number, "name": name, "target": "branch", "enforcement": "active", "bypass_actors": BYPASS, "rules": RULES, "conditions": {"ref_name": {"include": [include], "exclude": []}}, **changes}


class ReleaseEnvironment(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root)
        script = self.root / "scripts" / "release" / SCRIPT.name
        script.parent.mkdir(parents=True)
        shutil.copy(SCRIPT, script)
        self.signers = self.root / SIGNERS
        self.signers.parent.mkdir(parents=True)
        self.signers.write_text("# signers\n")
        (self.root / "bin").mkdir()
        (self.root / "scratch").mkdir()
        gh = self.root / "bin" / "gh"
        gh.write_text(STUB)
        gh.chmod(0o755)
        self.file = self.root / "state.json"
        self.write(
            {
                "calls": [], "fail": [], "rulesets_ignored": False, "rulesets": [ruleset(1, "main", "~DEFAULT_BRANCH")], "environment": None, "policies": [], "environment_secrets": {},
                "repository_secrets": {"RELEASE_DEPLOY_KEY": "old"}, "keys": [{"id": 7, "title": "semantic-release", "last_used": "2026-12-28", "read_only": False, "key": "old"}], "branches": {}, "releases": {},
            }
        )

    def write(self, state: dict[str, Any]) -> None:
        self.file.write_text(json.dumps(state))

    def state(self, **changes: Any) -> dict[str, Any]:
        state: dict[str, Any] = json.loads(self.file.read_text())
        if changes:
            state.update(changes)
            self.write(state)
        return state

    def run_script(self, action: str) -> subprocess.CompletedProcess[str]:
        environment = {**os.environ, "PATH": f"{self.root / 'bin'}{os.pathsep}{os.environ['PATH']}", "GH_STATE": str(self.file), "TMPDIR": str(self.root / "scratch")}
        done = subprocess.run(["/bin/bash", str(self.root / "scripts" / "release" / SCRIPT.name), action], env=environment, capture_output=True, text=True, check=False)
        # A call the stand-in does not know would stop the script for the wrong reason.
        self.assertNotIn("unexpected", done.stderr)
        return done


class SetUpTest(ReleaseEnvironment):
    def assert_stops_with_no_key(self, *reasons: str) -> None:
        result = self.run_script("set-up")
        self.assertNotEqual(result.returncode, 0, result.stdout)
        for reason in reasons:
            self.assertIn(reason, result.stderr)
        state = self.state()
        self.assertEqual(state["environment_secrets"], {})
        self.assertEqual([key["title"] for key in state["keys"]], ["semantic-release"])
        self.assertEqual(self.signers.read_text(), "# signers\n")

    def test_it_protects_then_admits_then_stores(self) -> None:
        result = self.run_script("set-up")
        self.assertEqual(result.returncode, 0, result.stderr)
        state = self.state()
        policy = "POST environments/release/deployment-branch-policies"
        self.assertEqual(state["calls"], ["POST rulesets", "PUT environments/release", policy, policy, "secret set RELEASE_SIGNING_KEY", "repo deploy-key add", "secret set RELEASE_PUSH_KEY"])
        self.assertEqual(state["rulesets"][1]["conditions"]["ref_name"]["include"], ["refs/heads/3.x"])
        self.assertEqual(state["environment"]["deployment_branch_policy"], {"protected_branches": False, "custom_branch_policies": True})
        self.assertEqual(sorted(policy["name"] for policy in state["policies"]), ["3.x", "main"])
        self.assertIs(state["keys"][1]["read_only"], False)
        # Each public half is that of the private key stored, and no private key is left on the disk.
        for secret, public in (("RELEASE_SIGNING_KEY", self.signers.read_text().splitlines()[1]), ("RELEASE_PUSH_KEY", state["keys"][1]["key"])):
            private = self.root / secret
            private.touch(mode=0o600)
            private.write_text(state["environment_secrets"][secret])
            self.assertIn(subprocess.run(["ssh-keygen", "-y", "-f", str(private)], capture_output=True, text=True, check=True).stdout.split()[1], public)
        self.assertEqual(list((self.root / "scratch").iterdir()), [])
        self.assertEqual(state["repository_secrets"], {"RELEASE_DEPLOY_KEY": "old"})
        # A second run changes nothing.
        before = self.signers.read_text()
        self.assertEqual(self.run_script("set-up").returncode, 0)
        self.assertEqual((self.state(), self.signers.read_text()), (state, before))

    def test_any_step_that_fails_stops_it_before_a_key(self) -> None:
        for call in ("GET rulesets", "POST rulesets", "GET rules/branches/3.x", "GET environments", "PUT environments/release", "POST environments/release/deployment-branch-policies", "GET environments/release/deployment-branch-policies"):
            with self.subTest(call):
                self.setUp()
                self.state(fail=[call])
                self.assert_stops_with_no_key()
                if "rule" in call:
                    self.assertIsNone(self.state()["environment"])

    def test_a_ruleset_that_protects_less_than_main_s_admits_nothing(self) -> None:
        cases = {
            "not in force": [ruleset(2, "3.x", "refs/heads/3.x", enforcement="evaluate")],
            "another branch": [ruleset(2, "3.x", "refs/heads/3.y")],
            "fewer rules": [ruleset(2, "3.x", "refs/heads/3.x", rules=RULES[:2])],
            "weaker rules": [ruleset(2, "3.x", "refs/heads/3.x", rules=[*RULES[:3], {"type": "required_status_checks", "parameters": {"required_status_checks": []}}])],
            "another bypass": [ruleset(2, "3.x", "refs/heads/3.x", bypass_actors=[*BYPASS, {"actor_id": 5, "actor_type": "RepositoryRole", "bypass_mode": "always"}])],
        }
        for name, others in cases.items():
            with self.subTest(name):
                self.setUp()
                self.state(rulesets=[ruleset(1, "main", "~DEFAULT_BRANCH"), *others])
                self.assert_stops_with_no_key("3.x")
                self.assertIsNone(self.state()["environment"])
        self.setUp()
        self.state(rulesets_ignored=True)
        self.assert_stops_with_no_key("3.x")

    def test_main_without_a_pull_request_rule_is_no_model(self) -> None:
        self.state(rulesets=[ruleset(1, "main", "~DEFAULT_BRANCH", rules=RULES[:2])])
        self.assert_stops_with_no_key("pull_request")

    def test_an_environment_open_to_anything_else_gets_no_key(self) -> None:
        admitting = {"deployment_branch_policy": {"protected_branches": False, "custom_branch_policies": True}}
        for extra in ({"name": "*", "type": "branch"}, {"name": "main", "type": "tag"}):
            with self.subTest(extra):
                self.setUp()
                self.state(environment=admitting, policies=[extra])
                self.assert_stops_with_no_key("admits")

    def test_a_repository_secret_of_a_release_key_s_name_stops_it(self) -> None:
        self.state(repository_secrets={"RELEASE_DEPLOY_KEY": "old", "RELEASE_PUSH_KEY": "x"})
        self.assert_stops_with_no_key("RELEASE_PUSH_KEY")


class RetireTest(ReleaseEnvironment):
    def setUp(self) -> None:
        super().setUp()
        self.branches = {name: {".github/workflows/release.yml": "ssh-key: ${{ secrets.RELEASE_PUSH_KEY }}\n", "galaxy.yml": f"name: x\nversion: {version}\n"} for name, version in (("main", "4.30.0"), ("3.x", "3.41.0"))}
        self.releases = {f"v{version}": [f"exadev-github_runner-{version}.tar.gz", f"exadev-github_runner-{version}.tar.gz.sig"] for version in ("4.30.0", "3.41.0")}
        old = self.state()["keys"]
        self.state(branches=self.branches, releases=self.releases, environment_secrets={"RELEASE_SIGNING_KEY": "s", "RELEASE_PUSH_KEY": "p"}, keys=[*old, {"id": 900, "title": "release-environment", "last_used": "2027-01-02", "read_only": False, "key": "new"}])

    def test_it_removes_the_old_secret_and_key_alone(self) -> None:
        result = self.run_script("retire-old-key")
        self.assertEqual(result.returncode, 0, result.stderr)
        state = self.state()
        self.assertEqual(state["calls"], ["secret delete RELEASE_DEPLOY_KEY", "DELETE keys/7"])
        self.assertEqual((state["repository_secrets"], [key["title"] for key in state["keys"]]), ({}, ["release-environment"]))
        self.assertEqual(sorted(state["environment_secrets"]), ["RELEASE_PUSH_KEY", "RELEASE_SIGNING_KEY"])

    def test_it_removes_nothing_while_a_branch_may_still_need_it(self) -> None:
        old_workflow = {**self.branches, "3.x": {**self.branches["3.x"], ".github/workflows/release.yml": "ssh-key: ${{ secrets.RELEASE_DEPLOY_KEY }}\n"}}
        new_key = self.state()["keys"]
        for name, changes in {
            "3.x still names the old secret": {"branches": old_workflow},
            "3.x's release is unsigned": {"releases": {**self.releases, "v3.41.0": ["exadev-github_runner-3.41.0.tar.gz"]}},
            "main has no such release": {"releases": {"v3.41.0": self.releases["v3.41.0"]}},
            "the push secret was never stored": {"environment_secrets": {"RELEASE_SIGNING_KEY": "s"}},
            "the new key was never used": {"keys": [new_key[0], {**new_key[1], "last_used": None}]},
            "a read failed": {"fail": ["GET contents/galaxy.yml"]},
        }.items():
            with self.subTest(name):
                self.setUp()
                self.state(**changes)
                result = self.run_script("retire-old-key")
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertEqual(self.state()["calls"], [])


del ReleaseEnvironment


if __name__ == "__main__":
    unittest.main()
