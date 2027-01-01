"""Tests for the host agent taking up a new release: only where both its install and its published state say so, only from this repository's release, only signed by a key the installed release trusts, only forwards, and leaving the current install whole whenever anything about the download is wrong."""

from __future__ import annotations

import io
import json
import shutil
import tarfile
import tempfile
import unittest
import urllib.error
from email.message import Message
from pathlib import Path
from typing import Any
from unittest import mock

from release_signing_support import make_key, sign, signers_line
from test_host_agent import AGENT, DEFAULTS, TASKS, agent

SETTING = "github_runner_cluster_host_agent_update"
ROLE_FILES = "roles/github_runner_cluster/files/host_agent"


def release(version: str = "1.3.0", agent_text: str | None = None, extra: list[tarfile.TarInfo] | None = None, manifest: str | None = None, signers: str | None = "# the release's own signers\n") -> bytes:
    """A collection archive as the release workflow builds it, holding what the agent takes up."""
    files = {
        "MANIFEST.json": json.dumps({"collection_info": {"version": manifest or version}}),
        f"{ROLE_FILES}/agent.py": AGENT.read_text() if agent_text is None else agent_text,
        f"{ROLE_FILES}/callback_plugins/host_agent_report.py": "# new callback\n",
        "playbooks/host_agent.yml": "[]\n",
    }
    if signers is not None:
        files[agent.RELEASE_SIGNERS] = signers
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
        self.key = make_key(self.directory, "trusted")
        self.signers = self.directory / "collections" / "ansible_collections" / "exadev" / "github_runner" / agent.RELEASE_SIGNERS
        self.signers.parent.mkdir(parents=True)
        self.signers.write_text("# a comment\n" + signers_line(self.key))
        self.configuration = {"collection_version": "1.2.3", "collections_path": str(self.directory / "collections"), "playbook": "old", "update": True}
        (self.directory / "configuration.json").write_text(json.dumps(self.configuration))
        self.urls: list[str] = []

    def update(self, archive: bytes, version: str = "1.3.0", trusted: list[str] | None = None, signature: bytes | None = None) -> None:
        """Update from archive, signed by the trusted key unless signature is given."""
        signed = sign(archive, self.key) if signature is None else signature

        def fetch(url: str) -> bytes:
            self.urls.append(url)
            return signed if url.endswith(".sig") else archive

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
        url = "https://github.com/ExaDev/github-runner/releases/download/v1.3.0/exadev-github_runner-1.3.0.tar.gz"
        self.assertEqual(self.urls, [url, f"{url}.sig"])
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
        cases = {
            "another version": (release(manifest="1.4.0"), not_that_release),
            "not an archive": (b"<html>", "ReadError"),
            "a link": (release(extra=[link]), leads_outside),
            "a path outside": (release(extra=[outside]), leads_outside),
            "no signers for the release after it": (release(signers=None), not_that_release),
            "an agent that needs another configuration": (release(agent_text=AGENT.read_text().replace("CONFIGURATION_PROTOCOL = 1", "CONFIGURATION_PROTOCOL = 2")), "a configuration only site.yml writes"),
            "an agent that does not start": (release(agent_text="CONFIGURATION_PROTOCOL = 1\nraise SystemExit(3)\n"), "does not start on this host"),
        }
        for name, (archive, reason) in cases.items():
            with self.subTest(name), self.assertRaisesRegex(agent.AgentError, reason):
                self.update(archive)
            self.assert_untouched()
        with self.assertRaisesRegex(agent.AgentError, "changed by another user"):
            self.update(release(), trusted=["writable"])
        self.assert_untouched()

    def test_a_release_the_installed_signers_did_not_sign_is_never_unpacked(self) -> None:
        other, archive = make_key(self.directory, "other"), release()
        own_signers = release(signers=signers_line(other))
        cases = {
            "another key": (archive, sign(archive, other)),
            "another key, which the download itself trusts": (own_signers, sign(own_signers, other)),
            "a signature of another file": (archive, sign(release(agent_text="# other\n"), self.key)),
            "a signature made for another use": (archive, sign(archive, self.key, namespace="file")),
            "no signature in the file": (archive, b""),
            "something else in its place": (archive, b"<html>"),
        }
        for name, (download, signature) in cases.items():
            with self.subTest(name), mock.patch.object(agent, "unpack") as unpack, self.assertRaisesRegex(agent.AgentError, "not signed by a key"):
                self.update(download, signature=signature)
            unpack.assert_not_called()
            self.assert_untouched()

    def test_a_release_with_no_signature_is_refused(self) -> None:
        def fetch(url: str) -> bytes:
            if url.endswith(".sig"):
                raise urllib.error.HTTPError(url, 404, "Not Found", Message(), None)
            return release()

        with self.assertRaisesRegex(agent.AgentError, "release 1.3.0 has no signature"):
            agent.update(self.configuration, "1.3.0", self.directory, fetch=fetch, trusted=lambda _: [])
        self.assert_untouched()

    def test_a_signed_release_served_as_another_is_refused(self) -> None:
        with self.assertRaisesRegex(agent.AgentError, "not that release"):
            self.update(release("1.2.9"))
        self.assert_untouched()

    def test_an_install_that_trusts_no_key_takes_up_nothing(self) -> None:
        for name, text in (("only comments", "# no key yet\n"), ("another principal", signers_line(self.key, principal="someone@example.com"))):
            self.signers.write_text(text)
            with self.subTest(name), self.assertRaisesRegex(agent.AgentError, "not signed by a key"):
                self.update(release())
            self.assert_untouched()
        self.signers.unlink()
        with self.assertRaisesRegex(agent.AgentError, "no release signers"):
            self.update(release())
        self.assert_untouched()

    def test_the_next_release_is_checked_against_the_signers_of_the_one_taken_up(self) -> None:
        following = make_key(self.directory, "following")
        self.update(release(signers=signers_line(following)))
        self.configuration = self.written()
        later = release("1.4.0")
        with self.assertRaisesRegex(agent.AgentError, "not signed by a key"):
            self.update(later, "1.4.0")
        self.update(later, "1.4.0", signature=sign(later, following))
        self.assertEqual(self.written()["collection_version"], "1.4.0")

    def test_root_runs_no_ssh_keygen_another_user_could_change(self) -> None:
        planted = self.directory / "ssh-keygen"
        planted.write_text("#!/bin/sh\nexit 0\n")
        planted.chmod(0o777)
        for path in (planted, self.directory / "absent"):
            with self.subTest(path.name), mock.patch.object(agent, "SSH_KEYGEN", str(path)), self.assertRaisesRegex(agent.AgentError, "signature cannot be checked"):
                self.update(release(), signature=b"")
            self.assert_untouched()

    def test_the_install_places_the_signers_where_the_agent_reads_them(self) -> None:
        self.assertTrue((TASKS.parents[2] / agent.RELEASE_SIGNERS).is_file())
        self.assertIn("- {src: files, dest: roles/github_runner_cluster/}", (TASKS / "host_agent_install.yml").read_text())

    def test_the_install_writes_the_setting(self) -> None:
        self.assertIn('update: "{{ github_runner_cluster_host_agent_update | bool }}"', (TASKS / "host_agent_install.yml").read_text())


if __name__ == "__main__":
    unittest.main()
