"""Tests for the cluster role's wait for its cluster DNS pods (tasks/cluster_dns.yml and tasks/cluster_dns_pass.yml), run through the role against stand-ins for kubernetes.core's k8s and k8s_info that keep a small cluster in a file: the Deployment's status follows its pods, a deleted pod is gone on the next read and its replacement placed as a scheduler would (a Ready, schedulable node without a DNS pod, a non-voter first, unless the test scripts the node), and a pod that is not Ready reports Ready on the read after. The filters' decisions are tested in test_cluster_dns.py."""

from __future__ import annotations

import json
import subprocess
import unittest
from typing import Any

from cluster_stand_ins import RoleTestCase

VOTER = {"node-role.kubernetes.io/control-plane": "true", "node-role.kubernetes.io/etcd": "true"}

# Stands in for kubernetes.core.k8s_info and kubernetes.core.k8s over $DOCKER_STUB/cluster.json ({"nodes": [{"name", "voter"}], "pods": [{"name", "node", "ready", "deleting", "stuck"}], "schedule": [node, ...]}), logging every call to k8s.log. A Pod read returns the pods as they are and then moves the cluster on one step: a deleted pod is gone and its replacement created, not Ready, on the first node of "schedule" or else on the node a scheduler would pick; a pod that is not Ready, unless "stuck", is Ready. A deletion under check mode changes nothing, as the real module's does.
STUB_MODULE = """from ansible.module_utils.basic import AnsibleModule
import json, os

ARGUMENTS = ("kubeconfig", "api_version", "definition", "kind", "label_selectors", "merge_type", "name", "namespace", "state")
STUB = os.environ["DOCKER_STUB"]
PATH = os.path.join(STUB, "cluster.json")


def node(entry):
    labels = {"node-role.kubernetes.io/control-plane": "true", "node-role.kubernetes.io/etcd": "true"} if entry.get("voter") else {}
    return {"metadata": {"name": entry["name"], "labels": labels}, "spec": {}, "status": {"conditions": [{"type": "Ready", "status": "True"}]}}


def pod(entry):
    metadata = {"name": entry["name"], "namespace": "kube-system", "labels": {"k8s-app": "kube-dns"}}
    if entry.get("deleting"):
        metadata["deletionTimestamp"] = "2026-12-21T12:00:00Z"
    return {"metadata": metadata, "spec": {"nodeName": entry["node"]}, "status": {"conditions": [{"type": "Ready", "status": "True" if entry.get("ready") else "False"}]}}


def deployment(cluster):
    live = [p for p in cluster["pods"] if not p.get("deleting")]
    ready = len([p for p in live if p.get("ready")])
    return {"metadata": {"name": "coredns", "namespace": "kube-system", "generation": 2}, "spec": {"replicas": 2}, "status": {"observedGeneration": 2, "replicas": len(cluster["pods"]), "updatedReplicas": len(cluster["pods"]), "readyReplicas": ready, "availableReplicas": ready}}


def step(cluster):
    pods = []
    for entry in cluster["pods"]:
        if entry.get("deleting"):
            continue
        if not entry.get("ready") and not entry.get("stuck"):
            entry["ready"] = True
        pods.append(entry)
    for entry in cluster["pods"]:
        if entry.get("deleting"):
            taken = {p["node"] for p in pods}
            if cluster.get("schedule"):
                where = cluster["schedule"].pop(0)
            else:
                where = sorted((n.get("voter", False), n["name"]) for n in cluster["nodes"] if n["name"] not in taken)[0][1]
            cluster["seq"] = cluster.get("seq", 0) + 1
            pods.append({"name": "coredns-new-%d" % cluster["seq"], "node": where, "ready": False})
    cluster["pods"] = pods


def main():
    module = AnsibleModule(argument_spec={key: {"type": "raw"} for key in ARGUMENTS}, supports_check_mode=True)
    params = module.params
    with open(PATH) as handle:
        cluster = json.load(handle)
    with open(os.path.join(STUB, "k8s.log"), "a") as log:
        log.write(json.dumps({"module": MODULE, "check_mode": module.check_mode, "kind": params["kind"], "state": params["state"], "name": params["name"], "kubeconfig": params["kubeconfig"]}) + "\\n")
    if MODULE == "k8s_info":
        if params["kind"] == "Node":
            found = [node(n) for n in cluster["nodes"]]
        elif params["kind"] == "Deployment":
            found = [deployment(cluster)]
        else:
            found = [pod(p) for p in cluster["pods"]]
            step(cluster)
        with open(PATH, "w") as handle:
            json.dump(cluster, handle)
        module.exit_json(changed=False, resources=found)
    if params["state"] == "absent" and params["kind"] == "Pod" and not module.check_mode:
        for entry in cluster["pods"]:
            if entry["name"] == params["name"]:
                entry["deleting"] = True
        with open(PATH, "w") as handle:
            json.dump(cluster, handle)
    module.exit_json(changed=True)


main()
"""

NODES = [{"name": "m3", "voter": True}, {"name": "m1", "voter": True}, {"name": "mini", "voter": True}, {"name": "i5"}, {"name": "hygiea"}]


class ConvergeTestCase(RoleTestCase):
    PASSES = 12

    def setUp(self) -> None:
        super().setUp()
        modules = self.work / "collections" / "ansible_collections" / "kubernetes" / "core" / "plugins" / "modules"
        modules.mkdir(parents=True)
        for module in ("k8s", "k8s_info"):
            (modules / f"{module}.py").write_text(STUB_MODULE.replace("MODULE", repr(module)))

    def cluster(self, pods: list[dict[str, Any]], nodes: list[dict[str, Any]] = NODES, schedule: tuple[str, ...] = ()) -> None:
        self.write("cluster.json", text=json.dumps({"nodes": nodes, "pods": pods, "schedule": list(schedule)}))

    def run_wait(self, check: bool = False) -> subprocess.CompletedProcess[str]:
        hosts, group_vars = self.hosts(("node1",))
        return self.run_tasks("cluster_dns", hosts, group_vars, "-e", f"github_runner_cluster_dns_passes={self.PASSES}", "-e", "github_runner_cluster_dns_pass_delay=0", check=check, limit="node1")

    def k8s_calls(self) -> list[dict[str, Any]]:
        path = self.stub / "k8s.log"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def deletions(self) -> list[str]:
        return [call["name"] for call in self.k8s_calls() if call["module"] == "k8s" and call["state"] == "absent" and not call["check_mode"]]

    def reads(self, kind: str) -> int:
        return len([call for call in self.k8s_calls() if call["module"] == "k8s_info" and call["kind"] == kind])

    def placement(self) -> list[tuple[str, bool]]:
        cluster = json.loads((self.stub / "cluster.json").read_text())
        return sorted((entry["node"], bool(entry.get("ready"))) for entry in cluster["pods"])


class ConvergeTest(ConvergeTestCase):
    def test_the_live_failure_moves_the_pod_off_the_voter_and_passes(self) -> None:
        # 21 December 2026: the rollout put the new pods on i5 and the voter m3, and the role's own check then never converged.
        self.cluster([{"name": "coredns-a", "node": "i5", "ready": True}, {"name": "coredns-b", "node": "m3", "ready": True}])
        result = self.run_wait()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.deletions(), ["coredns-b"])
        self.assertEqual(self.placement(), [("hygiea", True), ("i5", True)])

    def test_every_pass_reads_the_nodes_again_on_the_target(self) -> None:
        self.cluster([{"name": "coredns-a", "node": "i5", "ready": True}, {"name": "coredns-b", "node": "m3", "ready": True}])
        result = self.run_wait()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertGreater(self.reads("Pod"), 1)
        self.assertEqual(self.reads("Node"), self.reads("Pod"))
        self.assertTrue(all(call["kubeconfig"].endswith("/nodes/node1/kubeconfig/kubeconfig.yaml") for call in self.k8s_calls()), self.k8s_calls())

    def test_two_pods_on_voters_move_one_at_a_time(self) -> None:
        self.cluster([{"name": "coredns-a", "node": "m1", "ready": True}, {"name": "coredns-b", "node": "m3", "ready": True}])
        result = self.run_wait()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.deletions(), ["coredns-a", "coredns-b"])
        self.assertEqual(self.placement(), [("hygiea", True), ("i5", True)])
        # Between the two deletions the replacement of the first was read Ready.
        log = [call for call in self.k8s_calls() if call["module"] == "k8s" and call["state"] == "absent" or call["kind"] == "Pod"]
        first, second = (index for index, call in enumerate(log) if call["module"] == "k8s")
        self.assertGreaterEqual(second - first, 3, "a pass that saw the old pod going and one that saw its replacement starting came between")

    def test_pods_already_placed_change_nothing_in_one_pass(self) -> None:
        self.cluster([{"name": "coredns-a", "node": "i5", "ready": True}, {"name": "coredns-b", "node": "hygiea", "ready": True}])
        result = self.run_wait()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.deletions(), [])
        self.assertEqual(self.reads("Pod"), 1)

    def test_a_voter_is_kept_when_no_non_voter_is_free(self) -> None:
        self.cluster([{"name": "coredns-a", "node": "i5", "ready": True}, {"name": "coredns-b", "node": "m3", "ready": True}], nodes=[{"name": "m3", "voter": True}, {"name": "i5"}])
        result = self.run_wait()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.deletions(), [])

    def test_nothing_is_deleted_while_the_other_replica_is_not_ready_and_the_run_fails(self) -> None:
        self.cluster([{"name": "coredns-a", "node": "i5", "ready": False, "stuck": True}, {"name": "coredns-b", "node": "m3", "ready": True}])
        result = self.run_wait()
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.deletions(), [])
        self.assertEqual(self.reads("Pod"), self.PASSES)
        self.assertIn("1 Ready cluster DNS pod", result.stdout)

    def test_a_pod_the_scheduler_keeps_putting_on_a_voter_fails_the_run_after_the_last_pass(self) -> None:
        self.cluster([{"name": "coredns-a", "node": "i5", "ready": True}, {"name": "coredns-b", "node": "m3", "ready": True}], schedule=("m3",) * self.PASSES)
        result = self.run_wait()
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.reads("Pod"), self.PASSES)
        # A move takes three passes (the deletion, the old pod gone and its replacement starting, the replacement Ready), and the next deletion waits for all three, so the passes bound the deletions. The last pass can land anywhere in a move, so the message is read for the failure, not for which problem it names.
        deletions = self.deletions()
        self.assertGreaterEqual(len(deletions), 2, deletions)
        self.assertLessEqual(len(deletions), -(-self.PASSES // 3), deletions)
        # coredns-b ran on m3, and the schedule put every replacement back there.
        self.assertEqual(deletions, ["coredns-b"] + [f"coredns-new-{number}" for number in range(1, len(deletions))])
        self.assertIn("Cluster DNS is not placed", result.stdout)

    def test_check_mode_patches_and_deletes_nothing_and_reports_the_cluster_as_it_is(self) -> None:
        self.cluster([{"name": "coredns-a", "node": "i5", "ready": True}, {"name": "coredns-b", "node": "m3", "ready": True}])
        result = self.run_wait(check=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.deletions(), [])
        self.assertTrue(all(call["check_mode"] for call in self.k8s_calls() if call["module"] == "k8s"), self.k8s_calls())
        self.assertEqual(self.reads("Pod"), 1)
        self.assertEqual(self.placement(), [("i5", True), ("m3", True)])
        self.assertIn("Cluster DNS runs on the etcd voter m3", result.stdout)


if __name__ == "__main__":
    unittest.main()
