"""Tests for how the cluster role bounds a Colima node's image and snapshot storage by the space its host can back (tasks/colima_storage.yml): the filter that derives the kubelet's image GC and eviction thresholds from the host's figures and refuses a disk it cannot bound (plugins/filter/cluster_colima.py), the .env that carries them (templates/env.j2) and the kubelet drop-in the entrypoint writes from them (files/k3s/node-entrypoint.sh)."""

from __future__ import annotations

import base64
import importlib.util
import json
import math
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import ModuleType
from typing import Any, Iterator

import yaml

ROOT = Path(__file__).resolve().parents[2]
ROLE = ROOT / "roles" / "github_runner_cluster"
ENTRYPOINT = ROLE / "files" / "k3s" / "node-entrypoint.sh"
KUBELET_CONFIG_COMPOSE = ROLE / "files" / "docker-compose.kubelet-config.yml"
ANSIBLE_PLAYBOOK = os.environ.get("ANSIBLE_PLAYBOOK", "ansible-playbook")
DEFAULTS: dict[str, Any] = yaml.safe_load((ROLE / "defaults" / "main.yml").read_text())
KIB = 1024
MIB = 1024**2
GIB = 1024**3


def load_filter(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(f"{name}_filters", ROOT / "plugins" / "filter" / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


colima = load_filter("cluster_colima")


def ansible_env() -> dict[str, str]:
    return {**os.environ, "ANSIBLE_COLLECTIONS_PATH": str(ROOT / "playbooks" / "collections"), "ANSIBLE_LOCALHOST_WARNING": "false", "ANSIBLE_INVENTORY_UNPARSED_WARNING": "false", "ANSIBLE_RETRY_FILES_ENABLED": "false"}


def guest_df(size: int, used: int, root_reserved: int) -> str:
    """What `df -B1 --output=source,size,used,avail <Docker root>` prints inside the VM: available leaves out the blocks ext4 reserves for root."""
    return f"Filesystem             1B-blocks         Used        Avail\n/dev/vdb1 {size} {used} {size - used - root_reserved}\n"


def host_df(available_kib: int) -> str:
    """What macOS's `df -P -k <disks directory>` prints on the host."""
    return f"Filesystem   1024-blocks      Used Available Capacity  Mounted on\n/dev/disk3s5   971350180 900000000 {available_kib}    98%    /System/Volumes/Data\n"


def disk_du(allocated_kib: int) -> str:
    """What `du -k <datadisk>` prints: the blocks the sparse file holds, not its size."""
    return f"{allocated_kib}\t/Users/node/.colima/_lima/_disks/colima/datadisk\n"


# The incident's figures: a guest filesystem of 118 GiB (6 GiB of it reserved for root by mkfs.ext4) holding 63.7 GiB, a datadisk that holds 64 GiB of the host's disk, and 20 GiB free on the host.
CAPACITY = 118 * GIB
ROOT_RESERVED = 6 * GIB
USED = int(63.7 * GIB)


def storage(used: int = USED, allocated_gib: int = 64, free_gib: int = 20, reserve: Any = 3, discard: str = "4294966784\n", applied: Any = "") -> dict[str, Any]:
    return colima.cluster_colima_storage(guest_df(CAPACITY, used, ROOT_RESERVED), disk_du(allocated_gib * GIB // KIB), host_df(free_gib * GIB // KIB), reserve, discard, applied)


def middle(backed_gib: int) -> int:
    """A new ceiling: what the host backs at the geometric middle of the kubelet's GC band (80/85), rounded down."""
    return math.floor(backed_gib * math.sqrt(80 / 85))


class StorageCeilingTest(unittest.TestCase):
    def test_the_ceiling_is_what_the_datadisk_holds_and_the_host_has_free_less_the_reserve_within_the_gc_band(self) -> None:
        # 64 GiB held by the datadisk + 20 GiB free - 3 GiB reserve: the host backs 81 GiB, not the 112 GiB the guest filesystem can hold; the ceiling sits at the band's middle below it.
        result = storage()
        self.assertEqual((result["ceiling_gib"], result["kept"], middle(81)), (78, False, 78))

    def test_the_rendered_kubelet_config_rescales_the_kubelets_own_thresholds_to_the_ceiling(self) -> None:
        env = storage()["kubelet_env"]
        ceiling = 78 * GIB
        # The kubelet's defaults (85 and 80 per cent) of the ceiling, plus the root-reserved blocks the kubelet counts as used, as whole per cent of the filesystem.
        self.assertEqual(env["K3S_IMAGE_GC_HIGH_PERCENT"], str(math.floor((0.85 * ceiling + ROOT_RESERVED) * 100 / CAPACITY)))
        self.assertEqual(env["K3S_IMAGE_GC_LOW_PERCENT"], str(math.floor((0.80 * ceiling + ROOT_RESERVED) * 100 / CAPACITY)))
        self.assertEqual((env["K3S_IMAGE_GC_HIGH_PERCENT"], env["K3S_IMAGE_GC_LOW_PERCENT"]), ("61", "57"))
        # k3s's own hard eviction (5 per cent) of the ceiling: available below the usable size less 95 per cent of the ceiling, rounded up to a MiB.
        self.assertEqual(env["K3S_EVICTION_AVAILABLE"], f"{math.ceil((CAPACITY - ROOT_RESERVED - 0.95 * ceiling) / MIB)}Mi")
        self.assertEqual(sorted(env), ["K3S_EVICTION_AVAILABLE", "K3S_IMAGE_GC_HIGH_PERCENT", "K3S_IMAGE_GC_LOW_PERCENT"])

    def test_a_host_that_backs_the_whole_guest_filesystem_needs_no_kubelet_config(self) -> None:
        result = storage(free_gib=200)
        self.assertEqual((result["ceiling_gib"], result["kubelet_env"]), (None, {}))

    def test_thresholds_never_exceed_the_kubelets_and_k3s_own(self) -> None:
        # A ceiling kept at the whole usable size would otherwise give thresholds above the defaults, the root-reserved blocks being added on.
        env = storage(free_gib=60, applied=112)["kubelet_env"]
        self.assertEqual((env["K3S_IMAGE_GC_HIGH_PERCENT"], env["K3S_IMAGE_GC_LOW_PERCENT"]), ("85", "80"))
        self.assertEqual(env["K3S_EVICTION_AVAILABLE"], f"{math.ceil(CAPACITY * 5 / 100 / MIB)}Mi")

    def test_the_ceiling_does_not_move_with_the_nodes_own_growth(self) -> None:
        # The node writing 10 GiB more moves 10 GiB from the host's free space into the datadisk: the sum, and so the ceiling, stays.
        self.assertEqual(storage(allocated_gib=74, free_gib=10, used=int(73.7 * GIB))["kubelet_env"], storage()["kubelet_env"])

    def test_an_applied_ceiling_survives_the_host_moving_a_little_either_way(self) -> None:
        # Backed 79 to 82 GiB: 78 is no more than that and no less than 80/85 of it.
        for free in (18, 19, 20, 21):
            with self.subTest(free_gib=free):
                result = storage(free_gib=free, applied=78)
                self.assertEqual((result["ceiling_gib"], result["kept"]), (78, True))

    def test_an_applied_ceiling_the_host_no_longer_backs_is_lowered(self) -> None:
        result = storage(free_gib=15, applied=81)
        self.assertEqual((result["ceiling_gib"], result["kept"]), (middle(76), False))

    def test_an_applied_ceiling_far_below_what_the_host_backs_is_raised(self) -> None:
        # 81 is below 80/85 of the 101 GiB now backed, so the slack is wider than the kubelet's own band.
        result = storage(free_gib=40, applied=81)
        self.assertEqual((result["ceiling_gib"], result["kept"]), (middle(101), False))

    def test_an_applied_ceiling_is_kept_once_the_host_backs_the_whole_filesystem_if_within_the_band(self) -> None:
        result = storage(free_gib=60, applied=108)
        self.assertEqual((result["ceiling_gib"], result["kept"]), (108, True))


class ImageAgeTest(unittest.TestCase):
    def figures(self, free_gib: int) -> dict[str, str]:
        return colima.cluster_colima_storage(guest_df(CAPACITY, USED, ROOT_RESERVED), disk_du(64 * GIB // KIB), host_df(free_gib * GIB // KIB), 3, "1", "", "24h")["kubelet_env"]

    def test_the_age_is_set_whether_or_not_the_host_needs_a_ceiling(self) -> None:
        self.assertEqual(self.figures(200), {"K3S_IMAGE_MAXIMUM_GC_AGE": "24h"})
        self.assertEqual(self.figures(20), {**storage()["kubelet_env"], "K3S_IMAGE_MAXIMUM_GC_AGE": "24h"})

    def test_the_role_passes_its_age_to_the_derivation(self) -> None:
        self.assertIn("github_runner_cluster_colima_image_maximum_gc_age) }}", (ROLE / "tasks" / "colima_storage.yml").read_text())


class StoragePreflightTest(unittest.TestCase):
    def test_an_oversized_disk_whose_freed_blocks_cannot_return_to_the_host_is_refused(self) -> None:
        # The guest can hold 112 GiB, more than the 81 GiB the host can back, and a disk without discard keeps every block the guest ever wrote.
        with self.assertRaisesRegex(colima.AnsibleFilterError, r"112 GiB.*81 GiB.*cannot discard"):
            storage(discard="0\n")

    def test_a_disk_without_discard_that_the_host_backs_whole_is_accepted(self) -> None:
        self.assertIsNone(storage(free_gib=200, discard="0\n")["ceiling_gib"])

    def test_a_host_below_its_reserve_is_refused(self) -> None:
        with self.assertRaisesRegex(colima.AnsibleFilterError, r"2 GiB free.*reserve of 3 GiB"):
            storage(free_gib=2)

    def test_a_ceiling_too_small_for_distinct_gc_thresholds_is_refused(self) -> None:
        with self.assertRaisesRegex(colima.AnsibleFilterError, r"image-gc-low-threshold"):
            storage(allocated_gib=1, free_gib=4, used=GIB)

    def test_figures_that_are_not_what_the_commands_print_are_refused(self) -> None:
        with self.assertRaisesRegex(colima.AnsibleFilterError, r"df"):
            colima.cluster_colima_storage("nonsense", disk_du(1), host_df(1), 3, "1", "")
        with self.assertRaisesRegex(colima.AnsibleFilterError, r"reserve"):
            storage(reserve="lots")


class DataDiskPathTest(unittest.TestCase):
    def setUp(self) -> None:
        self.work = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.work)

    def datadisk(self, colima_home: str, profile: str) -> str:
        output = self.work / "datadisk"
        variables = {"storage_home": "/Users/node", "datadisk_output": str(output), "github_runner_cluster_runtime_colima_home": colima_home, "github_runner_cluster_effective_runtime": {"kind": "colima", "colima_profile": profile}}
        result = subprocess.run([ANSIBLE_PLAYBOOK, str(ROOT / "tests" / "colima_datadisk" / "render.yml"), "-e", json.dumps(variables)], capture_output=True, text=True, check=False, cwd=self.work, env=ansible_env())
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return output.read_text()

    def test_the_data_disk_is_in_the_profiles_colima_home(self) -> None:
        # An empty home is what tasks/runtime.yml publishes for Colima's own default, ~/.colima.
        for home, profile, path in (("", "default", "/Users/node/.colima/_lima/_disks/colima/datadisk"), ("", "node", "/Users/node/.colima/_lima/_disks/colima-node/datadisk"), ("/Users/node/.colima-node", "default", "/Users/node/.colima-node/_lima/_disks/colima/datadisk")):
            with self.subTest(home=home, profile=profile):
                self.assertEqual(self.datadisk(home, profile), path)

    def test_no_path_is_built_from_the_colima_home_that_is_empty_for_the_default(self) -> None:
        # github_runner_cluster_runtime_colima_home is for COLIMA_HOME, set only when it is not empty; a path begins with github_runner_cluster_runtime_colima_dir.
        joined = re.compile(r"runtime_colima_home\s*(?:\}\}\s*/|~\s*['\"]/)")
        sources = sorted(path for suffix in ("*.yml", "*.j2") for path in (ROOT / "roles").rglob(suffix))
        self.assertTrue(sources)
        self.assertEqual([f"{path.relative_to(ROOT)}: {match.group(0)}" for path in sources for match in joined.finditer(path.read_text())], [])


class AppliedCeilingReadTest(unittest.TestCase):
    def setUp(self) -> None:
        self.work = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.work)

    def test_the_task_reads_whatever_env_the_host_has(self) -> None:
        tasks = yaml.safe_load((ROLE / "tasks" / "colima_storage.yml").read_text())
        block = next(task["block"] for task in tasks if "block" in task)
        task = next(task for task in block if task["name"] == "Work out the ceiling and the kubelet's thresholds for it")
        playbook = self.work / "ceiling.yml"
        output = self.work / "storage.json"
        write = {"name": "Write the result", "ansible.builtin.copy": {"content": "{{ github_runner_cluster_colima_storage | to_json }}", "dest": str(output), "mode": "0600"}}
        playbook.write_text(yaml.safe_dump([{"name": "Run the role's ceiling task", "hosts": "localhost", "connection": "local", "gather_facts": False, "tasks": [task, write]}], width=10000))
        common = {"github_runner_cluster_colima_image_maximum_gc_age": "24h", "github_runner_cluster_colima_storage_guest": {"stdout": guest_df(CAPACITY, USED, ROOT_RESERVED)}, "github_runner_cluster_colima_storage_disk": {"stdout": disk_du(64 * GIB // KIB)}, "github_runner_cluster_colima_storage_host": {"stdout": host_df(20 * GIB // KIB)}, "github_runner_cluster_colima_storage_discard": {"stdout": "4294966784"}, "github_runner_cluster_colima_disk_reserve_gib": 3}
        for name, env, kept in (("missing", None, False), ("empty", "", False), ("without the line", "K3S_NODE_NAME=node1\n", False), ("with the line", "K3S_NODE_NAME=node1\nK3S_STORAGE_CEILING_GIB=78\nK3S_ROLE=server\n", True)):
            with self.subTest(env=name):
                variables = {**common, "github_runner_cluster_colima_storage_env": {} if env is None else {"content": base64.b64encode(env.encode()).decode()}}
                result = subprocess.run([ANSIBLE_PLAYBOOK, str(playbook), "-e", json.dumps(variables)], capture_output=True, text=True, check=False, cwd=self.work, env=ansible_env())
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertEqual(json.loads(output.read_text())["kept"], kept)

    def test_no_role_takes_a_regex_back_reference(self) -> None:
        # How many backslashes regex_search needs for a back-reference inside a task's arguments depends on the version of ansible-core; regex_findall with one group needs none.
        back_reference = re.compile(r"regex_search\([^\n]*['\"]\\+(?:\d|g<)")
        sources = sorted(path for suffix in ("*.yml", "*.j2") for folder in ("roles", "playbooks") for path in (ROOT / folder).rglob(suffix) if "collections" not in path.parts)
        self.assertTrue(sources)
        self.assertEqual([f"{path.relative_to(ROOT)}: {match.group(0)}" for path in sources for match in back_reference.finditer(path.read_text())], [])


def tasks_in(node: Any, no_log: bool = False) -> Iterator[tuple[dict[str, Any], bool]]:
    """Every task of a task file or playbook, with whether its output is hidden, by itself or by a block or play around it."""
    for item in node if isinstance(node, list) else []:
        hidden = bool(item.get("no_log", no_log))
        yield item, hidden
        for key in ("block", "rescue", "always", "pre_tasks", "tasks", "post_tasks", "handlers"):
            yield from tasks_in(item.get(key), hidden)


class NodeEnvironmentOutputTest(unittest.TestCase):
    def test_every_task_that_reads_or_writes_the_nodes_env_hides_its_output(self) -> None:
        # .env holds the cluster's join token and the mesh key, which -v (a read) and --diff (a write) would print.
        found, shown = 0, []
        for path in sorted([*(ROOT / "roles").rglob("*.yml"), *(ROOT / "playbooks").glob("*.yml")]):
            if not {"tasks", "handlers", "playbooks"} & set(path.relative_to(ROOT).parts):
                continue
            for task, hidden in tasks_in(yaml.load(path.read_text(), Loader=TaggedLoader)):
                sources = [str(value.get("src", "")) for value in task.values() if isinstance(value, dict)]
                if any(source.endswith("/.env") or source == "env.j2" for source in sources):
                    found += 1
                    if not hidden:
                        shown.append(f"{path.relative_to(ROOT)}: {task.get('name')}")
        self.assertTrue(found)
        self.assertEqual(shown, [])


class TaggedLoader(yaml.SafeLoader):
    """Loads Ansible's tagged values (!vault, !unsafe) as nothing: only the tasks' shape is read."""


TaggedLoader.add_multi_constructor("!", lambda loader, suffix, node: None)


def function_source(name: str) -> str:
    match = re.search(rf"^{name}\(\) \{{\n.*?^\}}\n", ENTRYPOINT.read_text(), re.MULTILINE | re.DOTALL)
    assert match is not None, f"{name} is not defined in node-entrypoint.sh"
    return match.group(0)


class KubeletDropInTest(unittest.TestCase):
    def setUp(self) -> None:
        self.work = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.work)
        self.config = self.work / "agent" / "etc" / "kubelet.conf.d" / "50-github-runner-storage.conf"

    def write(self, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
        script = f"kubelet_storage_config={self.config}\n" + function_source("write_kubelet_storage_config") + "write_kubelet_storage_config\n"
        clean = {key: item for key, item in os.environ.items() if not key.startswith("K3S_")}
        return subprocess.run(["/bin/sh", "-c", script], capture_output=True, text=True, check=False, env=clean | env, timeout=30)

    def test_the_drop_in_carries_the_thresholds_derived_from_the_host_figures(self) -> None:
        env = storage()["kubelet_env"]
        self.assertEqual(self.write(env).returncode, 0)
        self.assertEqual(
            yaml.safe_load(self.config.read_text()),
            {
                "apiVersion": "kubelet.config.k8s.io/v1beta1",
                "kind": "KubeletConfiguration",
                "imageGCHighThresholdPercent": 61,
                "imageGCLowThresholdPercent": 57,
                "evictionHard": {"imagefs.available": env["K3S_EVICTION_AVAILABLE"], "nodefs.available": env["K3S_EVICTION_AVAILABLE"]},
            },
        )

    def test_the_drop_in_sorts_after_k3s_own_defaults(self) -> None:
        self.assertIn("/var/lib/rancher/k3s/agent/etc/kubelet.conf.d/", ENTRYPOINT.read_text())
        self.assertGreater("50-github-runner-storage.conf", "00-k3s-defaults.conf")

    def test_no_figures_remove_a_drop_in_left_on_the_data_volume(self) -> None:
        self.write(storage()["kubelet_env"])
        self.assertEqual(self.write({}).returncode, 0)
        self.assertFalse(self.config.exists())

    def test_the_image_age_is_written_with_no_thresholds_at_all(self) -> None:
        self.assertEqual(self.write({"K3S_IMAGE_MAXIMUM_GC_AGE": "24h"}).returncode, 0)
        self.assertEqual(yaml.safe_load(self.config.read_text()), {"apiVersion": "kubelet.config.k8s.io/v1beta1", "kind": "KubeletConfiguration", "imageMaximumGCAge": "24h"})

    def test_the_image_age_is_written_beside_the_thresholds(self) -> None:
        self.assertEqual(self.write({**storage()["kubelet_env"], "K3S_IMAGE_MAXIMUM_GC_AGE": "24h"}).returncode, 0)
        written = yaml.safe_load(self.config.read_text())
        self.assertEqual((written["imageMaximumGCAge"], written["imageGCHighThresholdPercent"]), ("24h", 61))

    def test_some_figures_without_the_others_stop_the_start(self) -> None:
        result = self.write({"K3S_IMAGE_GC_HIGH_PERCENT": "61"})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("must be set together", result.stderr)
        self.assertFalse(self.config.exists())

    def test_the_drop_in_is_written_before_k3s_starts(self) -> None:
        text = ENTRYPOINT.read_text()
        self.assertLess(text.index("\nwrite_kubelet_storage_config\n"), text.index("/bin/k3s "))

    def test_the_overlay_gives_both_services_the_figures(self) -> None:
        services = yaml.safe_load(KUBELET_CONFIG_COMPOSE.read_text())["services"]
        for name in ("k3s", "k3s-agent"):
            for variable in ("K3S_IMAGE_GC_HIGH_PERCENT", "K3S_IMAGE_GC_LOW_PERCENT", "K3S_EVICTION_AVAILABLE", "K3S_IMAGE_MAXIMUM_GC_AGE"):
                self.assertIn(f"{variable}=${{{variable}:-}}", services[name]["environment"])
        self.assertIn("docker-compose.kubelet-config.yml", DEFAULTS["github_runner_cluster_compose_files_written"])


class EnvRenderTest(unittest.TestCase):
    def setUp(self) -> None:
        self.work = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.work)

    def render(self, figures: dict[str, Any] | None) -> tuple[list[str], list[str]]:
        env, files = self.work / "env", self.work / "files.json"
        args = [ANSIBLE_PLAYBOOK, str(ROOT / "tests" / "cluster_versions" / "render_env.yml"), "-e", f"env_output={env}", "-e", f"compose_files_output={files}", "-e", "github_runner_cluster_dir=/srv/github-runner"]
        if figures is not None:
            args += ["-e", json.dumps({"github_runner_cluster_colima_storage": figures})]
        result = subprocess.run(args, capture_output=True, text=True, check=False, cwd=self.work, env=ansible_env())
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return env.read_text().splitlines(), json.loads(files.read_text())

    def test_a_bounded_node_gets_the_figures_the_ceiling_and_the_overlay(self) -> None:
        figures = storage()
        lines, files = self.render({"ceiling_gib": figures["ceiling_gib"], "kubelet_env": figures["kubelet_env"]})
        for name, value in figures["kubelet_env"].items():
            self.assertIn(f"{name}={value}", lines)
        self.assertIn("K3S_STORAGE_CEILING_GIB=78", lines)
        self.assertIn("docker-compose.kubelet-config.yml", files)
        # The task reads the ceiling back from the .env it rendered with this expression's pattern.
        task = (ROLE / "tasks" / "colima_storage.yml").read_text()
        pattern = re.search(r"regex_findall\('([^']+)'", task)
        assert pattern is not None
        match = re.search(pattern.group(1), "\n".join(lines))
        self.assertIsNotNone(match)
        assert match is not None
        self.assertEqual(match.group(1), "78")

    def test_a_node_without_a_ceiling_keeps_its_configuration_exactly(self) -> None:
        lines, files = self.render(None)
        self.assertEqual([line for line in lines if "GC_" in line or "EVICTION" in line or "CEILING" in line], [])
        self.assertNotIn("docker-compose.kubelet-config.yml", files)

    def test_a_colima_node_without_a_ceiling_still_expires_unused_images(self) -> None:
        lines, files = self.render({"ceiling_gib": None, "kubelet_env": {"K3S_IMAGE_MAXIMUM_GC_AGE": "24h"}})
        self.assertEqual([line for line in lines if "GC_" in line or "EVICTION" in line or "CEILING" in line], ["K3S_IMAGE_MAXIMUM_GC_AGE=24h"])
        self.assertIn("docker-compose.kubelet-config.yml", files)


if __name__ == "__main__":
    unittest.main()
