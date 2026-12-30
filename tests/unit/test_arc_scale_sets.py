"""Tests for how the github_runner_arc role installs scale sets (tasks/install_scale_sets.yml): each pass applies every object of every scale set, so drift is corrected, while the work it costs stays proportionate to the fleet's releases, since only a Helm release costs a call of its own. The whole role is run through test_arc_check_mode's stand-ins, and the work is measured as the tasks started and the kubernetes.core module calls made, never as time."""

from __future__ import annotations

import collections
import unittest
from typing import Any

from test_arc_check_mode import SETTINGS, run_role

BASE_ORG = SETTINGS["github_runner_arc_orgs"][0]


def fleet(extra_profiles: int, **settings: Any) -> dict[str, Any]:
    """The check-mode test's settings with extra_profiles more scale sets, each with a capability, beside its two."""
    profiles = [*BASE_ORG["scale_set_profiles"], *({"suffix": f"-extra{index}", "max_runners": 1, "capabilities": ["pnpm-store"]} for index in range(extra_profiles))]
    return {"github_runner_arc_orgs": [{**BASE_ORG, "scale_set_profiles": profiles}], **settings}


def install(extra_profiles: int = 0, check: bool = False, outage: str = "", outage_after: int = 1, **settings: Any) -> tuple[str, list[dict[str, Any]], dict[str, list[Any]]]:
    """Run the role and return its output, every object it applied and its trace of tasks and module calls."""
    trace: dict[str, list[Any]] = {}
    completed, applied, _ = run_role([], check=check, outage=outage, outage_after=outage_after, settings=fleet(extra_profiles, **settings), trace=trace)
    if completed.returncode != 0:
        raise AssertionError(completed.stdout + completed.stderr)
    return completed.stdout, applied, trace


def objects(trace: dict[str, list[Any]], state: str) -> list[dict[str, Any]]:
    """Every object the run's k8s calls of one state named, in the order named."""
    found: list[dict[str, Any]] = []
    for call in trace["modules"]:
        if call["module"] == "k8s" and call["params"].get("state", "present") == state:
            definition = call["params"].get("definition")
            found.extend(definition if isinstance(definition, list) else [definition] if definition else [])
    return found


def named(definitions: list[dict[str, Any]], namespace: str) -> list[tuple[str, str]]:
    return [(item["kind"], item["metadata"]["name"]) for item in definitions if item["metadata"].get("namespace") == namespace]


class PassCostTest(unittest.TestCase):
    EXTRA = 3
    small: dict[str, list[Any]]
    large: dict[str, list[Any]]

    @classmethod
    def setUpClass(cls) -> None:
        cls.small = install(0)[2]
        cls.large = install(cls.EXTRA)[2]
        for label, trace in (("2 scale sets", cls.small), (f"{2 + cls.EXTRA} scale sets", cls.large)):
            print(f"pass cost, {label}: {len(trace['tasks'])} tasks, {len(trace['modules'])} kubernetes.core module calls")

    def test_more_scale_sets_start_no_more_tasks(self) -> None:
        self.assertEqual(len(self.large["tasks"]), len(self.small["tasks"]), collections.Counter(self.large["tasks"]) - collections.Counter(self.small["tasks"]))

    def test_each_more_scale_set_costs_one_module_call_for_its_release(self) -> None:
        small, large = (collections.Counter(call["module"] for call in trace["modules"]) for trace in (self.small, self.large))
        self.assertEqual(large - small, collections.Counter({"helm": self.EXTRA}))

    def test_every_pass_sends_every_object_of_every_scale_set(self) -> None:
        present = objects(self.large, "present")
        releases = {call["params"]["release_namespace"] for call in self.large["modules"] if call["module"] == "helm"}
        for index in range(self.EXTRA):
            namespace = f"arc-runners-example-extra{index}"
            with self.subTest(namespace=namespace):
                self.assertIn(namespace, releases)
                self.assertIn(namespace, [item["metadata"]["name"] for item in present if item["kind"] == "Namespace"])
                self.assertEqual({kind for kind, _ in named(present, namespace)}, {"Secret", "ConfigMap", "Role", "RoleBinding", "ServiceAccount", "CronJob"})

    def test_every_namespace_is_marked_with_its_release(self) -> None:
        marked = {item["metadata"]["name"]: item["metadata"] for item in objects(self.small, "present") if item["kind"] == "Namespace" and item["metadata"].get("labels")}
        for namespace in ("arc-runners-example", "arc-runners-example-build"):
            with self.subTest(namespace=namespace):
                self.assertEqual(marked[namespace]["labels"]["app.kubernetes.io/managed-by"], "exadev.github_runner")
                self.assertEqual(len(marked[namespace]["annotations"]), 1)


class ToggleTest(unittest.TestCase):
    """A feature that is off has its objects removed, in the reverse of the order they depend on each other."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.trace = install(0, github_runner_arc_runner_reaper_enabled=False, github_runner_arc_record_job_peaks=False)[2]

    def test_the_reaper_is_removed_cronjob_first_and_not_applied(self) -> None:
        removed = named(objects(self.trace, "absent"), "arc-runners-example")
        reaper = [kind for kind, name in removed if "reaper" in name]
        self.assertEqual(reaper[0], "CronJob")
        self.assertEqual(sorted(reaper), sorted(["CronJob", "ConfigMap", "RoleBinding", "Role", "ServiceAccount"]))
        self.assertEqual([name for _, name in named(objects(self.trace, "present"), "arc-runners-example") if "reaper" in name], [])

    def test_the_job_peak_grant_is_removed(self) -> None:
        removed = named(objects(self.trace, "absent"), "arc-runners-example")
        self.assertEqual([kind for kind, name in removed if name == "github-runner-job-peak-writer"], ["Role", "RoleBinding"])


class RestartTest(unittest.TestCase):
    def test_a_restart_part_way_through_a_call_is_ridden_out_and_every_object_is_applied(self) -> None:
        healthy = collections.Counter((item["kind"], item["namespace"]) for item in install(0)[1])
        total = sum(healthy.values())
        for outage in ("exception", "message"):
            with self.subTest(outage=outage):
                output, applied, _ = install(0, outage=outage, outage_after=total // 2, github_runner_arc_api_delay=0)
                self.assertIn("FAILED - RETRYING", output)
                self.assertEqual(set((item["kind"], item["namespace"]) for item in applied), set(healthy))
                self.assertGreater(len(applied), total)


if __name__ == "__main__":
    unittest.main()
