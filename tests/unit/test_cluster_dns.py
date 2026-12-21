"""Tests for the cluster role's cluster DNS placement (plugins/filter/cluster_dns.py, tasks/cluster_dns.yml, tasks/cluster_dns_pass.yml): the patch that gives k3s's CoreDNS Deployment several replicas preferring nodes that are not etcd voters, the check that fails a run whose cluster DNS still hangs on one node or sits on a voter while a non-voter could hold it, and the choice of the one pod the role deletes so that the scheduler places it again off the voter. The task files themselves are run in test_cluster_dns_converge.py."""

from __future__ import annotations

import importlib.util
import re
import unittest
from pathlib import Path
from typing import Any

import jinja2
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
# The tolerations of k3s's packaged CoreDNS manifest.
K3S_TOLERATIONS = [{"key": "CriticalAddonsOnly", "operator": "Exists"}, {"key": "node-role.kubernetes.io/control-plane", "operator": "Exists", "effect": "NoSchedule"}, {"key": "node-role.kubernetes.io/master", "operator": "Exists", "effect": "NoSchedule"}]


def node(name: str, voter: bool = False, ready: bool = True, cordoned: bool = False, taints: list[dict[str, str]] | None = None) -> dict[str, Any]:
    spec: dict[str, Any] = {"unschedulable": True} if cordoned else {}
    if taints:
        spec["taints"] = taints
    return {
        "metadata": {"name": name, "labels": dict(VOTER) if voter else {}},
        "spec": spec,
        "status": {"conditions": [{"type": "Ready", "status": "True" if ready else "Unknown"}]},
    }


def pod(name: str, node_name: str, ready: bool = True, deleting: bool = False) -> dict[str, Any]:
    metadata: dict[str, Any] = {"name": name, "namespace": "kube-system", "labels": {"k8s-app": "kube-dns"}}
    if deleting:
        metadata["deletionTimestamp"] = "2026-12-20T18:00:00Z"
    return {"metadata": metadata, "spec": {"nodeName": node_name, "tolerations": K3S_TOLERATIONS}, "status": {"phase": "Running", "conditions": [{"type": "Ready", "status": "True" if ready else "False"}]}}


def deployment(replicas: int = 2, observed: int = 3, updated: int | None = None, ready: int | None = None, total: int | None = None) -> list[dict[str, Any]]:
    """The resources of a read of kube-system/coredns at generation 3: rolled out unless a count or the observed generation says otherwise."""
    return [
        {
            "metadata": {"name": "coredns", "namespace": "kube-system", "generation": 3},
            "spec": {"replicas": replicas},
            "status": {
                "observedGeneration": observed,
                "replicas": replicas if total is None else total,
                "updatedReplicas": replicas if updated is None else updated,
                "readyReplicas": replicas if ready is None else ready,
                "availableReplicas": replicas if ready is None else ready,
            },
        }
    ]


# The fleet on 21 December 2026: three voters, three non-voters.
FLEET = [node("m3", voter=True), node("m1", voter=True), node("mini", voter=True), node("i5"), node("hygiea"), node("asus")]


class PatchTest(unittest.TestCase):
    def test_the_patch_sets_the_replicas_and_prefers_nodes_without_an_etcd_vote(self) -> None:
        patch = dns.cluster_dns_patch(2, dns.cluster_dns_custom(True))
        self.assertEqual(patch["spec"]["replicas"], 2)
        preferred = patch["spec"]["template"]["spec"]["affinity"]["nodeAffinity"]["preferredDuringSchedulingIgnoredDuringExecution"]
        self.assertEqual(preferred[0]["preference"]["matchExpressions"], [{"key": "node-role.kubernetes.io/etcd", "operator": "DoesNotExist"}])

    def test_the_patch_never_lets_two_replicas_share_a_node(self) -> None:
        required = dns.cluster_dns_patch(3, dns.cluster_dns_custom(True))["spec"]["template"]["spec"]["affinity"]["podAntiAffinity"]["requiredDuringSchedulingIgnoredDuringExecution"]
        self.assertEqual(required[0]["topologyKey"], "kubernetes.io/hostname")
        self.assertEqual(required[0]["labelSelector"]["matchLabels"], {"k8s-app": "kube-dns"})

    def test_fewer_than_two_replicas_is_refused(self) -> None:
        for value in (0, 1, -1, "2", True, None):
            with self.subTest(value=value), self.assertRaises(Exception):
                dns.cluster_dns_patch(value, dns.cluster_dns_custom(True))


    def test_the_patch_carries_the_digest_of_the_roles_coredns_configuration(self) -> None:
        def digest(enabled: bool) -> str:
            return str(dns.cluster_dns_patch(2, dns.cluster_dns_custom(enabled))["spec"]["template"]["metadata"]["annotations"]["github-runner.exadev.com/coredns-custom-sha256"])

        self.assertNotEqual(digest(True), digest(False))
        self.assertEqual(digest(True), digest(True))

    def test_the_patch_refuses_anything_but_the_roles_configuration(self) -> None:
        for custom in ({}, {"other.override": "x"}, None, {"github-runner-external-aaaa.override": 1}):
            with self.subTest(custom=custom), self.assertRaises(Exception):
                dns.cluster_dns_patch(2, custom)


class CustomTest(unittest.TestCase):
    def test_on_filters_aaaa_for_every_name_but_the_clusters_own(self) -> None:
        [(key, text)] = dns.cluster_dns_custom(True).items()
        self.assertTrue(key.endswith(".override"), "k3s's Corefile imports *.override keys into its server block for the root zone")
        rules = [line.strip() for line in text.splitlines() if line.strip() and not line.lstrip().startswith("#")]
        # The cluster domain's rule comes first: acl acts on the first rule whose zone holds the name and whose policy matches.
        self.assertEqual(rules, ["acl cluster.local {", "allow type AAAA", "}", "acl {", "filter type AAAA", "}"])

    def test_off_removes_the_key(self) -> None:
        self.assertEqual(dns.cluster_dns_custom(False), {"github-runner-external-aaaa.override": None})

    def test_anything_but_a_boolean_is_refused(self) -> None:
        for value in ("true", 1, None):
            with self.subTest(value=value), self.assertRaises(Exception):
                dns.cluster_dns_custom(value)

    def test_the_default_is_on_for_an_ipv4_pod_network_and_off_for_a_dual_stack_one(self) -> None:
        expression = jinja2.Environment().compile_expression(DEFAULTS["github_runner_cluster_dns_filter_external_aaaa"].strip("{} "))
        self.assertIs(expression(github_runner_cluster_pod_cidr=DEFAULTS["github_runner_cluster_pod_cidr"]), True)
        self.assertIs(expression(github_runner_cluster_pod_cidr="10.42.0.0/16,2001:cafe:42::/56"), False)


class ProblemsTest(unittest.TestCase):
    def test_replicas_on_two_non_voters_pass(self) -> None:
        nodes = [node("m3", voter=True), node("m1", voter=True), node("mini", voter=True), node("i5"), node("hygiea")]
        self.assertEqual(dns.cluster_dns_problems([pod("a", "i5"), pod("b", "hygiea")], nodes, deployment(), 2), [])

    def test_the_live_failure_one_replica_on_a_voter_fails(self) -> None:
        # The fleet on 20 December 2026: one CoreDNS pod, on m1, restarted with m1's container 43 times.
        nodes = [node("m3", voter=True), node("m1", voter=True), node("mini", voter=True), node("i5"), node("hygiea")]
        found = dns.cluster_dns_problems([pod("a", "m1")], nodes, deployment(), 2)
        self.assertTrue(any("1 Ready cluster DNS pod" in problem and "2" in problem for problem in found), found)
        self.assertTrue(any("m1" in problem and "etcd voter" in problem for problem in found), found)

    def test_two_replicas_on_one_node_fail(self) -> None:
        found = dns.cluster_dns_problems([pod("a", "i5"), pod("b", "i5")], [node("i5"), node("hygiea")], deployment(), 2)
        self.assertTrue(any("1 node" in problem for problem in found), found)

    def test_a_voter_is_accepted_when_no_free_non_voter_can_take_the_pod(self) -> None:
        nodes = [node("m3", voter=True), node("m1", voter=True), node("i5"), node("hygiea", ready=False), node("pi", cordoned=True)]
        self.assertEqual(dns.cluster_dns_problems([pod("a", "i5"), pod("b", "m3")], nodes, deployment(), 2), [])

    def test_a_voter_is_refused_while_a_ready_non_voter_runs_no_replica(self) -> None:
        nodes = [node("m3", voter=True), node("i5"), node("hygiea")]
        found = dns.cluster_dns_problems([pod("a", "i5"), pod("b", "m3")], nodes, deployment(), 2)
        self.assertEqual(len(found), 1)
        self.assertIn("m3", found[0])
        self.assertIn("hygiea", found[0])

    def test_pods_not_ready_or_being_deleted_do_not_count(self) -> None:
        nodes = [node("i5"), node("hygiea"), node("asus")]
        found = dns.cluster_dns_problems([pod("a", "i5"), pod("b", "hygiea", ready=False), pod("c", "asus", deleting=True)], nodes, deployment(), 2)
        self.assertTrue(any("1 Ready cluster DNS pod" in problem for problem in found), found)

    def test_a_deployment_still_rolling_out_is_a_problem(self) -> None:
        nodes = [node("i5"), node("hygiea")]
        for reads in (deployment(observed=2), deployment(updated=1), deployment(total=3)):
            with self.subTest(status=reads[0]["status"]):
                found = dns.cluster_dns_problems([pod("a", "i5"), pod("b", "hygiea")], nodes, reads, 2)
                self.assertEqual(len(found), 1, found)
                self.assertIn("rolling out", found[0])

    def test_a_non_voter_with_a_taint_the_pods_do_not_tolerate_is_not_free(self) -> None:
        nodes = [node("m3", voter=True), node("i5"), node("burst", taints=[{"key": "burst", "value": "true", "effect": "NoSchedule"}])]
        self.assertEqual(dns.cluster_dns_problems([pod("a", "i5"), pod("b", "m3")], nodes, deployment(), 2), [])

    def test_a_taint_the_pods_tolerate_or_that_only_lowers_a_score_leaves_the_node_free(self) -> None:
        for taint in ({"key": "CriticalAddonsOnly", "value": "true", "effect": "NoExecute"}, {"key": "busy", "effect": "PreferNoSchedule"}):
            with self.subTest(taint=taint):
                nodes = [node("m3", voter=True), node("i5"), node("hygiea", taints=[taint])]
                found = dns.cluster_dns_problems([pod("a", "i5"), pod("b", "m3")], nodes, deployment(), 2)
                self.assertEqual(len(found), 1, found)
                self.assertIn("hygiea", found[0])


class ToMoveTest(unittest.TestCase):
    def test_the_live_failure_moves_the_pod_off_the_voter(self) -> None:
        # 21 December 2026: the rollout left one pod on i5 and put the other on the voter m3, while hygiea and asus ran none.
        self.assertEqual(dns.cluster_dns_to_move([pod("a", "i5"), pod("b", "m3")], FLEET, deployment(), 2), ["b"])

    def test_one_pod_at_a_time_the_first_by_name(self) -> None:
        self.assertEqual(dns.cluster_dns_to_move([pod("z", "m3"), pod("y", "m1")], FLEET, deployment(), 2), ["y"])

    def test_nothing_moves_while_the_deployment_is_rolling_out(self) -> None:
        pods = [pod("a", "i5"), pod("b", "m3")]
        for reads in (deployment(observed=2), deployment(updated=1), deployment(ready=1), deployment(total=3)):
            with self.subTest(status=reads[0]["status"]):
                self.assertEqual(dns.cluster_dns_to_move(pods, FLEET, reads, 2), [])

    def test_nothing_moves_while_another_replica_is_not_ready_or_a_pod_is_being_deleted(self) -> None:
        for pods in ([pod("a", "i5", ready=False), pod("b", "m3")], [pod("a", "i5"), pod("b", "m3"), pod("c", "m1", deleting=True)], [pod("b", "m3")]):
            with self.subTest(pods=[p["metadata"]["name"] for p in pods]):
                self.assertEqual(dns.cluster_dns_to_move(pods, FLEET, deployment(), 2), [])

    def test_nothing_moves_while_more_pods_run_than_the_replicas(self) -> None:
        self.assertEqual(dns.cluster_dns_to_move([pod("a", "i5"), pod("b", "m3"), pod("c", "hygiea")], FLEET, deployment(), 2), [])

    def test_nothing_moves_when_no_free_non_voter_could_take_the_pod(self) -> None:
        nodes = [node("m3", voter=True), node("i5"), node("hygiea", ready=False), node("pi", cordoned=True), node("burst", taints=[{"key": "burst", "effect": "NoSchedule"}])]
        self.assertEqual(dns.cluster_dns_to_move([pod("a", "i5"), pod("b", "m3")], nodes, deployment(), 2), [])

    def test_nothing_moves_when_every_pod_is_off_the_voters(self) -> None:
        self.assertEqual(dns.cluster_dns_to_move([pod("a", "i5"), pod("b", "hygiea")], FLEET, deployment(), 2), [])

    def test_a_read_that_is_not_the_one_deployment_is_refused(self) -> None:
        for reads in ([], deployment() + deployment(), None):
            with self.subTest(reads=reads), self.assertRaises(Exception):
                dns.cluster_dns_to_move([pod("a", "i5"), pod("b", "m3")], FLEET, reads, 2)


class RoleWiringTest(unittest.TestCase):
    def test_the_default_is_two_replicas(self) -> None:
        self.assertEqual(DEFAULTS["github_runner_cluster_dns_replicas"], 2)

    def test_the_role_places_cluster_dns_after_waiting_for_the_nodes(self) -> None:
        names = [task.get("ansible.builtin.include_tasks") for task in MAIN]
        self.assertIn("cluster_dns.yml", names)
        self.assertLess(names.index("wait_for_nodes.yml"), names.index("cluster_dns.yml"))
        task = MAIN[names.index("cluster_dns.yml")]
        self.assertEqual(task["when"], "github_runner_cluster_wait_for_nodes | bool")


class NoKubernetesLookupTest(unittest.TestCase):
    """A lookup runs on the Ansible controller, never on the target, so a kubernetes.core lookup handed a target's kubeconfig path (github_runner_cluster_kubeconfig_path, say) reads the controller's file system: run from another machine, it fails "Invalid kube-config file". Every read of the cluster is a module, which runs on the target."""

    LOOKUP = re.compile(r"""\b(?:query|lookup)\(\s*['"]kubernetes\.core\.""")

    def test_no_task_template_or_playbook_of_the_collection_uses_a_kubernetes_lookup(self) -> None:
        patterns = ("roles/*/tasks/**/*.yml", "roles/*/handlers/**/*.yml", "roles/*/templates/**/*", "roles/*/defaults/**/*.yml", "roles/*/vars/**/*.yml", "playbooks/*.yml", "playbooks/tasks/**/*.yml")
        files = sorted({path for pattern in patterns for path in ROOT.glob(pattern) if path.is_file()})
        self.assertTrue(files)
        found = [f"{path.relative_to(ROOT)}:{number}" for path in files for number, line in enumerate(path.read_text().splitlines(), 1) if self.LOOKUP.search(line)]
        self.assertEqual(found, [])


if __name__ == "__main__":
    unittest.main()
