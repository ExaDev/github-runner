"""Tests for the host agent taking up a new release: only where both its install and its published state say so, only from this repository's release, only when its release workflow is attested to have built it, only forwards, and leaving the current install whole whenever anything about the download is wrong."""

from __future__ import annotations

import io
import json
import re
import shutil
import tarfile
import tempfile
import unittest
import urllib.error
from email.message import Message
from pathlib import Path
from typing import Any
from unittest import mock

import yaml
from attestation_support import attest, make_gh
from test_host_agent import AGENT, DEFAULTS, TASKS, agent, flatten

SETTING = "github_runner_cluster_host_agent_update"
ROLE_FILES = "roles/github_runner_cluster/files/host_agent"


def release(version: str = "1.3.0", agent_text: str | None = None, extra: list[tarfile.TarInfo] | None = None, manifest: str | None = None) -> bytes:
    """A collection archive as the release workflow builds it, holding what the agent takes up."""
    files = {
        "MANIFEST.json": json.dumps({"collection_info": {"version": manifest or version}}),
        f"{ROLE_FILES}/agent.py": AGENT.read_text() if agent_text is None else agent_text,
        f"{ROLE_FILES}/callback_plugins/host_agent_report.py": "# new callback\n",
        "playbooks/host_agent.yml": "[]\n",
    }
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w:gz") as tar:
        for name, text in files.items():
            info = tarfile.TarInfo(name)
            info.size, info.mode = len(text.encode()), 0o644
            tar.addfile(info, io.BytesIO(text.encode()))
        for info in extra or []:
            tar.addfile(info)
    return out.getvalue()


class UpdateTest(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.directory)
        (self.directory / "agent.py").write_text("old\n")
        self.gh = make_gh(self.directory)
        self.configuration = {**dict.fromkeys(agent.CONFIGURATION_KEYS, "x"), "gh": str(self.gh), "collection_version": "1.2.3", "collections_path": "old", "playbook": "old", "update": True}
        (self.directory / "configuration.json").write_text(json.dumps(self.configuration))
        self.urls: list[str] = []

    def update(self, archive: bytes, version: str = "1.3.0", trusted: list[str] | None = None, bundle: bytes | None = None) -> None:
        """Update from archive, attested as the release workflow does it unless bundle is given."""
        attested = attest(archive) if bundle is None else bundle

        def fetch(url: str) -> bytes:
            self.urls.append(url)
            return attested if url.endswith(".sigstore.json") else archive

        agent.update(self.configuration, version, self.directory, fetch=fetch, trusted=lambda path: (trusted or []) if path != self.gh else [])

    def written(self) -> dict[str, Any]:
        document: dict[str, Any] = json.loads((self.directory / "configuration.json").read_text())
        return document

    def assert_untouched(self) -> None:
        self.assertEqual((self.directory / "agent.py").read_text(), "old\n")
        self.assertEqual(self.written(), self.configuration)
        self.assertFalse(list((self.directory / "releases").glob("*")) if (self.directory / "releases").exists() else [])

    def test_it_is_off_by_default_and_needs_both_places(self) -> None:
        self.assertIs(DEFAULTS[SETTING], False)
        published = {"variables": {SETTING: True}}
        self.assertTrue(agent.update_enabled({"update": True}, published))
        for installed, document in (({}, published), ({"update": True}, {"variables": {}}), ({"update": True}, {"variables": {SETTING: "true"}})):
            self.assertFalse(agent.update_enabled(installed, document))

    def test_a_newer_release_replaces_the_install_from_this_repository_alone(self) -> None:
        self.update(release())
        url = "https://github.com/ExaDev/github-runner/releases/download/v1.3.0/exadev-github_runner-1.3.0.tar.gz"
        self.assertEqual(self.urls, [url, f"{url}.sigstore.json"])
        collections = self.directory / "releases" / "1.3.0"
        written = self.written()
        self.assertEqual((written["collection_version"], written["collections_path"]), ("1.3.0", str(collections)))
        self.assertEqual(written["playbook"], str(collections / "ansible_collections" / "exadev" / "github_runner" / "playbooks" / "host_agent.yml"))
        self.assertEqual((self.directory / "agent.py").read_text(), AGENT.read_text())
        self.assertEqual((self.directory / "callback_plugins" / "host_agent_report.py").read_text(), "# new callback\n")

    def test_it_never_goes_back_and_takes_only_a_release_version(self) -> None:
        for version in ("1.2.3", "1.2.2", "0.9.0", "1.3.0-rc1", "../1.3.0", "1.3"):
            with self.subTest(version), self.assertRaises(agent.AgentError):
                self.update(release(version), version)
        self.assertEqual(self.urls, [])
        self.assert_untouched()

    def test_it_never_crosses_a_major_version(self) -> None:
        for version in ("2.0.0", "9.1.0"):
            with self.subTest(version), self.assertRaisesRegex(agent.AgentError, "major"):
                self.update(release(version), version)
        self.assertEqual(self.urls, [])
        self.assert_untouched()

    def test_anything_wrong_with_the_download_leaves_the_install_whole(self) -> None:
        link = tarfile.TarInfo("roles/link")
        link.type, link.linkname = tarfile.SYMTYPE, "/etc/passwd"
        outside = tarfile.TarInfo("../outside")
        not_that_release, leads_outside = "not that release of the collection", "a link, a device or a path outside itself"
        protocol = f"CONFIGURATION_PROTOCOL = {agent.CONFIGURATION_PROTOCOL}"
        cases = {
            "another version": (release(manifest="1.4.0"), not_that_release),
            "not an archive": (b"<html>", "ReadError"),
            "a link": (release(extra=[link]), leads_outside),
            "a path outside": (release(extra=[outside]), leads_outside),
            "an agent that needs another configuration": (release(agent_text=AGENT.read_text().replace(protocol, "CONFIGURATION_PROTOCOL = 0")), "a configuration only site.yml writes"),
            "an agent that does not start": (release(agent_text=f"{protocol}\nCONFIGURATION_KEYS = ()\nraise SystemExit(3)\n"), "does not start on this host"),
        }
        for name, (archive, reason) in cases.items():
            with self.subTest(name), self.assertRaisesRegex(agent.AgentError, reason):
                self.update(archive)
            self.assert_untouched()
        with self.assertRaisesRegex(agent.AgentError, "changed by another user"):
            self.update(release(), trusted=["writable"])
        self.assert_untouched()

    def test_a_release_its_workflow_is_not_attested_to_have_built_is_never_unpacked(self) -> None:
        archive = release()
        cases = {
            "another file": attest(release(agent_text="# other\n")),
            "another branch": attest(archive, ref="refs/heads/feature"),
            "a tag": attest(archive, ref="refs/tags/v1.3.0"),
            "another workflow": attest(archive, workflow="ExaDev/github-runner/.github/workflows/ci.yml"),
            "another repository": attest(archive, repo="someone/github-runner"),
            "a self-hosted runner": attest(archive, hosted=False),
            "an empty bundle": b"",
            "something else in its place": b"<html>",
        }
        for name, bundle in cases.items():
            with self.subTest(name), mock.patch.object(agent, "unpack") as unpack, self.assertRaisesRegex(agent.AgentError, "could not be verified"):
                self.update(archive, bundle=bundle)
            unpack.assert_not_called()
            self.assert_untouched()

    def test_a_release_with_no_attestation_is_refused(self) -> None:
        def fetch(url: str) -> bytes:
            if url.endswith(".sigstore.json"):
                raise urllib.error.HTTPError(url, 404, "Not Found", Message(), None)
            return release()

        with self.assertRaisesRegex(agent.AgentError, "release 1.3.0 has no attestation"):
            agent.update(self.configuration, "1.3.0", self.directory, fetch=fetch, trusted=lambda _: [])
        self.assert_untouched()

    def test_an_attested_release_served_as_another_is_refused(self) -> None:
        with self.assertRaisesRegex(agent.AgentError, "not that release"):
            self.update(release("1.2.9"))
        self.assert_untouched()

    def test_root_runs_no_gh_another_user_could_change(self) -> None:
        def fetch(url: str) -> bytes:
            return attest(release()) if url.endswith(".sigstore.json") else release()

        with self.assertRaisesRegex(agent.AgentError, "gh .*another user"):
            agent.update(self.configuration, "1.3.0", self.directory, fetch=fetch, trusted=lambda path: ["writable"] if path == self.gh else [])
        self.assertFalse((self.directory / "gh-calls").exists())
        self.assert_untouched()
        # The check itself, not stood in for: this one is not root's, or is in a directory that is not.
        self.gh.chmod(0o777)
        with self.assertRaisesRegex(agent.AgentError, "gh .*another user"):
            agent.update(self.configuration, "1.3.0", self.directory, fetch=fetch)
        self.assertFalse((self.directory / "gh-calls").exists())

    def test_gh_is_given_nothing_of_a_user_s(self) -> None:
        with mock.patch.dict("os.environ", {"GH_TOKEN": "sentinel", "GH_HOST": "example.com", "GH_CONFIG_DIR": "/home/someone"}):
            self.update(release())
        [(_, environment)] = [json.loads(line) for line in (self.directory / "gh-calls").read_text().splitlines()]
        self.assertNotIn("sentinel", str(environment))
        self.assertFalse({"GH_HOST", "GH_CONFIG_DIR"} & set(environment))
        # It writes a cache at home, which is gone again with the scratch directory.
        self.assertFalse(Path(environment["HOME"]).exists())

    def test_a_release_that_needs_a_setting_this_install_lacks_waits_for_site_yml(self) -> None:
        # Two changes can each add one under the same CONFIGURATION_PROTOCOL, and the release with the second then looks like one the first's install can run. Each is released here after the other.
        for had, added in (("gh", "installed_variables"), ("installed_variables", "gh")):
            with self.subTest(added_second=added):
                text, changed = re.subn(r"^CONFIGURATION_KEYS = \(.*?^\)$", f'CONFIGURATION_KEYS = ("{had}", "{added}")', AGENT.read_text(), flags=re.MULTILINE | re.DOTALL)
                self.assertEqual(changed, 1)
                with self.assertRaisesRegex(agent.AgentError, f"lacks: {added}"):
                    agent.refuse_unconfigured(text, {had: "x"})
                agent.refuse_unconfigured(text, {had: "x", added: "x"})
        text = text.replace('("installed_variables", "gh")', '("gh", "installed_variables")')
        with self.assertRaisesRegex(agent.AgentError, "lacks: installed_variables"):
            self.update(release(agent_text=text))
        self.assert_untouched()

    def test_an_agent_that_does_not_say_what_it_needs_is_refused(self) -> None:
        text = re.sub(r"^CONFIGURATION_KEYS = ", "OTHER = ", AGENT.read_text(), flags=re.MULTILINE)
        with self.assertRaisesRegex(agent.AgentError, "does not say"):
            self.update(release(agent_text=text))
        self.assert_untouched()

    def test_the_agent_names_every_setting_it_reads_and_the_install_writes_each(self) -> None:
        # Read by subscript, one that is missing is a KeyError; one the agent can do without is read with get.
        read = set(re.findall(r"""configuration\[["'](\w+)["']\]""", AGENT.read_text()))
        self.assertEqual(set(agent.CONFIGURATION_KEYS), read)
        [write] = [task for task in flatten(yaml.safe_load((TASKS / "host_agent_install.yml").read_text())) if task["name"].startswith("Write the agent's configuration")]
        self.assertLessEqual(read, set(write["vars"]["github_runner_cluster_host_agent_configuration"]))

    def test_the_install_writes_the_setting(self) -> None:
        self.assertIn('update: "{{ github_runner_cluster_host_agent_update | bool }}"', (TASKS / "host_agent_install.yml").read_text())
        self.assertIn('gh: "{{ github_runner_cluster_host_agent_gh }}"', (TASKS / "host_agent_install.yml").read_text())


if __name__ == "__main__":
    unittest.main()
