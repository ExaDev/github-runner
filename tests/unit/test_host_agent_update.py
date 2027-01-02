"""Tests for the host agent taking up a new release: only where both its install and its published state say so, only from this repository's release, only forwards, and leaving the current install whole whenever anything about the download is wrong."""

from __future__ import annotations

import io
import json
import shutil
import tarfile
import tempfile
import unittest
from pathlib import Path
from typing import Any

from test_host_agent import AGENT, DEFAULTS, TASKS, agent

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
        self.configuration = {"collection_version": "1.2.3", "collections_path": "old", "playbook": "old", "update": True}
        (self.directory / "configuration.json").write_text(json.dumps(self.configuration))
        self.urls: list[str] = []

    def update(self, archive: bytes, version: str = "1.3.0", trusted: list[str] | None = None) -> None:
        def fetch(url: str) -> bytes:
            self.urls.append(url)
            return archive

        agent.update(self.configuration, version, self.directory, fetch=fetch, trusted=lambda _: trusted or [])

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
        self.assertEqual(self.urls, ["https://github.com/ExaDev/github-runner/releases/download/v1.3.0/exadev-github_runner-1.3.0.tar.gz"])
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
        cases = {
            "another version": release(manifest="1.4.0"),
            "not an archive": b"<html>",
            "a link": release(extra=[link]),
            "a path outside": release(extra=[outside]),
            "an agent that needs another configuration": release(agent_text=AGENT.read_text().replace(f"CONFIGURATION_PROTOCOL = {agent.CONFIGURATION_PROTOCOL}", "CONFIGURATION_PROTOCOL = 0")),
            "an agent that does not start": release(agent_text=f"CONFIGURATION_PROTOCOL = {agent.CONFIGURATION_PROTOCOL}\nraise SystemExit(3)\n"),
        }
        for name, archive in cases.items():
            with self.subTest(name), self.assertRaises(agent.AgentError):
                self.update(archive)
            self.assert_untouched()
        with self.assertRaises(agent.AgentError):
            self.update(release(), trusted=["writable"])
        self.assert_untouched()

    def test_the_install_writes_the_setting(self) -> None:
        self.assertIn('update: "{{ github_runner_cluster_host_agent_update | bool }}"', (TASKS / "host_agent_install.yml").read_text())


if __name__ == "__main__":
    unittest.main()
