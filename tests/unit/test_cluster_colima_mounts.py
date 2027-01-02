"""Tests for the host folders a Colima VM shares: the filters that work out the list, compare it with the VM's own and find the containers a new list would cut off (plugins/filter/cluster_colima_mounts.py), and the bind mounts of the role's Compose files, which the list has to cover. The role's tasks are run in test_cluster_colima_size.py (a VM that exists) and test_runtime_autostart_vm.py (one the role creates)."""

from __future__ import annotations

import importlib.util
import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[2]
ROLE = ROOT / "roles" / "github_runner_cluster"
PLUGIN = ROOT / "plugins" / "filter" / "cluster_colima_mounts.py"
spec = importlib.util.spec_from_file_location("cluster_colima_mounts", PLUGIN)
assert spec is not None and spec.loader is not None
mounts = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mounts)

HOME = "/Users/example"
CLUSTER = f"{HOME}/.github-runner"
DEFAULTS: dict[str, Any] = yaml.safe_load((ROLE / "defaults" / "main.yml").read_text())


def wanted(*extra: Any, role: tuple[str, ...] = (CLUSTER,)) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = mounts.cluster_colima_mounts(list(role), list(extra), HOME)
    return result


def listing(*shared: dict[str, Any]) -> str:
    return json.dumps({"name": "node", "status": "Running", "cpus": 2, "memory": 1, "mounts": list(shared)}) + "\n"


WHOLE_HOME = {"location": "~", "writable": True}


class TheList(unittest.TestCase):
    def test_the_role_alone_shares_its_project_directory_and_not_the_home(self) -> None:
        self.assertEqual(wanted(), [{"path": CLUSTER, "writable": True}])

    def test_a_fleet_adds_several_folders_each_with_its_own_writable_flag(self) -> None:
        extra = [{"path": f"{HOME}/project/data", "writable": True}, {"path": f"{HOME}/project/config", "writable": False}, {"path": "/opt/example/"}]
        self.assertEqual(wanted(*extra), [{"path": CLUSTER, "writable": True}, {"path": f"{HOME}/project/config", "writable": False}, {"path": f"{HOME}/project/data", "writable": True}, {"path": "/opt/example", "writable": False}])

    def test_the_home_and_anything_above_it_are_refused(self) -> None:
        for path in (HOME, f"{HOME}/", "/Users", "/"):
            with self.subTest(path=path), self.assertRaisesRegex(mounts.AnsibleFilterError, "whole home"):
                wanted({"path": path, "writable": True})

    def test_a_path_colima_would_misread_is_refused(self) -> None:
        # colima start --mount splits on commas and colons, and expands ~ and $ (abiosoft/colima cmd/start.go and util.CleanPath).
        for path in ("relative", "~/data", f"{HOME}/a:w", f"{HOME}/a,b", f"{HOME}/$X", f"{HOME}/a/../b", f'{HOME}/"a"', f"{HOME}/a\nb", "", 7):
            with self.subTest(path=path), self.assertRaises(mounts.AnsibleFilterError):
                wanted({"path": path})

    def test_an_entry_of_another_shape_is_refused(self) -> None:
        for entry in (f"{HOME}/data", {"location": f"{HOME}/data"}, {"path": f"{HOME}/data", "writeable": True}, {"path": f"{HOME}/data", "writable": "yes"}):
            with self.subTest(entry=entry), self.assertRaisesRegex(mounts.AnsibleFilterError, "github_runner_cluster_colima_extra_mounts"):
                wanted(entry)

    def test_a_folder_inside_another_is_shared_through_it(self) -> None:
        # Colima refuses to start with overlapping mounts (checkOverlappingMounts in environment/vm/lima/yaml.go).
        self.assertEqual(wanted({"path": f"{CLUSTER}/regrade"}, {"path": CLUSTER, "writable": True}), [{"path": CLUSTER, "writable": True}])
        # A name that only starts the same is no overlap: Colima compares the paths with a slash at their end (CleanPath in util/util.go).
        self.assertEqual(wanted({"path": f"{CLUSTER}-cache"}), [{"path": CLUSTER, "writable": True}, {"path": f"{CLUSTER}-cache", "writable": False}])
        self.assertEqual(wanted({"path": f"{HOME}/data"}, {"path": f"{HOME}/data-2"}), [{"path": CLUSTER, "writable": True}, {"path": f"{HOME}/data", "writable": False}, {"path": f"{HOME}/data-2", "writable": False}])

    def test_a_writable_folder_inside_a_read_only_one_is_refused(self) -> None:
        with self.assertRaisesRegex(mounts.AnsibleFilterError, "overlap"):
            wanted({"path": f"{HOME}/data"}, {"path": f"{HOME}/data/out", "writable": True})


class ThePlan(unittest.TestCase):
    def plan(self, text: str, folders: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        result: dict[str, Any] = mounts.cluster_colima_mounts_plan(text, "node", folders or wanted(), HOME)
        return result

    def test_a_vm_that_shares_the_whole_home_differs(self) -> None:
        for shared in (WHOLE_HOME, {"location": f"{HOME}/", "writable": True}):
            with self.subTest(shared=shared):
                plan = self.plan(listing(shared))
                self.assertTrue(plan["exists"])
                self.assertEqual(plan["changes"], [f"shared folders from {HOME} (writable) to {CLUSTER} (writable)"])
                self.assertEqual(plan["arguments"], ["--mount", f"{CLUSTER}:w"])

    def test_a_vm_with_the_list_wanted_needs_nothing_whatever_the_order(self) -> None:
        folders = wanted({"path": f"{HOME}/data"})
        shared = [{"location": f"{HOME}/data/", "writable": False}, {"location": f"{CLUSTER}/", "mountPoint": f"{CLUSTER}/", "writable": True}]
        plan = self.plan(listing(*shared), folders)
        self.assertEqual((plan["changes"], plan["arguments"]), ([], ["--mount", f"{CLUSTER}:w", "--mount", f"{HOME}/data"]))

    def test_a_flag_or_a_place_in_the_guest_that_differs_is_a_change(self) -> None:
        for shared in ({"location": CLUSTER, "writable": False}, {"location": CLUSTER, "mountPoint": "/elsewhere", "writable": True}):
            with self.subTest(shared=shared):
                self.assertEqual(len(self.plan(listing(shared))["changes"]), 1)

    def test_a_profile_without_a_vm_has_everything_to_set(self) -> None:
        plan = self.plan("")
        self.assertFalse(plan["exists"])
        self.assertEqual(len(plan["changes"]), 1)


class WhatItWouldCutOff(unittest.TestCase):
    def cut(self, *binds: str, shared: dict[str, Any] = WHOLE_HOME, folders: list[dict[str, Any]] | None = None) -> list[str]:
        plan = mounts.cluster_colima_mounts_plan(listing(shared), "node", folders or wanted(), HOME)
        result: list[str] = mounts.cluster_colima_mounts_cut_off(list(binds), plan)
        return result

    def test_a_bind_from_a_folder_no_longer_shared_is_named(self) -> None:
        self.assertEqual(self.cut(f"true {HOME}/project/data", f"true {CLUSTER}/kubeconfig", f"true {CLUSTER}"), [f"{HOME}/project/data"])

    def test_the_guests_own_paths_are_not_the_shares(self) -> None:
        self.assertEqual(self.cut("true /var/run/docker.sock", "false /etc/example"), [])

    def test_a_writable_bind_in_a_folder_that_becomes_read_only_is_named(self) -> None:
        folders = wanted({"path": f"{HOME}/data"})
        self.assertEqual(self.cut(f"true {HOME}/data/out", f"false {HOME}/data/in", folders=folders), [f"{HOME}/data/out (writable)"])


class WhatAComposeFileBinds(unittest.TestCase):
    """The binds of an operator's own Compose file, read before the VM is stopped or created: no container may have them yet."""

    def binds(self, text: str) -> list[str]:
        result: list[str] = mounts.cluster_colima_compose_binds(text, "extra.yml", CLUSTER, HOME)
        return result

    def test_every_form_of_a_bind_is_found(self) -> None:
        text = """
services:
  k3s:
    volumes: ["./local:/a", "~/data:/b:ro", "${HOME}/c:/c", "$HOME/d:/d:ro,z", "${UNSET:-/srv}/e:/e", "named:/f", {type: bind, source: ../g, target: /g, read_only: true}, {type: volume, source: named, target: /h}, /anonymous]
  none: {}
volumes:
  named: {}
  disk: {driver: local, driver_opts: {type: none, o: bind, device: /Users/example/disk}}
secrets:
  key: {file: ./key}
  outside: {external: true}
configs:
  conf: {file: /Users/example/conf}
"""
        self.assertEqual(
            self.binds(text),
            [f"true {CLUSTER}/local", f"false {HOME}/data", f"true {HOME}/c", f"false {HOME}/d", "true /srv/e", f"false {HOME}/g", f"true {HOME}/disk", f"false {CLUSTER}/key", f"false {HOME}/conf"],
        )

    def test_composes_own_tags_and_an_empty_file_are_read(self) -> None:
        self.assertEqual(self.binds("services:\n  k3s:\n    volumes: !override\n      - ./x:/x\n    ports: !reset null\n"), [f"true {CLUSTER}/x"])
        self.assertEqual(self.binds(""), [])

    def test_a_source_that_cannot_be_worked_out_is_refused_by_name(self) -> None:
        with self.assertRaisesRegex(mounts.AnsibleFilterError, "extra.yml.*DATA_DIR"):
            self.binds("services: {k3s: {volumes: ['${DATA_DIR}/x:/x']}}")

    def test_one_under_the_home_that_is_not_shared_is_named_whatever_the_vm_shares_now(self) -> None:
        for text in ("", listing(WHOLE_HOME)):
            plan = mounts.cluster_colima_mounts_plan(text, "node", wanted(), HOME)
            binds = [f"true {HOME}/elsewhere", f"true {CLUSTER}/x", "true /srv/guest"]
            self.assertEqual(mounts.cluster_colima_mounts_cut_off(binds, plan, HOME), [f"{HOME}/elsewhere"])


class TheWayBack(unittest.TestCase):
    """files/colima-previous-mounts.sh, which restarts the profile with the folders the role saved."""

    def setUp(self) -> None:
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root, True)
        self.work = root / "colima-start"
        self.work.mkdir()
        for name in ("colima-previous-mounts.sh", "colima-start.sh", "colima_vm.pl"):
            shutil.copy(ROLE / "files" / name, self.work / name)
        self.calls = self.work / "calls"
        self.calls.touch()
        self.path = f"{self.work}:/usr/bin:/bin"
        colima = self.work / "colima"
        colima.write_text(f'#!/bin/sh\necho "${{COLIMA_HOME:--}} $*" >> "{self.calls}"\n')
        colima.chmod(0o755)

    def folder(self, name: str) -> Path:
        path = self.work.parent / "folders" / name
        path.mkdir(parents=True, exist_ok=True)
        return path

    def run_script(self) -> subprocess.CompletedProcess[str]:
        # As over SSH, where the PATH has neither colima nor docker.
        env = {"PATH": "/usr/bin:/bin", "HOME": str(self.work), "COLIMA_BRIDGE_PID_DIR": str(self.work / "none")}
        return subprocess.run(["/bin/bash", str(self.work / "colima-previous-mounts.sh"), "node"], env=env, capture_output=True, text=True, check=False)

    def test_it_stops_the_profile_and_starts_it_with_the_folders_saved(self) -> None:
        for home, shown in (("", "-"), ("/opt/colima-home", "/opt/colima-home")):
            with self.subTest(home=home):
                self.calls.write_text("")
                folders = [self.folder("home"), self.folder("with space"), self.folder("a, b # c")]
                (self.work / "previous-mounts-node").write_text(f'{self.path}\n{home}\n{folders[0]}:w\n{folders[1]}\n"{folders[2]}:/at:w"\n')
                result = self.run_script()
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(self.calls.read_text().splitlines(), [f"{shown} stop --profile node", f"{shown} start --profile node --activate=false --mount {folders[0]}:w --mount {folders[1]} --mount \"{folders[2]}:/at:w\""])

    def test_a_folder_that_cannot_be_put_back_is_refused_before_anything_stops(self) -> None:
        here = self.folder("here")
        file = self.work / "file"
        file.touch()
        for line in ("relative:w", str(self.work / "missing") + ":w", str(file), f'"{here}', ""):
            with self.subTest(line=line):
                (self.work / "previous-mounts-node").write_text(f"{self.path}\n\n{here}:w\n{line}\n")
                self.assertEqual(self.run_script().returncode, 2)
                self.assertEqual(self.calls.read_text(), "")

    def test_the_watchdog_leaves_the_profile_alone_while_it_runs_and_has_it_back_after(self) -> None:
        hold = self.work.parent / "colima-watchdog-node" / "state" / "stopped-until"
        hold.parent.mkdir(parents=True)
        (self.work / "previous-mounts-node").write_text(f"{self.path}\n\n{self.folder('x')}:w\n")
        (self.work / "colima").write_text(f'#!/bin/sh\n[ "$(cat "{hold}")" -gt "$(date +%s)" ] && echo held >> "{self.calls}"\n')
        # Nothing there, a time that has run out, one that is no time, and one a person set for longer.
        for before in (None, "1\n", "tomorrow\n", "99999999999\n"):
            with self.subTest(before=before):
                self.calls.write_text("")
                hold.unlink(missing_ok=True)
                if before is not None:
                    hold.write_text(before)
                self.assertEqual(self.run_script().returncode, 0)
                self.assertEqual(self.calls.read_text().splitlines(), ["held", "held"])
                self.assertEqual(hold.read_text() if hold.exists() else None, before)

    def test_nothing_is_stopped_when_nothing_was_saved(self) -> None:
        for saved in (None, "", "/usr/bin:/bin\n/opt/colima-home\n"):
            with self.subTest(saved=saved):
                if saved is not None:
                    (self.work / "previous-mounts-node").write_text(saved)
                self.assertEqual(self.run_script().returncode, 2)
                self.assertEqual(self.calls.read_text(), "")

    def test_a_folder_colima_could_not_be_given_again_is_named(self) -> None:
        plan = mounts.cluster_colima_mounts_plan(listing({"location": "/a:b", "writable": True}, {"location": "/c$d", "writable": True}, {"location": "/e", "writable": True}), "node", wanted(), HOME)
        self.assertEqual(plan["unrestorable"], ["/a:b", "/c$d"])

    def test_what_the_vm_shares_now_is_given_as_colima_takes_it(self) -> None:
        for shared, expected in (([WHOLE_HOME], [f"{HOME}:w"]), ([{"location": "/a/", "mountPoint": "/b/", "writable": True}], ["/a:/b:w"]), ([{"location": "/a, b", "writable": True}], ['"/a, b:w"']), ([], ["none"])):
            with self.subTest(shared=shared):
                self.assertEqual(mounts.cluster_colima_mounts_plan(listing(*shared), "node", wanted(), HOME)["previous"], expected)


class TheRolesOwnBinds(unittest.TestCase):
    def test_every_bind_of_the_compose_files_is_relative_to_a_shared_directory_or_the_guests_own(self) -> None:
        # Relative sources are under the directory the Compose project is in, which the list shares; the Docker socket is the VM's.
        files = [*sorted((ROLE / "files").glob("docker-compose*.yml")), ROLE / "templates" / "docker-compose.role-actuator.yml.j2", ROLE / "templates" / "headscale" / "docker-compose.yml.j2"]
        sources = [match for file in files for match in re.findall(r"^\s+- ([./~$][^:\s]*):/", file.read_text(), re.M)]
        self.assertIn("./kubeconfig", sources)
        self.assertEqual([source for source in sources if not source.startswith("./") and source != "/var/run/docker.sock"], [])

    def test_the_settings_are_in_the_readme_and_change_no_running_vm_by_default(self) -> None:
        self.assertEqual((DEFAULTS["github_runner_cluster_colima_extra_mounts"], DEFAULTS["github_runner_cluster_colima_mounts_apply"]), ([], False))
        readme = (ROLE / "README.md").read_text()
        for name in ("github_runner_cluster_colima_extra_mounts", "github_runner_cluster_colima_mounts_apply"):
            self.assertIn(f"`{name}`", readme)


if __name__ == "__main__":
    unittest.main()
