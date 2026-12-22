"""Tests for the ARC role's own node taints (github_runner_arc_node_taints, applied by roles/github_runner_arc/tasks/taint_nodes.yml): the role applies each listed taint through the API on every run and removes the ones it owns from a node that drops out of the mapping, while every taint it does not own (node recovery's out-of-service taint, the role controller's control-plane taint, Kubernetes' condition taints, an operator's own) is kept. Ownership is the key prefix github_runner_arc_node_taint_prefix. Also pins what makes such a taint useful for an etcd voter that should run only the pooled runner pods: the DaemonSets that must reach every labelled node tolerate it, nothing else the role installs does, and the autoscaler's ceiling counts the node only when the pooled templates tolerate it."""

from __future__ import annotations

import importlib.util
import re
import unittest
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[2]
ROLE = ROOT / "roles" / "github_runner_arc"
_SPEC = importlib.util.spec_from_file_location("arc_filters", ROOT / "plugins" / "filter" / "arc.py")
assert _SPEC is not None and _SPEC.loader is not None
arc = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(arc)

VARS: dict[str, Any] = yaml.safe_load((ROLE / "vars" / "main.yml").read_text())
DEFAULTS: dict[str, Any] = yaml.safe_load((ROLE / "defaults" / "main.yml").read_text())
SPECS: dict[str, Any] = yaml.safe_load((ROLE / "meta" / "argument_specs.yml").read_text())
MAIN: list[dict[str, Any]] = yaml.safe_load((ROLE / "tasks" / "main.yml").read_text())
VALIDATE = (ROLE / "tasks" / "validate.yml").read_text()

PREFIX = "node-taint.github-runner.exadev.com/"
OWNED = {"key": PREFIX + "pooled-only", "value": "true", "effect": "NoSchedule"}
RECOVERY = {"key": "node.kubernetes.io/out-of-service", "value": "nodeshutdown", "effect": "NoExecute", "timeAdded": "2026-12-21T10:00:00Z"}
CONDITION = {"key": "node.kubernetes.io/unreachable", "effect": "NoExecute", "timeAdded": "2026-12-21T10:00:00Z"}
CONTROL_PLANE = {"key": "node-role.kubernetes.io/control-plane", "value": "true", "effect": "NoSchedule"}
OPERATOR = {"key": "example.com/dedicated", "value": "builds", "effect": "NoSchedule"}


def node(name: str, *taints: dict[str, Any], version: str = "7") -> dict[str, Any]:
    return {"metadata": {"name": name, "resourceVersion": version}, "spec": {"taints": list(taints)} if taints else {}}


def patches(nodes: list[dict[str, Any]], desired: dict[str, Any], phase: str = "apply") -> dict[str, list[dict[str, Any]]]:
    """The JSON patches the role sends in phase, by node name."""
    result = arc.arc_node_taint_patches(nodes, desired, PREFIX, phase)
    assert result["missing"] == [], result
    return {patch["name"]: patch["patch"] for patch in result["patches"]}


def taints_after(patch: list[dict[str, Any]]) -> list[dict[str, Any]]:
    [replace] = [op for op in patch if op["path"] == "/spec/taints" and op["op"] == "add"]
    result: list[dict[str, Any]] = replace["value"]
    return result


class PrefixTest(unittest.TestCase):
    def test_the_owned_prefix_is_a_role_constant(self) -> None:
        self.assertEqual(VARS["github_runner_arc_node_taint_prefix"], PREFIX)


class ApplyTest(unittest.TestCase):
    def test_a_listed_taint_is_added_after_every_taint_the_role_does_not_own(self) -> None:
        result = patches([node("voter", RECOVERY, CONTROL_PLANE, OPERATOR)], {"voter": [OWNED]})
        self.assertEqual(taints_after(result["voter"]), [RECOVERY, CONTROL_PLANE, OPERATOR, OWNED])

    def test_the_patch_first_tests_the_taints_it_was_worked_out_from(self) -> None:
        # Only the taints: a Node's resourceVersion moves with every status write, and a failed test is not a transient API error the role retries.
        [test, replace] = patches([node("voter", OPERATOR)], {"voter": [OWNED]})["voter"]
        self.assertEqual(test, {"op": "test", "path": "/spec/taints", "value": [OPERATOR]})
        self.assertEqual(replace["op"], "add")

    def test_a_node_with_no_taints_is_given_the_list_without_a_test(self) -> None:
        # A JSON patch test of a path that is absent fails, and a Node with no taints has no /spec/taints.
        self.assertEqual(patches([node("voter")], {"voter": [OWNED]})["voter"], [{"op": "add", "path": "/spec/taints", "value": [OWNED]}])

    def test_a_node_already_carrying_exactly_its_taints_is_not_patched(self) -> None:
        # timeAdded, which the API server may set, is not part of what the inventory asks for.
        self.assertEqual(patches([node("voter", RECOVERY, {**OWNED, "timeAdded": "2026-12-21T10:00:00Z"})], {"voter": [OWNED]}), {})

    def test_a_taint_with_no_value_matches_one_listed_without_a_value(self) -> None:
        bare = {"key": PREFIX + "pooled-only", "effect": "NoExecute"}
        self.assertEqual(patches([node("voter", bare)], {"voter": [bare]}), {})

    def test_a_changed_value_or_effect_replaces_the_owned_taint(self) -> None:
        result = patches([node("voter", OPERATOR, {**OWNED, "value": "old"})], {"voter": [{**OWNED, "effect": "NoExecute"}]})
        self.assertEqual(taints_after(result["voter"]), [OPERATOR, {**OWNED, "effect": "NoExecute"}])

    def test_an_owned_taint_no_longer_listed_goes_and_the_listed_one_stays(self) -> None:
        other = {"key": PREFIX + "retired", "effect": "NoSchedule"}
        self.assertEqual(taints_after(patches([node("voter", other, OWNED)], {"voter": [OWNED]})["voter"]), [OWNED])

    def test_a_node_whose_list_is_emptied_loses_its_owned_taints(self) -> None:
        self.assertEqual(taints_after(patches([node("voter", OWNED)], {"voter": []})["voter"]), [])

    def test_the_apply_phase_leaves_nodes_outside_the_mapping_alone(self) -> None:
        # Their owned taints go in the release phase, after the eligibility label has gone, so a node leaving both is never labelled and untainted.
        self.assertEqual(patches([node("former", OWNED), node("voter")], {"voter": [OWNED]}).keys(), {"voter"})

    def test_a_listed_node_the_cluster_does_not_have_is_reported(self) -> None:
        self.assertEqual(arc.arc_node_taint_patches([node("voter")], {"gone": [OWNED]}, PREFIX, "apply")["missing"], ["gone"])


class ReleaseTest(unittest.TestCase):
    def test_a_node_dropped_from_the_mapping_loses_only_the_taints_the_role_owns(self) -> None:
        result = patches([node("former", RECOVERY, OWNED, CONDITION, CONTROL_PLANE, OPERATOR)], {}, "release")
        self.assertEqual(taints_after(result["former"]), [RECOVERY, CONDITION, CONTROL_PLANE, OPERATOR])

    def test_nodes_without_owned_taints_and_nodes_in_the_mapping_are_not_patched(self) -> None:
        self.assertEqual(patches([node("other", RECOVERY, CONDITION, OPERATOR), node("voter", OWNED, {"key": PREFIX + "retired", "effect": "NoSchedule"})], {"voter": [OWNED]}, "release"), {})

    def test_an_unknown_phase_is_refused(self) -> None:
        with self.assertRaises(ValueError):
            arc.arc_node_taint_patches([], {}, PREFIX, "both")


class ValidationTest(unittest.TestCase):
    def errors(self, taints: Any) -> list[str]:
        result: list[str] = arc.arc_node_taints_errors(taints, PREFIX)
        return result

    def test_a_mapping_of_nodes_to_owned_taints_is_valid(self) -> None:
        self.assertEqual(self.errors({"voter": [OWNED, {"key": PREFIX + "other", "effect": "NoExecute"}], "empty": []}), [])
        self.assertEqual(self.errors({}), [])

    def test_the_whole_value_must_be_a_mapping_of_lists(self) -> None:
        self.assertEqual(self.errors([OWNED]), ["github_runner_arc_node_taints must be a mapping of node name to a list of taints"])
        self.assertEqual(self.errors({"voter": OWNED}), ["github_runner_arc_node_taints['voter'] must be a list of taints"])

    def test_a_key_outside_the_owned_prefix_is_refused(self) -> None:
        # A key under node.kubernetes.io/ would also be read as a passing condition by measured sizing, which then counts the node for every profile.
        for key in ("example.com/dedicated", "node.kubernetes.io/out-of-service", "node-role.kubernetes.io/control-plane", PREFIX):
            with self.subTest(key=key):
                [message] = self.errors({"voter": [{**OWNED, "key": key}]})
                self.assertIn(f"github_runner_arc_node_taints['voter'][0].key must be {PREFIX}<name>", message)

    def test_a_key_name_must_be_a_kubernetes_name(self) -> None:
        self.assertEqual(len(self.errors({"voter": [{**OWNED, "key": PREFIX + "has space"}]})), 1)

    def test_the_effect_must_be_a_kubernetes_taint_effect(self) -> None:
        self.assertEqual(self.errors({"voter": [{**OWNED, "effect": "NoSchedule"}, {**OWNED, "key": PREFIX + "b", "effect": "PreferNoSchedule"}, {**OWNED, "key": PREFIX + "c", "effect": "NoExecute"}]}), [])
        self.assertEqual(self.errors({"voter": [{**OWNED, "effect": "Evict"}]}), ["github_runner_arc_node_taints['voter'][0].effect must be NoSchedule, PreferNoSchedule or NoExecute"])
        self.assertEqual(len(self.errors({"voter": [{"key": OWNED["key"]}]})), 1)

    def test_the_value_must_be_a_label_value(self) -> None:
        self.assertEqual(self.errors({"voter": [{**OWNED, "value": "not a value"}]}), ["github_runner_arc_node_taints['voter'][0].value must be a Kubernetes label value"])

    def test_an_unknown_field_is_refused(self) -> None:
        self.assertEqual(self.errors({"voter": [{**OWNED, "operator": "Exists"}]}), ["github_runner_arc_node_taints['voter'][0] has an unknown key 'operator'"])

    def test_one_key_and_effect_twice_on_a_node_is_refused(self) -> None:
        self.assertEqual(self.errors({"voter": [OWNED, {**OWNED, "value": "other"}]}), [f"github_runner_arc_node_taints['voter'] lists {OWNED['key']}:NoSchedule more than once"])

    def test_validate_runs_the_check_and_compares_the_mapping_across_the_cluster(self) -> None:
        self.assertIn("exadev.github_runner.arc_node_taints_errors(github_runner_arc_node_taint_prefix)", VALIDATE)
        # Each installing host removes the owned taints its own mapping leaves out, so hosts of one cluster that disagree would undo each other's taints.
        self.assertIn("github_runner_arc_node_taints_disagreeing", VALIDATE)
        # Only hosts that reach the taint tasks: an agent, or a host with no orgs and no heartbeat gist, ends the role first.
        self.assertIn("github_runner_arc_node_taints_installers", VALIDATE)


def walk(tasks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Every task of a task list, blocks included."""
    found: list[dict[str, Any]] = []
    for task in tasks:
        found.append(task)
        for section in ("block", "rescue", "always"):
            found += walk(task.get(section, []))
    return found


class TasksTest(unittest.TestCase):
    TASKS: list[dict[str, Any]] = walk(yaml.safe_load((ROLE / "tasks" / "taint_nodes.yml").read_text()))

    def by_module(self, module: str) -> dict[str, Any]:
        [task] = [task for task in self.TASKS if module in task]
        return task

    def test_every_node_is_read_and_the_phase_s_patches_worked_out_from_them(self) -> None:
        read = self.by_module("kubernetes.core.k8s_info")
        self.assertEqual(read["kubernetes.core.k8s_info"]["kind"], "Node")
        self.assertNotIn("name", read["kubernetes.core.k8s_info"])
        self.assertIn("exadev.github_runner.arc_node_taint_patches(github_runner_arc_node_taints, github_runner_arc_node_taint_prefix, github_runner_arc_node_taint_phase)", yaml.safe_dump(self.TASKS, width=1000))

    def test_a_listed_node_the_cluster_does_not_have_fails_the_run(self) -> None:
        self.assertIn(".missing | length == 0", yaml.safe_dump(self.by_module("ansible.builtin.assert"), width=1000))

    def test_each_node_gets_the_patch_worked_out_for_it(self) -> None:
        task = self.by_module("kubernetes.core.k8s_json_patch")
        self.assertEqual(task["kubernetes.core.k8s_json_patch"]["kind"], "Node")
        self.assertEqual(task["kubernetes.core.k8s_json_patch"]["name"], "{{ item.name }}")
        self.assertEqual(task["kubernetes.core.k8s_json_patch"]["patch"], "{{ item.patch }}")

    def test_every_api_call_retries_transient_failures(self) -> None:
        for module in ("kubernetes.core.k8s_info", "kubernetes.core.k8s_json_patch"):
            with self.subTest(module):
                task = self.by_module(module)
                self.assertIn("exadev.github_runner.k8s_api_transient", task["until"])
                self.assertEqual((task["retries"], task["delay"]), ("{{ github_runner_arc_api_retries }}", "{{ github_runner_arc_api_delay }}"))

    def test_taints_are_applied_before_labelling_and_released_after_it_on_every_run(self) -> None:
        # Applied first, so a newly listed node is never labelled and untainted, when the scheduler could place a listener there that NoSchedule would never evict; released last, for the same reason on a node leaving both lists. Neither is gated on the mapping: emptying it is how the role is told to remove every taint it owns.
        [install] = [task for task in MAIN if task.get("name") == "Install into the cluster"]
        # The role changes the cluster inside a nested block that holds the deploy lock (tasks/deploy_lock.yml).
        block = next(task for task in install["block"] if "block" in task)["block"]
        included = [task.get("ansible.builtin.include_tasks") for task in block]
        phases = [(index, task["vars"]["github_runner_arc_node_taint_phase"]) for index, task in enumerate(block) if task.get("ansible.builtin.include_tasks") == "taint_nodes.yml"]
        self.assertEqual([phase for _, phase in phases], ["apply", "release"])
        label = included.index("label_nodes.yml")
        (apply, _), (release, _) = phases
        self.assertLess(apply, label)
        self.assertLess(label, release)
        self.assertLess(release, included.index("check_measured_overlap.yml"))
        for index, _ in phases:
            self.assertNotIn("when", block[index])
            self.assertEqual(included[index - 1], "wait_for_api.yml")

    def test_the_mapping_defaults_empty_and_is_specified(self) -> None:
        self.assertEqual(DEFAULTS["github_runner_arc_node_taints"], {})
        spec = SPECS["argument_specs"]["main"]["options"]["github_runner_arc_node_taints"]
        self.assertEqual((spec["type"], spec["default"]), ("dict", {}))


# Files whose workloads tolerate every taint, on purpose: the node cache pruner and the node pressure reporter run on every node runner pods may use, and the role controller's probe on every voter.
WILDCARD_TOLERATION = re.compile(r"^\s*- operator: Exists\s*$", re.MULTILINE)
TOLERATE_EVERYTHING = {"node-cache-pruner.yaml.j2": 1, "install_psi_reporter.yml": 1, "fleet-role.yaml.j2": 1}


class PlacementTest(unittest.TestCase):
    def test_only_the_per_node_daemonsets_tolerate_every_taint(self) -> None:
        # So the controller, the listeners and the platform Deployments stay off a node carrying an owned NoSchedule taint.
        found = {path.name: len(WILDCARD_TOLERATION.findall(path.read_text())) for directory in ("tasks", "templates") for path in (ROLE / directory).iterdir()}
        self.assertEqual({name: count for name, count in found.items() if count}, TOLERATE_EVERYTHING)

    def test_the_pruner_and_the_pressure_reporter_tolerate_an_owned_taint(self) -> None:
        psi = next(task for task in yaml.safe_load((ROLE / "tasks" / "install_psi_reporter.yml").read_text()) if "block" in task)
        definitions = [task.get("kubernetes.core.k8s", {}).get("definition") for task in psi["block"]]
        [daemonset] = [definition for definition in definitions if isinstance(definition, dict) and definition.get("kind") == "DaemonSet"]
        self.assertTrue(arc._tolerates(daemonset["spec"]["template"]["spec"]["tolerations"], OWNED))
        pruner = (ROLE / "templates" / "node-cache-pruner.yaml.j2").read_text()
        tolerations = yaml.safe_load(pruner[pruner.index("      tolerations:") : pruner.index("      containers:")])["tolerations"]
        self.assertTrue(arc._tolerates(tolerations, OWNED))
        self.assertTrue(arc._tolerates(tolerations, {**OWNED, "effect": "NoExecute"}))


if __name__ == "__main__":
    unittest.main()
