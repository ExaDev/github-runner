"""Checks that CI installs collections without a live Galaxy, and that the installs which do reach a Galaxy server run without the server response cache.

ansible/requirements.yml is the one list of collections, each pinned to a git commit. CI installs it through .github/actions/install-collections and bootstrap.sh installs it on a user's machine, so a Galaxy outage fails neither. scripts/reconcile.sh runs in a fleet's cluster on the fleet's own requirements, which may resolve from Galaxy: ansible-core's _call_galaxy (ansible/galaxy/api.py) writes an empty cache entry before it sends a request, and fills it only when the request succeeds. The call is retried on a 429, 502 or 520, and the retry finds the empty entry, which is unexpired, and fails with "Missing expected 'results' in ansible-galaxy cache". --no-cache leaves the cache out, so the retry asks the server again.
"""

from __future__ import annotations

import io
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from urllib.error import HTTPError

from ansible.errors import AnsibleError
from ansible.galaxy import api

ROOT = Path(__file__).resolve().parents[2]
# Any command that fetches collections or roles, however ansible-galaxy is spelled on the line.
INSTALL = re.compile(r"ansible-galaxy[\"']?\s+(?:(?:collection|role)\s+)?(?:install|download)\b(?P<args>[^\n]*)")
ACTION = ".github/actions/install-collections/action.yml"
# Resolves a fleet's own requirements.
RUNTIME = {"scripts/reconcile.sh"}
LIST = "ansible/requirements.yml"
FLOOR = ".github/collections-kubernetes-core-floor.yml"


def install_lines() -> list[tuple[str, str]]:
    """Every ansible-galaxy install or download in the workflows, actions, shell scripts, Dockerfiles and release configuration: (file, arguments)."""
    patterns = (".github/**/*.yml", "*.sh", "scripts/**/*.sh", "tests/**/*.sh", "tests/**/*.yml", "**/Dockerfile", ".releaserc.json")
    files = sorted({path for pattern in patterns for path in ROOT.glob(pattern) if "node_modules" not in path.parts and "collections" not in path.relative_to(ROOT).parts[:-1]})
    return [(str(path.relative_to(ROOT)), match.group("args")) for path in files for match in INSTALL.finditer(path.read_text())]


def pins(name: str) -> dict[str, str]:
    """A pins file as {collection: release}, from the tag comment beside each commit."""
    text = (ROOT / name).read_text()
    entries = re.findall(r"- name: https://github\.com/ansible-collections/(\S+?)\.git(?:[ \t]+#[^\n]*)?\n\s+type: git\n\s+version: [0-9a-f]{40}  # ([0-9.]+)", text)
    assert len(entries) == text.count("- name:"), f"{name}: every entry is a GitHub repository pinned to a commit, with its release in a comment"
    return dict(entries)


def release(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in version.split("."))


class GalaxyInstallTest(unittest.TestCase):
    def test_direct_installs_take_the_pinned_list_and_nothing_from_galaxy(self) -> None:
        lines = install_lines()
        self.assertIn(ACTION, [path for path, _ in lines])
        for path, args in lines:
            with self.subTest(path=path, args=args):
                if path in RUNTIME:
                    self.assertIn("--no-cache", args.split())
                elif path == "bootstrap.sh":
                    self.assertIn("--no-deps", args.split())
                    self.assertIn(LIST, args.split())
                elif path != ACTION:
                    # A locally built tarball, without the dependencies that would be resolved from Galaxy.
                    self.assertIn('"$tarball"', args)
                    self.assertIn("--no-deps", args.split())
                else:
                    self.assertIn("--no-deps", args.split())

    def test_the_collections_are_listed_once(self) -> None:
        sources = [*ROOT.glob("*.yml"), *ROOT.glob(".github/**/*.yml"), *ROOT.glob("ansible/*.yml")]
        listing = {str(path.relative_to(ROOT)) for path in sources if "github.com/ansible-collections/" in path.read_text()}
        self.assertEqual(listing, {LIST, FLOOR})
        self.assertIn(f"default: {LIST}\n", (ROOT / ACTION).read_text())

    def test_the_check_sees_each_way_of_writing_a_direct_install(self) -> None:
        for line in ('ansible-galaxy collection install kubernetes.core', '"${venv}/bin/ansible-galaxy" collection install -r x.yml', "ansible-galaxy install -r x.yml", "ansible-galaxy role install x", "ansible-galaxy collection download x"):
            with self.subTest(line=line):
                self.assertIsNotNone(INSTALL.search(line))

    def test_ansible_lint_installs_nothing(self) -> None:
        # Without --offline, ansible-lint installs the collections galaxy.yml depends on from Galaxy by itself.
        runs = re.findall(r"run: ansible-lint (.*)", (ROOT / ".github" / "workflows" / "ci.yml").read_text())
        self.assertEqual(len(runs), 1)
        self.assertIn("--offline", runs[0].split())

    def test_the_pins_satisfy_the_requirements_and_the_floor_is_galaxy_ymls(self) -> None:
        current = pins(LIST)
        galaxy = (ROOT / "galaxy.yml").read_text()
        required = dict(re.findall(r'^  (\w+\.\w+): ">=([0-9.]+)"', galaxy, re.M))
        self.assertGreater(len(required), 0)
        for name, floor in required.items():
            with self.subTest(name=name):
                self.assertGreaterEqual(release(current[name]), release(floor))
        self.assertEqual(pins(FLOOR), {"kubernetes.core": required["kubernetes.core"]})

    def call_after_one_bad_gateway(self, no_cache: bool) -> tuple[list[str], BaseException | None]:
        """Call the Galaxy API through ansible-core's own _call_galaxy, whose first request answers 502: the requests it sent, and what it raised (None when it succeeded)."""
        calls: list[str] = []

        def open_url(url: str, **_: object) -> io.BytesIO:
            calls.append(url)
            if len(calls) == 1:
                raise HTTPError(url, 502, "Bad Gateway", {}, io.BytesIO(b"{}"))  # type: ignore[arg-type]
            return io.BytesIO(b'{"name": "example"}')

        with tempfile.TemporaryDirectory() as cache, mock.patch.object(api, "open_url", open_url), mock.patch.object(api.C, "GALAXY_CACHE_DIR", cache), mock.patch("ansible.module_utils.api.time.sleep"):
            server = api.GalaxyAPI(mock.MagicMock(), "galaxy", "https://galaxy.example/api/", no_cache=no_cache)
            try:
                server._call_galaxy("https://galaxy.example/api/v3/collections/example/example/", cache=True)
            # What it raised is the result under test: a KeyError on older ansible-core, an AnsibleError wrapping it on newer.
            except (KeyError, AnsibleError) as error:
                return calls, error
        return calls, None

    def test_without_the_cache_a_retried_request_is_sent_again(self) -> None:
        calls, error = self.call_after_one_bad_gateway(no_cache=True)
        self.assertIsNone(error)
        self.assertEqual(len(calls), 2)

    def test_with_the_cache_a_retried_request_reads_the_empty_entry(self) -> None:
        # The behaviour --no-cache exists to avoid: the retry sends nothing and fails on the entry the failed request left. When an ansible-core release stops caching a failed request, this fails and the flag and this test can go.
        calls, error = self.call_after_one_bad_gateway(no_cache=False)
        self.assertEqual(len(calls), 1)
        self.assertIsNotNone(error)
        self.assertIn("results", str(error))

if __name__ == "__main__":
    unittest.main()
