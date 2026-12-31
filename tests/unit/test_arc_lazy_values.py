"""Tests that rendering a scale set (plugins/filter/arc.py's arc_render_scale_set) never deep-copies the containers Ansible hands a filter, and gives the same result whatever kind they are.

From ansible-core 2.19 a filter receives lazy containers, whose items are templated and wrapped when they are read. Deep-copying one also deep-copies its templar, the templating engine with every variable of the task, and does so again for each container nested in it, so one copy of the values costs a copy of the engine per container in them. The stand-ins below wrap nested containers on access in the same way on any ansible-core, and count their deep copies.
"""

from __future__ import annotations

import copy
import importlib.util
import json
import unittest
from collections.abc import Iterator
from pathlib import Path
from typing import Any, ClassVar

ROOT = Path(__file__).resolve().parents[2]
PLUGIN = ROOT / "plugins" / "filter" / "arc.py"
_spec = importlib.util.spec_from_file_location("arc_filters", PLUGIN)
assert _spec is not None and _spec.loader is not None
arc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(arc)

HOOKS_DIR = "/etc/github-runner/hooks"
PRELOAD_FILE = "node-autoselection.cjs"


class Raw:
    """An item nothing has read yet, so that a copy taking a container's stored items instead of reading them gives a different result."""

    def __init__(self, value: Any) -> None:
        self.value = value


class Copies:
    """How many deep copies of a stand-in were made."""

    count: ClassVar[int] = 0


class LazyDict(dict[str, Any]):
    def __init__(self, value: dict[str, Any]) -> None:
        super().__init__({key: Raw(item) for key, item in value.items()})

    def __getitem__(self, key: str) -> Any:
        item = super().__getitem__(key)
        if isinstance(item, Raw):
            item = lazy(item.value)
            super().__setitem__(key, item)
        return item

    def get(self, key: str, default: Any = None) -> Any:
        return self[key] if key in self else default

    def setdefault(self, key: str, default: Any = None) -> Any:
        if key not in self:
            self[key] = default
        return self[key]

    def items(self) -> Iterator[tuple[str, Any]]:  # type: ignore[override]  # ansible-core's lazy dict returns a generator too.
        return ((key, self[key]) for key in self)

    def values(self) -> Iterator[Any]:  # type: ignore[override]  # As items.
        return (self[key] for key in self)

    def __iter__(self) -> Iterator[str]:
        # Overridden so that dict(...) and ** read the items through __getitem__, as on ansible-core's lazy dict.
        return super().__iter__()

    def __deepcopy__(self, memo: dict[int, Any]) -> LazyDict:
        Copies.count += 1
        return LazyDict({key: copy.deepcopy(item) for key, item in self.items()})


class LazyList(list[Any]):
    def __init__(self, value: list[Any]) -> None:
        super().__init__(lazy(item) for item in value)

    def __deepcopy__(self, memo: dict[int, Any]) -> LazyList:
        Copies.count += 1
        return LazyList([copy.deepcopy(item) for item in self])


def lazy(value: Any) -> Any:
    if isinstance(value, dict):
        return LazyDict(value)
    if isinstance(value, list):
        return LazyList(value)
    return value


def image(name: str, digit: str) -> str:
    return f"ghcr.io/example/{name}:1@sha256:{digit * 64}"


CATALOGUE: dict[str, Any] = {
    "node": {"image": image("toolcache-node", "a")},
    "mpi": {"sysroot_image": image("sysroot-openmpi", "b"), "env": {"OPAL_PREFIX": "/opt/sysroot"}},
    "pnpm-store": {"node_cache": {"init_image": image("busybox", "c"), "dirs": {"pnpm_config_store_dir": "pnpm"}}, "env": {"pnpm_config_enable_global_virtual_store": "true"}},
    "git-identity": {"job_started_hook": "git config --global user.name example\n"},
}


def settings() -> dict[str, Any]:
    """Every setting on, as tasks/render_scale_set_values.yml passes them."""
    cache = arc.arc_registry_cache([{"name": "ghcr", "host": "ghcr.io"}], "github-runner-registry-cache", "registry-cache", "cluster.local", 5000)
    assert cache["errors"] == [], cache["errors"]
    return {
        "capabilities": CATALOGUE,
        "tool_cache_path": "/opt/hostedtoolcache",
        "sysroot_path": "/opt/sysroot",
        "node_cache_path": "/node-cache",
        "node_cache_host_path": "/var/lib/example/node-cache",
        "runner_uid": 1001,
        "runner_gid": 1001,
        "hooks_dir": HOOKS_DIR,
        "hooks_configmap": "github-runner-job-started",
        "job_started_script": "#!/bin/bash\n",
        "preload": "// preload\n",
        "preload_file": PRELOAD_FILE,
        "store": {"host_path": "/var/lib/example/capability-store", "path": "/opt/capability-store", "image": image("busybox", "c")},
        "registry_cache": cache,
        "registry_cache_configmap": "registry-cache",
        "buildx_config_dir": "/etc/github-runner/buildx",
        "runner_image": image("runner", "d"),
        "runner_env": {"NODE_OPTIONS": f"--require={HOOKS_DIR}/{PRELOAD_FILE}"},
        "runner_spread": "preferred",
        "scope_label": "github-runner.exadev/scope",
        "namespace_labels": {"app.kubernetes.io/managed-by": "exadev.github_runner"},
    }


def values(container_mode: str) -> dict[str, Any]:
    """A profile's base values, with mappings and lists nested in them, in container_mode or none."""
    runner = {"name": "runner", "command": ["/home/runner/run.sh"], "env": [{"name": "EXAMPLE", "value": "1"}], "resources": {"requests": {"cpu": "1"}}}
    return {**({"containerMode": {"type": container_mode}} if container_mode else {}), "minRunners": 0, "template": {"spec": {"containers": [runner], "nodeSelector": {"example.com/ci": "true"}}}}


def profile(**changes: Any) -> dict[str, Any]:
    result = arc.arc_profiles([{"name": "Example", "image": image("runner", "d"), "scale_set_profiles": [{"max_runners": 1, "capabilities": list(CATALOGUE), **changes}]}], require_app_id=False)
    assert result["errors"] == [], result["errors"]
    expanded: dict[str, Any] = result["profiles"][0]
    return expanded


class LazyValuesTest(unittest.TestCase):
    # Between them the cases run every addition the filter makes (test_the_cases_reach_every_addition).
    CASES: ClassVar[dict[str, tuple[str, dict[str, Any]]]] = {
        "docker-in-docker with the capability store": ("dind", {"capability_store": True}),
        "a work volume in memory": ("dind", {"work_volume_medium": "Memory", "work_volume_size_limit": "4Gi"}),
        "neither": ("", {}),
    }

    def test_no_container_ansible_passes_is_deep_copied_and_the_render_is_the_same(self) -> None:
        for case, (mode, changes) in self.CASES.items():
            with self.subTest(case):
                expanded = profile(**changes)
                plain = arc.arc_render_scale_set(values(mode), expanded, settings())
                self.assertEqual(plain["errors"], [])
                Copies.count = 0
                rendered = arc.arc_render_scale_set(lazy(values(mode)), lazy(expanded), lazy(settings()))
                self.assertEqual(Copies.count, 0)
                self.assertEqual(rendered, plain)

    def test_the_cases_reach_every_addition(self) -> None:
        dind = arc.arc_render_scale_set(values("dind"), profile(capability_store=True), settings())
        self.assertTrue(dind["registry_cache_wired"])
        self.assertIn(PRELOAD_FILE, dind["job_started"])
        spec = dind["values"]["template"]["spec"]
        self.assertIn("capability-store-publish-externals", [container["name"] for container in spec["initContainers"]])
        self.assertIn("podAntiAffinity", spec["affinity"])
        runner = next(container for container in spec["containers"] if container["name"] == "runner")
        self.assertIn("NODE_OPTIONS", [variable["name"] for variable in runner["env"]])
        memory = arc.arc_render_scale_set(values("dind"), profile(**self.CASES["a work volume in memory"][1]), settings())
        self.assertIn("Memory", [volume.get("emptyDir", {}).get("medium") for volume in memory["values"]["template"]["spec"]["volumes"]])

    def test_the_values_passed_are_left_as_they_were(self) -> None:
        given = values("dind")
        arc.arc_render_scale_set(given, profile(capability_store=True), settings())
        self.assertEqual(given, values("dind"))


if __name__ == "__main__":
    unittest.main()
