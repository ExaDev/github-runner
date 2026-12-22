"""Tests for which 1Password item fields the secrets role reads and which cluster role variables it sets from them. A stub op prints a made-up item, so no 1Password account is contacted."""

from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Any

import yaml

REPO = Path(__file__).resolve().parents[2]
ROLE = REPO / "roles" / "github_runner_secrets_onepassword"

ITEM = {
    "fields": [
        {"label": "k3s-token", "value": "made-up-k3s-token"},
        {"label": "tailscale-oauth-client-secret", "value": "tskey-client-madeup-secret"},
    ]
}

PLAYBOOK = """\
- hosts: localhost
  gather_facts: false
  vars:
    github_runner_secrets_onepassword_vault: V
    github_runner_secrets_onepassword_item: made-up-item
    github_runner_secrets_onepassword_consumers: [cluster]
    github_runner_secrets_onepassword_cache_path: "{cache}"
    github_runner_secrets_onepassword_op: "{op}"
  tasks:
    - ansible.builtin.include_role:
        name: github_runner_secrets_onepassword
    - ansible.builtin.copy:
        dest: "{out}"
        content: "{{{{ {{'secret': github_runner_cluster_tailscale_oauth_client_secret, 'k3s': github_runner_cluster_k3s_token}} | to_json }}}}"
        mode: "0600"
"""


class FieldMapTest(unittest.TestCase):
    def fields(self) -> dict[str, str]:
        loaded: dict[str, Any] = yaml.safe_load((ROLE / "vars" / "main.yml").read_text())
        fields: dict[str, str] = loaded["github_runner_secrets_onepassword_item_fields"]
        return fields

    def test_the_oauth_client_secret_field_is_read(self) -> None:
        self.assertEqual(self.fields()["tailscale_oauth_client_secret"], "tailscale-oauth-client-secret")

    def test_no_api_access_token_field_is_read(self) -> None:
        self.assertNotIn("tailscale-api-token", self.fields().values())

    def test_the_cluster_role_gets_the_oauth_client_secret(self) -> None:
        tasks: list[dict[str, Any]] = yaml.safe_load((ROLE / "tasks" / "main.yml").read_text())
        hand = next(task for task in tasks if task.get("name", "").startswith("Hand the cluster role its own secrets"))
        self.assertEqual(hand["ansible.builtin.set_fact"]["github_runner_cluster_tailscale_oauth_client_secret"], "{{ github_runner_secrets_onepassword_values.tailscale_oauth_client_secret }}")
        self.assertIs(hand["no_log"], True)


@unittest.skipUnless(shutil.which("ansible-playbook") and shutil.which("jq"), "needs ansible-playbook and jq")
class ReadTest(unittest.TestCase):
    def run_role(self, work: Path) -> dict[str, str]:
        op = work / "op"
        op.write_text(f"#!/bin/sh\nprintf '%s\\n' \"$*\" >> '{work}/op-calls'\ncat <<'JSON'\n{json.dumps(ITEM)}\nJSON\n")
        op.chmod(op.stat().st_mode | stat.S_IEXEC)
        out = work / "out.json"
        (work / "play.yml").write_text(PLAYBOOK.format(cache=work / "cache.json", op=op, out=out))
        roles = work / "roles"
        if not roles.exists():
            roles.symlink_to(REPO / "roles")
        env = {**os.environ, "ANSIBLE_ROLES_PATH": str(roles), "ANSIBLE_LOCALHOST_WARNING": "False"}
        result = subprocess.run(["ansible-playbook", str(work / "play.yml")], cwd=work, env=env, capture_output=True, text=True, check=False)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn("tskey-client-madeup-secret", result.stdout + result.stderr)
        values: dict[str, str] = json.loads(out.read_text())
        return values

    def test_the_item_field_becomes_the_cluster_role_variable(self) -> None:
        with tempfile.TemporaryDirectory() as work_name:
            values = self.run_role(Path(work_name))
        self.assertEqual(values, {"secret": "tskey-client-madeup-secret", "k3s": "made-up-k3s-token"})

    def test_a_cache_written_before_the_field_existed_is_read_again(self) -> None:
        with tempfile.TemporaryDirectory() as work_name:
            work = Path(work_name)
            (work / "cache.json").write_text(json.dumps({"k3s_token": "made-up-k3s-token", "tailscale_api_token": "stale", "org_private_keys": {}}))
            values = self.run_role(work)
            calls = (work / "op-calls").read_text()
            cache = json.loads((work / "cache.json").read_text())
        self.assertIn("item get made-up-item", calls)
        self.assertEqual(values["secret"], "tskey-client-madeup-secret")
        self.assertEqual(cache["tailscale_oauth_client_secret"], "tskey-client-madeup-secret")
        self.assertNotIn("tailscale_api_token", cache)

    def test_a_complete_cache_is_not_read_again(self) -> None:
        with tempfile.TemporaryDirectory() as work_name:
            work = Path(work_name)
            self.run_role(work)
            (work / "op-calls").unlink()
            values = self.run_role(work)
            self.assertFalse((work / "op-calls").exists())
        self.assertEqual(values["secret"], "tskey-client-madeup-secret")


if __name__ == "__main__":
    unittest.main()
