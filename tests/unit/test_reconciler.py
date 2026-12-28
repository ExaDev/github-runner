"""Tests for scripts/reconcile.sh, the in-cluster reconciler's pass: it fetches the fleet's repository, runs the playbook only when the commit or the mode changed or the resync interval has passed, runs it as the configured inventory host over a local connection with the kubeconfig empty and without updating itself, and records each attempt in its status ConfigMap. git, kubectl, ansible-galaxy and ansible-playbook are stand-ins on PATH that record how they were called."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import tempfile
import textwrap
import time
import unittest
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "reconcile.sh"
COMMIT = "0123456789abcdef0123456789abcdef01234567"

STAND_INS = {
    # clone creates the checkout; rev-parse answers the commit the test sets.
    "git": """
        #!/usr/bin/env bash
        set -euo pipefail
        printf '%s\\n' "$*" >> "$STATE/git.log"
        printf '%s\\n' "${GIT_SSH_COMMAND:-}" >> "$STATE/git-ssh.log"
        if [ "$1" = clone ]; then
          [ "${FAKE_CLONE_FAILS:-false}" = false ] || exit 128
          mkdir -p "${@: -1}"; exit 0
        fi
        if [ "$1" = -C ] && [ "$3" = rev-parse ]; then echo "$FAKE_COMMIT"; exit 0; fi
        exit 2
    """,
    # get prints the ConfigMap's status.json from a file; patch stores what it is given.
    "kubectl": """
        #!/usr/bin/env bash
        set -euo pipefail
        printf '%s\\n' "$*" >> "$STATE/kubectl.log"
        case "$1" in
          get) cat "$STATE/status.json" 2>/dev/null || true ;;
          patch) for arg in "$@"; do last="$arg"; done; printf '%s' "$last" | jq -r '.data["status.json"]' > "$STATE/status.json" ;;
          *) exit 2 ;;
        esac
    """,
    "ansible-galaxy": """
        #!/usr/bin/env bash
        printf '%s\\n' "$*" >> "$STATE/galaxy.log"
        printf '%s\\n' "$PWD" >> "$STATE/galaxy-cwd.log"
    """,
    # Keeps the extra variables file and the environment it ran with, and exits as the test says.
    "ansible-playbook": """
        #!/usr/bin/env bash
        printf '%s\\n' "$*" >> "$STATE/playbook.log"
        printf '%s\\n' "$PWD" >> "$STATE/playbook-cwd.log"
        printf '%s\\n' "${ANSIBLE_COLLECTIONS_PATH:-}" >> "$STATE/collections.log"
        previous=""
        for arg in "$@"; do
          if [ "$previous" = -e ] && [ "${arg#@}" != "$arg" ]; then cp "${arg#@}" "$STATE/extra-vars.json"; fi
          previous="$arg"
        done
        if [ "${FAKE_PLAYBOOK_HANGS:-false}" = true ]; then touch "$STATE/hanging"; sleep 60; touch "$STATE/outlived"; fi
        exit "${FAKE_PLAYBOOK_STATUS:-0}"
    """,
    "deploy-lock": """
        #!/usr/bin/env bash
        printf '%s\\n' "$*" >> "$STATE/deploy-lock.log"
    """,
}


class Pass:
    """One temporary world: stand-ins on PATH and a state directory the test reads."""

    def __init__(self, work: Path) -> None:
        self.state = work / "state"
        self.state.mkdir()
        bin_dir = work / "bin"
        bin_dir.mkdir()
        for name, body in STAND_INS.items():
            path = bin_dir / name
            path.write_text(textwrap.dedent(body).lstrip())
            path.chmod(0o755)
        self.tmp = work / "tmp"
        self.tmp.mkdir()
        self.env = {
            "PATH": f"{bin_dir}:{os.environ['PATH']}",
            "STATE": str(self.state),
            "TMPDIR": str(self.tmp),
            "HOME": str(work),
            "FAKE_COMMIT": COMMIT,
            "RECONCILE_REPOSITORY": "git@github.com:example/fleet.git",
            "RECONCILE_BRANCH": "main",
            "RECONCILE_PLAYBOOK": "arc.yml",
            "RECONCILE_LIMIT": "arc-host",
            "RECONCILE_REQUIREMENTS": "requirements.yml",
            "RECONCILE_RESYNC_SECONDS": "3600",
            "RECONCILE_CHECK_MODE": "false",
            "RECONCILE_NAMESPACE": "github-runner-platform",
            "RECONCILE_STATUS_CONFIGMAP": "reconciler-status",
            "RECONCILE_GIT_KEY_DIR": str(work / "no-key"),
            "RECONCILE_LOCK_NAMESPACE": "kube-system",
            "RECONCILE_LOCK_NAME": "deploy",
            "RECONCILE_LOCK_SCRIPT": str(bin_dir / "deploy-lock"),
        }

    def run(self, **overrides: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(["bash", str(SCRIPT)], env={**self.env, **overrides}, capture_output=True, text=True, check=False)

    def stop_while_applying(self, **overrides: str) -> int:
        """Start a pass whose playbook hangs, stop it as the kubelet does at the Job's deadline, and return its exit status."""
        process = subprocess.Popen(["bash", str(SCRIPT)], env={**self.env, "FAKE_PLAYBOOK_HANGS": "true", **overrides}, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            for _ in range(600):
                if (self.state / "hanging").exists():
                    break
                time.sleep(0.05)
            process.send_signal(signal.SIGTERM)
            return process.wait(timeout=120)
        finally:
            process.kill()

    def log(self, name: str) -> list[str]:
        path = self.state / f"{name}.log"
        return path.read_text().splitlines() if path.exists() else []

    def status(self) -> dict[str, Any]:
        loaded: dict[str, Any] = json.loads((self.state / "status.json").read_text())
        return loaded

    def set_status(self, **fields: Any) -> None:
        (self.state / "status.json").write_text(json.dumps(fields))


class ReconcileTest(unittest.TestCase):
    def setUp(self) -> None:
        self.work = tempfile.TemporaryDirectory()
        self.world = Pass(Path(self.work.name))

    def tearDown(self) -> None:
        self.work.cleanup()

    def test_a_first_pass_runs_the_playbook_and_records_success(self) -> None:
        completed = self.world.run()
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        self.assertEqual(len(self.world.log("playbook")), 1)
        status = self.world.status()
        self.assertEqual((status["commit"], status["result"], status["check_mode"]), (COMMIT, "succeeded", False))
        self.assertEqual((status["playbook"], status["limit"]), ("arc.yml", "arc-host"))
        self.assertLessEqual(status["started"], status["finished"])

    def test_a_stopped_pass_ends_the_playbook_records_the_failure_and_gives_back_its_lock(self) -> None:
        self.assertNotEqual(self.world.stop_while_applying(), 0)
        self.assertEqual(self.world.status()["result"], "failed")
        run = json.loads((self.world.state / "extra-vars.json").read_text())["github_runner_arc_deploy_lock_run"]
        self.assertEqual(self.world.log("deploy-lock"), [f"release kube-system deploy {run} arc-host"])
        self.assertFalse((self.world.state / "outlived").exists())

    def test_a_stopped_check_pass_releases_no_lock(self) -> None:
        self.world.stop_while_applying(RECONCILE_CHECK_MODE="true")
        self.assertEqual(self.world.log("deploy-lock"), [])

    def test_it_clones_only_the_configured_branch(self) -> None:
        self.world.run()
        [clone, _] = self.world.log("git")
        self.assertTrue(clone.startswith("clone "), clone)
        self.assertIn("--branch main", clone)
        self.assertIn("--single-branch", clone)
        self.assertIn("git@github.com:example/fleet.git", clone)

    def test_the_playbook_runs_as_the_inventory_host_locally_through_the_in_cluster_account(self) -> None:
        self.world.run()
        [arguments] = self.world.log("playbook")
        self.assertTrue(arguments.startswith("arc.yml "), arguments)
        self.assertIn("--limit arc-host", arguments)
        self.assertNotIn("--check", arguments)
        extra = json.loads((self.world.state / "extra-vars.json").read_text())
        self.assertEqual(extra["ansible_connection"], "local")
        self.assertEqual(extra["github_runner_arc_hosts"], "arc-host")
        # Empty, so every kubernetes.core task, helm call and the /readyz wait fall through to the pod's ServiceAccount.
        self.assertEqual(extra["github_runner_arc_kubeconfig_path"], "")
        # The run never reinstalls the reconciler it runs in.
        self.assertIs(extra["github_runner_arc_reconciler_running"], True)
        # Secrets come from the service-account token in the environment, never another machine's session.
        self.assertEqual(extra["github_runner_secrets_onepassword_ssh_host"], "")
        self.assertTrue(extra["ansible_python_interpreter"].endswith("python3"))

    def test_the_collections_are_installed_from_the_checkout_and_used_by_the_playbook(self) -> None:
        self.world.run()
        [install] = self.world.log("galaxy")
        self.assertTrue(install.startswith("collection install"), install)
        self.assertIn("-r requirements.yml", install)
        [install_dir] = self.world.log("galaxy-cwd")
        [play_dir] = self.world.log("playbook-cwd")
        self.assertEqual(install_dir, play_dir)
        [collections] = self.world.log("collections")
        self.assertIn(f"-p {collections}", install)

    def test_an_inventory_is_passed_only_when_set(self) -> None:
        self.world.run()
        self.assertNotIn(" -i ", self.world.log("playbook")[0])
        self.world.set_status()
        self.world.run(RECONCILE_INVENTORY="inventory.yml")
        self.assertIn("-i inventory.yml", self.world.log("playbook")[1])

    def test_an_unchanged_commit_within_the_resync_interval_is_skipped(self) -> None:
        self.world.set_status(commit=COMMIT, check_mode=False, result="succeeded", started=int(time.time()) - 60, finished=int(time.time()) - 30)
        completed = self.world.run()
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(self.world.log("playbook"), [])
        self.assertEqual(self.world.log("galaxy"), [])

    def test_an_unchanged_commit_is_applied_again_once_the_resync_interval_passes(self) -> None:
        self.world.set_status(commit=COMMIT, check_mode=False, result="succeeded", started=int(time.time()) - 7300, finished=int(time.time()) - 7200)
        self.world.run()
        self.assertEqual(len(self.world.log("playbook")), 1)

    def test_a_new_commit_is_applied_at_once(self) -> None:
        self.world.set_status(commit="f" * 40, check_mode=False, result="succeeded", started=int(time.time()) - 60, finished=int(time.time()) - 30)
        self.world.run()
        self.assertEqual(len(self.world.log("playbook")), 1)

    def test_a_failed_commit_is_tried_again_on_the_next_pass(self) -> None:
        self.world.set_status(commit=COMMIT, check_mode=False, result="failed", started=int(time.time()) - 60, finished=int(time.time()) - 30)
        self.world.run()
        self.assertEqual(len(self.world.log("playbook")), 1)

    def test_a_check_mode_success_does_not_stand_for_a_real_run(self) -> None:
        self.world.set_status(commit=COMMIT, check_mode=True, result="succeeded", started=int(time.time()) - 60, finished=int(time.time()) - 30)
        self.world.run()
        self.assertEqual(len(self.world.log("playbook")), 1)

    def test_check_mode_runs_the_playbook_with_check_and_records_it(self) -> None:
        self.world.run(RECONCILE_CHECK_MODE="true")
        self.assertIn("--check", self.world.log("playbook")[0])
        self.assertIs(self.world.status()["check_mode"], True)

    def test_a_failed_playbook_is_recorded_and_fails_the_pass(self) -> None:
        completed = self.world.run(FAKE_PLAYBOOK_STATUS="2")
        self.assertNotEqual(completed.returncode, 0)
        status = self.world.status()
        self.assertEqual((status["commit"], status["result"]), (COMMIT, "failed"))

    def test_a_failed_fetch_is_recorded_and_fails_the_pass_without_running_anything(self) -> None:
        completed = self.world.run(FAKE_CLONE_FAILS="true")
        self.assertNotEqual(completed.returncode, 0)
        self.assertEqual(self.world.log("playbook"), [])
        self.assertEqual(self.world.status()["result"], "fetch-failed")

    def test_a_missing_setting_fails_before_anything_runs(self) -> None:
        for name in ("RECONCILE_REPOSITORY", "RECONCILE_BRANCH", "RECONCILE_PLAYBOOK", "RECONCILE_LIMIT", "RECONCILE_RESYNC_SECONDS", "RECONCILE_NAMESPACE", "RECONCILE_STATUS_CONFIGMAP"):
            with self.subTest(name):
                env = dict(self.world.env)
                del env[name]
                completed = subprocess.run(["bash", str(SCRIPT)], env=env, capture_output=True, text=True, check=False)
                self.assertNotEqual(completed.returncode, 0)
                self.assertIn(name, completed.stderr)
                self.assertEqual(self.world.log("git"), [])

    def test_a_deploy_key_is_used_from_a_private_copy_with_its_known_hosts(self) -> None:
        key_dir = Path(self.work.name) / "key"
        key_dir.mkdir()
        (key_dir / "ssh-privatekey").write_text("not a real key\n")
        (key_dir / "known_hosts").write_text("github.com ssh-ed25519 AAAA\n")
        self.world.run(RECONCILE_GIT_KEY_DIR=str(key_dir))
        command = self.world.log("git-ssh")[0]
        self.assertIn("IdentitiesOnly=yes", command)
        self.assertIn("StrictHostKeyChecking=yes", command)
        self.assertIn(f"UserKnownHostsFile={key_dir / 'known_hosts'}", command)
        self.assertNotIn(str(key_dir / "ssh-privatekey"), command)

    def test_without_a_deploy_key_git_uses_its_own_ssh(self) -> None:
        self.world.run()
        self.assertEqual(self.world.log("git-ssh")[0], "")


if __name__ == "__main__":
    unittest.main()
