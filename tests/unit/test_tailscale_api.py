"""Tests for what the tailscale mesh provider's API tasks (roles/github_runner_cluster/tasks/mesh/tailscale_api.yml) send to Tailscale's API, and how they authenticate: with an access token minted from an OAuth client, never with the client secret itself, and failing with a message that names where the secret comes from."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Any

import yaml

REPO = Path(__file__).resolve().parents[2]
TASKS = REPO / "roles" / "github_runner_cluster" / "tasks" / "mesh" / "tailscale_api.yml"

SECRET_VARIABLE = "github_runner_cluster_tailscale_oauth_client_secret"
ITEM_FIELD = "tailscale-oauth-client-secret"
TOKEN_VARIABLE = "github_runner_cluster_tailscale_access_token"


def tasks() -> list[dict[str, Any]]:
    loaded: list[dict[str, Any]] = yaml.safe_load(TASKS.read_text())
    return loaded


def task_named(prefix: str) -> dict[str, Any]:
    return next(task for task in tasks() if task.get("name", "").startswith(prefix))


def uri_tasks() -> list[dict[str, Any]]:
    return [task for task in tasks() if "ansible.builtin.uri" in task]


def key_request() -> dict[str, Any]:
    """The body of the request that creates the join key."""
    body: dict[str, Any] = task_named("Create a reusable, pre-authorized Tailscale join key")["ansible.builtin.uri"]["body"]
    return body


class JoinKeyRequestTest(unittest.TestCase):
    def test_the_description_uses_only_characters_the_api_accepts(self) -> None:
        # The API answers 400 "keys: description had invalid characters" for parentheses, commas and colons; letters, digits, spaces and hyphens were accepted.
        self.assertRegex(key_request()["description"], re.compile(r"\A[A-Za-z0-9 -]+\Z"))

    def test_the_key_is_reusable_preauthorised_tagged_and_not_ephemeral(self) -> None:
        create = key_request()["capabilities"]["devices"]["create"]
        self.assertEqual((create["reusable"], create["ephemeral"], create["preauthorized"]), (True, False, True))
        self.assertEqual(create["tags"], ["{{ github_runner_cluster_mesh_tag }}"])

    def test_a_refusal_fails_naming_the_scope_and_tag_the_client_needs(self) -> None:
        fail = task_named("Fail if Tailscale refused to create the join key")
        self.assertIn("github_runner_cluster_tailscale_created_key.status != 200", fail["when"])
        for part in (SECRET_VARIABLE, ITEM_FIELD, "auth_keys", "github_runner_cluster_mesh_tag"):
            self.assertIn(part, fail["ansible.builtin.fail"]["msg"])


class MintRequestTest(unittest.TestCase):
    """The OAuth client credentials exchange (https://tailscale.com/kb/1215/oauth-clients)."""

    def mint(self) -> dict[str, Any]:
        uri: dict[str, Any] = task_named("Mint a one-hour Tailscale API access token")["ansible.builtin.uri"]
        return uri

    def test_it_is_the_first_request(self) -> None:
        self.assertEqual(uri_tasks()[0]["name"], task_named("Mint a one-hour")["name"])

    def test_it_posts_a_client_credentials_form_to_the_token_endpoint(self) -> None:
        uri = self.mint()
        self.assertEqual((uri["url"], uri["method"], uri["body_format"]), ("https://api.tailscale.com/api/v2/oauth/token", "POST", "form-urlencoded"))
        self.assertEqual(uri["body"]["grant_type"], "client_credentials")
        self.assertEqual(uri["body"]["client_secret"], "{{ " + SECRET_VARIABLE + " }}")
        self.assertIn("client_id", uri["body"])

    def test_it_sends_no_authorisation_of_its_own(self) -> None:
        uri = self.mint()
        self.assertNotIn("headers", uri)
        self.assertNotIn("url_username", uri)

    def test_a_rejection_is_registered_not_raised_so_its_message_can_be_shown(self) -> None:
        # no_log hides the request's own failure message, so the refusal must reach the fail task below.
        self.assertTrue({400, 401, 403} <= set(self.mint()["status_code"]))

    def test_the_minted_token_is_what_later_requests_use(self) -> None:
        fact = task_named("Use the minted access token")["ansible.builtin.set_fact"]
        self.assertEqual(fact[TOKEN_VARIABLE], "{{ github_runner_cluster_tailscale_oauth_token.json.access_token }}")


class RejectionTest(unittest.TestCase):
    def test_a_rejected_secret_fails_naming_the_variable_and_the_item_field(self) -> None:
        fail = task_named("Fail if Tailscale rejected the OAuth client secret")
        self.assertEqual(fail["when"], "github_runner_cluster_tailscale_oauth_token.status != 200")
        message = fail["ansible.builtin.fail"]["msg"]
        self.assertIn(SECRET_VARIABLE, message)
        self.assertIn(ITEM_FIELD, message)

    def test_a_client_without_the_policy_file_scope_fails_naming_it(self) -> None:
        # An auth_keys-only client mints a token, then reads the ACL as 404.
        self.assertIn(404, task_named("Fetch the tailnet's current ACL policy")["ansible.builtin.uri"]["status_code"])
        fail = task_named("Fail if the OAuth client may not read the tailnet's ACL policy")
        self.assertEqual(fail["when"], "github_runner_cluster_acl_current.status != 200")
        for part in (SECRET_VARIABLE, ITEM_FIELD, "policy_file"):
            self.assertIn(part, fail["ansible.builtin.fail"]["msg"])

    @unittest.skipUnless(shutil.which("ansible-playbook"), "needs ansible-playbook")
    def test_an_api_access_token_is_refused_before_any_request(self) -> None:
        # Runs the file for real: the prefix check fails before the first request, so nothing is sent.
        with tempfile.TemporaryDirectory() as work_name:
            work = Path(work_name)
            (work / "play.yml").write_text(
                "- hosts: localhost\n  gather_facts: false\n  vars:\n"
                f"    {SECRET_VARIABLE}: tskey-api-made-up\n"
                f"  tasks:\n    - ansible.builtin.include_tasks: {TASKS}\n"
            )
            env = {**os.environ, "ANSIBLE_LOCALHOST_WARNING": "False", "ANSIBLE_NOCOLOR": "1"}
            result = subprocess.run(["ansible-playbook", str(work / "play.yml")], cwd=work, env=env, capture_output=True, text=True, check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Fail if the Tailscale OAuth client secret is not one", result.stdout)
        self.assertIn(ITEM_FIELD, result.stdout)
        self.assertNotIn("Mint a one-hour", result.stdout)


class AuthenticationTest(unittest.TestCase):
    def test_every_api_request_after_the_mint_uses_the_minted_token_as_a_bearer(self) -> None:
        for task in uri_tasks()[1:]:
            uri = task["ansible.builtin.uri"]
            with self.subTest(task=task["name"]):
                self.assertEqual(uri["headers"]["Authorization"], "Bearer {{ " + TOKEN_VARIABLE + " }}")
                self.assertNotIn("url_username", uri)

    def test_the_client_secret_is_sent_only_to_the_token_endpoint(self) -> None:
        for task in uri_tasks()[1:]:
            with self.subTest(task=task["name"]):
                self.assertNotIn(SECRET_VARIABLE, yaml.safe_dump(task))

    def test_no_api_access_token_variable_is_read(self) -> None:
        self.assertNotIn("github_runner_cluster_tailscale_api_token", TASKS.read_text())

    def test_every_task_that_holds_the_secret_or_a_token_hides_its_output(self) -> None:
        holders = ("{{ " + SECRET_VARIABLE, TOKEN_VARIABLE + " }}", "oauth_token.json", "acl_current.json")
        for task in tasks():
            if "ansible.builtin.fail" in task:
                continue
            text = yaml.safe_dump({key: value for key, value in task.items() if key != "name"})
            if any(holder in text for holder in holders):
                with self.subTest(task=task["name"]):
                    self.assertIs(task.get("no_log"), True)


if __name__ == "__main__":
    unittest.main()
