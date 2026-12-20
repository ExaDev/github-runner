"""Tests for the cluster role's cluster DNS placement (plugins/filter/cluster_dns.py, tasks/cluster_dns.yml): the patch that gives k3s's CoreDNS Deployment several replicas preferring nodes that are not etcd voters, and the check that fails a run whose cluster DNS still hangs on one node or sits on a voter while a non-voter could hold it."""

from __future__ import annotations

import importlib.util
import unittest
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[2]
ROLE = ROOT / "roles" / "github_runner_cluster"
PLUGIN = ROOT / "plugins" / "filter" / "cluster_dns.py"
_spec = importlib.util.spec_from_file_location("cluster_dns_filters", PLUGIN)
assert _spec is not None and _spec.loader is not None
dns = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(dns)

DEFAULTS: dict[str, Any] = yaml.safe_load((ROLE / "defaults" / "main.yml").read_text())
MAIN: list[dict[str, Any]] = yaml.safe_load((ROLE / "tasks" / "main.yml").read_text())

VOTER = {"node-role.kubernetes.io/control-plane": "true", "node-role.kubernetes.io/etcd": "true"}


def node(name: str, voter: bool = False, ready: bool = True, cordoned: bool = False) -> dict[str, Any]:
    return {
        "metadata": {"name": name, "labels": dict(VOTER) if voter else {}},
        "spec": {"unschedulable": True} if cordoned else {},
        "status": {"conditions": [{"type": "Ready", "status": "True" if ready else "Unknown"}]},
    }


def pod(name: str, node_name: str, ready: bool = True, deleting: bool = False) -> dict[str, Any]:
    metadata: dict[str, Any] = {"name": name, "namespace": "kube-system", "labels": {"k8s-app": "kube-dns"}}
    if deleting:
        metadata["deletionTimestamp"] = "2026-12-20T18:00:00Z"
    return {"metadata": metadata, "spec": {"nodeName": node_name}, "status": {"phase": "Running", "conditions": [{"type": "Ready", "status": "True" if ready else "False"}]}}


class PatchTest(unittest.TestCase):
    def test_the_patch_sets_the_replicas_and_prefers_nodes_without_an_etcd_vote(self) -> None:
        patch = dns.cluster_dns_patch(2)
        self.assertEqual(patch["spec"]["replicas"], 2)
        preferred = patch["spec"]["template"]["spec"]["affinity"]["nodeAffinity"]["preferredDuringSchedulingIgnoredDuringExecution"]
        self.assertEqual(preferred[0]["preference"]["matchExpressions"], [{"key": "node-role.kubernetes.io/etcd", "operator": "DoesNotExist"}])

    def test_the_patch_never_lets_two_replicas_share_a_node(self) -> None:
        required = dns.cluster_dns_patch(3)["spec"]["template"]["spec"]["affinity"]["podAntiAffinity"]["requiredDuringSchedulingIgnoredDuringExecution"]
        self.assertEqual(required[0]["topologyKey"], "kubernetes.io/hostname")
        self.assertEqual(required[0]["labelSelector"]["matchLabels"], {"k8s-app": "kube-dns"})

    def test_fewer_than_two_replicas_is_refused(self) -> None:
        for value in (0, 1, -1, "2", True, None):
            with self.subTest(value=value), self.assertRaises(Exception):
                dns.cluster_dns_patch(value)


class ProblemsTest(unittest.TestCase):
    def test_replicas_on_two_non_voters_pass(self) -> None:
        nodes = [node("m3", voter=True), node("m1", voter=True), node("mini", voter=True), node("i5"), node("hygiea")]
        self.assertEqual(dns.cluster_dns_problems([pod("a", "i5"), pod("b", "hygiea")], nodes, 2), [])

    def test_the_live_failure_one_replica_on_a_voter_fails(self) -> None:
        # The fleet on 20 December 2026: one CoreDNS pod, on m1, restarted with m1's container 43 times.
        nodes = [node("m3", voter=True), node("m1", voter=True), node("mini", voter=True), node("i5"), node("hygiea")]
        found = dns.cluster_dns_problems([pod("a", "m1")], nodes, 2)
        self.assertTrue(any("1 Ready cluster DNS pod" in problem and "2" in problem for problem in found), found)
        self.assertTrue(any("m1" in problem and "etcd voter" in problem for problem in found), found)

    def test_two_replicas_on_one_node_fail(self) -> None:
        found = dns.cluster_dns_problems([pod("a", "i5"), pod("b", "i5")], [node("i5"), node("hygiea")], 2)
        self.assertTrue(any("1 node" in problem for problem in found), found)

    def test_a_voter_is_accepted_when_no_free_non_voter_can_take_the_pod(self) -> None:
        nodes = [node("m3", voter=True), node("m1", voter=True), node("i5"), node("hygiea", ready=False), node("pi", cordoned=True)]
        self.assertEqual(dns.cluster_dns_problems([pod("a", "i5"), pod("b", "m3")], nodes, 2), [])

    def test_a_voter_is_refused_while_a_ready_non_voter_runs_no_replica(self) -> None:
        nodes = [node("m3", voter=True), node("i5"), node("hygiea")]
        found = dns.cluster_dns_problems([pod("a", "i5"), pod("b", "m3")], nodes, 2)
        self.assertEqual(len(found), 1)
        self.assertIn("m3", found[0])
        self.assertIn("hygiea", found[0])

    def test_pods_not_ready_or_being_deleted_do_not_count(self) -> None:
        nodes = [node("i5"), node("hygiea"), node("asus")]
        found = dns.cluster_dns_problems([pod("a", "i5"), pod("b", "hygiea", ready=False), pod("c", "asus", deleting=True)], nodes, 2)
        self.assertTrue(any("1 Ready cluster DNS pod" in problem for problem in found), found)


class RoleWiringTest(unittest.TestCase):
    def test_the_default_is_two_replicas(self) -> None:
        self.assertEqual(DEFAULTS["github_runner_cluster_dns_replicas"], 2)

    def test_the_role_places_cluster_dns_after_waiting_for_the_nodes(self) -> None:
        names = [task.get("ansible.builtin.include_tasks") for task in MAIN]
        self.assertIn("cluster_dns.yml", names)
        self.assertLess(names.index("wait_for_nodes.yml"), names.index("cluster_dns.yml"))
        task = MAIN[names.index("cluster_dns.yml")]
        self.assertEqual(task["when"], "github_runner_cluster_wait_for_nodes | bool")


if __name__ == "__main__":
    unittest.main()
