"""Filters the github_runner_cluster role uses to place the cluster's DNS (tasks/cluster_dns.yml and tasks/cluster_dns_pass.yml): the patch that spreads k3s's CoreDNS Deployment over several nodes, preferring nodes that are not etcd voters, the check that says what is still wrong with where its pods run, the choice of the one pod to move off a voter when the scheduler has left it there, and the configuration the role adds to CoreDNS through k3s's coredns-custom ConfigMap."""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from typing import Any, NamedTuple

from ansible.errors import AnsibleFilterError

# The label k3s's packaged CoreDNS manifest gives its Deployment's pods (and kube-dns Service selector).
DNS_POD_LABEL = "k8s-app"
DNS_POD_LABEL_VALUE = "kube-dns"
# The label k3s gives a node that runs an etcd member, which the role controller moves with the vote.
VOTER_LABEL = "node-role.kubernetes.io/etcd"
HOSTNAME_KEY = "kubernetes.io/hostname"
# Two is the fewest replicas with which one node's restart leaves a pod answering.
MIN_REPLICAS = 2
# The ConfigMap k3s's packaged CoreDNS Deployment mounts, optionally, at /etc/coredns/custom: its Corefile imports every *.override key into the server block for "." and every *.server key as a server block of its own. k3s's manifest does not declare the ConfigMap, so k3s never writes or removes it; the role owns one key of it and leaves any other alone.
CUSTOM_CONFIGMAP = "coredns-custom"
CUSTOM_KEY = "github-runner-external-aaaa.override"
# The pod template annotation that carries a digest of the role's key, so that a change to the key rolls the pods out and every pod serves the new configuration at once, not whenever its kubelet next syncs the mounted ConfigMap and its reload plugin next looks.
CUSTOM_ANNOTATION = "github-runner.exadev.com/coredns-custom-sha256"
# The cluster's DNS domain: k3s's default, which the role never changes (it passes no --cluster-domain).
CLUSTER_DOMAIN = "cluster.local"
# The acl plugin (coredns/coredns plugin/acl) runs its rules in order, the first whose zone holds the name and whose policy matches deciding: allow hands the query on to the next plugin, filter answers NOERROR with no records. So AAAA queries for the cluster's own names go on to the kubernetes plugin unchanged, and any other name's AAAA query is answered empty, without asking upstream. acl runs before cache and kubernetes whatever the order of the Corefile (plugin.cfg fixes it).
EXTERNAL_AAAA_FILTER = f"""# Written by the github_runner_cluster role (github_runner_cluster_dns_filter_external_aaaa): the cluster has no IPv6 route, so an AAAA record for a name outside it only gives a client an address it cannot reach.
acl {CLUSTER_DOMAIN} {{
    allow type AAAA
}}
acl {{
    filter type AAAA
}}
"""
# The taint effects that keep a pod without a matching toleration off a node (PreferNoSchedule only lowers a node's score).
REPELLING_TAINT_EFFECTS = frozenset({"NoSchedule", "NoExecute"})


def _replicas(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < MIN_REPLICAS:
        raise AnsibleFilterError(f"github_runner_cluster_dns_replicas must be a whole number of at least {MIN_REPLICAS}, so that one node's restart leaves cluster DNS answering, not {value!r}.")
    return value


def cluster_dns_custom(filter_external_aaaa: Any) -> dict[str, str | None]:
    """Return the role's key of k3s's coredns-custom ConfigMap, as the ``data`` of a merge patch of it.

    :param filter_external_aaaa: github_runner_cluster_dns_filter_external_aaaa.
    :returns: ``{CUSTOM_KEY: EXTERNAL_AAAA_FILTER}`` when true, so CoreDNS answers AAAA queries for names outside the cluster with no records; ``{CUSTOM_KEY: None}`` when false, which a JSON merge patch reads as removing the key.
    :raises AnsibleFilterError: if ``filter_external_aaaa`` is not a boolean.
    """
    if not isinstance(filter_external_aaaa, bool):
        raise AnsibleFilterError(f"github_runner_cluster_dns_filter_external_aaaa must be true or false, not {filter_external_aaaa!r}.")
    return {CUSTOM_KEY: EXTERNAL_AAAA_FILTER if filter_external_aaaa else None}


def cluster_dns_patch(replicas: Any, custom: Any) -> dict[str, Any]:
    """Return a strategic merge patch for k3s's ``kube-system/coredns`` Deployment.

    :param replicas: github_runner_cluster_dns_replicas, at least two. :param custom: what cluster_dns_custom returned.
    :returns: the patch: ``replicas`` pods, never two on one node (a required pod anti-affinity on the hostname), preferring nodes without the etcd voter label, and a pod template annotation with the SHA-256 of the role's coredns-custom key (of the empty string when the key is removed). A preference, not a requirement, so that the pods still run on voters when no other node is Ready. k3s's packaged manifest sets none of these fields, so k3s's own reapply of that manifest (a three-way apply) leaves them in place.
    :raises AnsibleFilterError: if ``replicas`` is not a whole number of at least two, or ``custom`` is not what cluster_dns_custom returns.
    """
    count = _replicas(replicas)
    if not isinstance(custom, Mapping) or set(custom) != {CUSTOM_KEY} or not isinstance(custom[CUSTOM_KEY], (str, type(None))):
        raise AnsibleFilterError("cluster_dns_patch takes what cluster_dns_custom returns as its second argument.")
    digest = hashlib.sha256((custom[CUSTOM_KEY] or "").encode()).hexdigest()
    selector = {"matchLabels": {DNS_POD_LABEL: DNS_POD_LABEL_VALUE}}
    return {
        "spec": {
            "replicas": count,
            "template": {
                "metadata": {"annotations": {CUSTOM_ANNOTATION: digest}},
                "spec": {
                    "affinity": {
                        "nodeAffinity": {"preferredDuringSchedulingIgnoredDuringExecution": [{"weight": 100, "preference": {"matchExpressions": [{"key": VOTER_LABEL, "operator": "DoesNotExist"}]}}]},
                        "podAntiAffinity": {"requiredDuringSchedulingIgnoredDuringExecution": [{"labelSelector": selector, "topologyKey": HOSTNAME_KEY}]},
                    }
                },
            },
        }
    }


def _labels(item: Mapping[str, Any]) -> Mapping[str, Any]:
    labels = item.get("metadata", {}).get("labels") or {}
    return labels if isinstance(labels, Mapping) else {}


def _condition(item: Mapping[str, Any], kind: str) -> bool:
    return any(isinstance(c, Mapping) and c.get("type") == kind and c.get("status") == "True" for c in item.get("status", {}).get("conditions") or [])


def _tolerates(tolerations: Sequence[Mapping[str, Any]], taint: Mapping[str, Any]) -> bool:
    """Whether one of tolerations matches taint, by the rules of core/v1 Toleration: an empty key with operator Exists matches every taint; otherwise the keys are equal, an empty effect matches any effect, and operator Equal (the default) also needs equal values while Exists ignores them.

    The same rule as arc.py's _tolerates, repeated because arc.py is also loaded on its own, outside Ansible's collection loader (scripts/autoscaler.sh and the tests import the file by path), so neither file can import a shared module_utils.
    """
    for toleration in tolerations:
        key = toleration.get("key", "")
        operator = toleration.get("operator") or "Equal"
        if key == "" and operator == "Exists":
            return True
        if key != taint.get("key"):
            continue
        if toleration.get("effect") and toleration["effect"] != taint.get("effect"):
            continue
        if operator == "Exists" or toleration.get("value", "") == taint.get("value", ""):
            return True
    return False


class _Placement(NamedTuple):
    """Where the cluster's DNS pods run, as both filters below read it."""

    count: int
    live: list[Mapping[str, Any]]  # every pod not being deleted
    ready: list[Mapping[str, Any]]  # the live pods that report Ready
    on: list[str]  # the node of each Ready pod, in the order of ready
    voters_used: list[str]  # the etcd voters' nodes a Ready pod runs on, sorted
    free: list[str]  # Ready, schedulable non-voters that run no Ready pod and whose repelling taints every Ready pod tolerates, sorted


def _placement(pods: Any, nodes: Any, replicas: Any) -> _Placement:
    count = _replicas(replicas)
    if not isinstance(pods, list) or not isinstance(nodes, list):
        raise AnsibleFilterError("The cluster DNS filters take the resources lists of a Pod read and a Node read.")
    live = [p for p in pods if isinstance(p, Mapping) and not p.get("metadata", {}).get("deletionTimestamp")]
    ready = [p for p in live if _condition(p, "Ready")]
    on = [str(p.get("spec", {}).get("nodeName", "")) for p in ready]
    by_name = {str(n.get("metadata", {}).get("name")): n for n in nodes if isinstance(n, Mapping)}
    voters_used = sorted({name for name in on if VOTER_LABEL in _labels(by_name.get(name, {}))})
    # A node counts as free only if the scheduler would place a DNS pod there: a taint the pods do not tolerate (a disk-pressure or burst-node taint, say) would leave a pod moved off a voter Pending, or back on a voter.
    tolerations = [list(p.get("spec", {}).get("tolerations") or []) for p in ready]

    def admits(n: Mapping[str, Any]) -> bool:
        repelling = [t for t in n.get("spec", {}).get("taints") or [] if isinstance(t, Mapping) and t.get("effect") in REPELLING_TAINT_EFFECTS]
        return all(_tolerates(each, taint) for each in tolerations for taint in repelling)

    free = sorted(
        name
        for name, n in by_name.items()
        if VOTER_LABEL not in _labels(n) and _condition(n, "Ready") and not n.get("spec", {}).get("unschedulable") and name not in on and admits(n)
    )
    return _Placement(count, live, ready, on, voters_used, free)


def cluster_dns_problems(pods: Any, nodes: Any, deployments: Any, replicas: Any) -> list[str]:
    """Say what is wrong with where the cluster's DNS pods run, or return an empty list.

    :param pods: the ``resources`` of a Pod read of kube-system labelled ``k8s-app=kube-dns``. :param nodes: the ``resources`` of a Node read. :param deployments: the ``resources`` of a read of the ``kube-system/coredns`` Deployment. :param replicas: github_runner_cluster_dns_replicas.
    :returns: one sentence per problem: a Deployment that has not finished rolling out, so a pod of its earlier template may still be serving; fewer Ready pods than ``replicas`` (a pod being deleted or not Ready does not count); Ready pods on fewer distinct nodes than there are Ready pods; and a Ready pod on an etcd voter's node while a Ready, schedulable node that is not a voter, with no taint the pods do not tolerate, runs none.
    :raises AnsibleFilterError: if ``replicas`` is not valid, or a read is not what it should be.
    """
    placed = _placement(pods, nodes, replicas)
    count, on, voters_used, free = placed.count, placed.on, placed.voters_used, placed.free
    problems: list[str] = []
    if not _rolled_out(deployments, count):
        problems.append(f"The coredns Deployment has not finished rolling out to {count} updated, Ready replicas, so a pod of its earlier template may still be answering.")
    if len(placed.ready) < count:
        problems.append(f"{len(placed.ready)} Ready cluster DNS pod{'' if len(placed.ready) == 1 else 's'}, fewer than the {count} github_runner_cluster_dns_replicas asks for, so one node's restart can stop every pod's name lookups.")
    if len(set(on)) < len(on):
        problems.append(f"The {len(on)} Ready cluster DNS pods run on {len(set(on))} node{'' if len(set(on)) == 1 else 's'} ({', '.join(sorted(set(on)))}), so one node's restart stops more than one.")
    if voters_used and free:
        problems.append(f"Cluster DNS runs on the etcd voter{'' if len(voters_used) == 1 else 's'} {', '.join(voters_used)} while the Ready node{'' if len(free) == 1 else 's'} {', '.join(free)}, not voters, run{'s' if len(free) == 1 else ''} none; a voter's node container restarts whenever the control plane loses its leader election.")
    return problems


def _rolled_out(deployments: Any, count: int) -> bool:
    if not isinstance(deployments, list) or len(deployments) != 1 or not isinstance(deployments[0], Mapping):
        raise AnsibleFilterError("The cluster DNS filters take the resources list of a read of the kube-system/coredns Deployment, which holds that one Deployment.")
    deployment = deployments[0]
    status = deployment.get("status") or {}
    generation = deployment.get("metadata", {}).get("generation")
    observed = status.get("observedGeneration")
    if not isinstance(generation, int) or not isinstance(observed, int) or observed < generation:
        return False
    # status.replicas counts the old ReplicaSet's pods too, so it equals the rest only once no pod of an earlier template is left.
    return all(value == count for value in (deployment.get("spec", {}).get("replicas"), status.get("replicas"), status.get("updatedReplicas"), status.get("readyReplicas"), status.get("availableReplicas")))


def cluster_dns_to_move(pods: Any, nodes: Any, deployments: Any, replicas: Any) -> list[str]:
    """Choose the one cluster DNS pod to delete so that the scheduler places it again off an etcd voter, or none.

    The patch's node affinity is a preference the scheduler weighs only when it places a pod (IgnoredDuringExecution), so a pod stays on a voter it was put on while no non-voter could take it: during a rollout, when the old pod still held the free non-voter, or before a non-voter came Ready, or on a node the vote has since moved to. Deleting it lets its ReplicaSet create a replacement, which the scheduler then places on the free non-voter.

    :param pods: the ``resources`` of a Pod read of kube-system labelled ``k8s-app=kube-dns``. :param nodes: the ``resources`` of a Node read. :param deployments: the ``resources`` of a read of the ``kube-system/coredns`` Deployment. :param replicas: github_runner_cluster_dns_replicas.
    :returns: the name of one Ready pod on a voter, the first by name, while a free non-voter (as cluster_dns_problems counts one) runs none; an empty list unless the Deployment has finished rolling out, exactly ``replicas`` pods are live and every one is Ready, and none is being deleted, so a deletion never leaves fewer than ``replicas`` - 1 pods answering and the next waits for the last one's replacement.
    :raises AnsibleFilterError: if ``replicas`` is not valid, or a read is not what it should be.
    """
    placed = _placement(pods, nodes, replicas)
    if not _rolled_out(deployments, placed.count):
        return []
    if len(placed.live) != len(pods) or len(placed.ready) != placed.count or len(placed.live) != placed.count or not placed.free:
        return []
    on_voters = sorted(str(p.get("metadata", {}).get("name")) for p, where in zip(placed.ready, placed.on) if where in placed.voters_used)
    return on_voters[:1]


class FilterModule:
    def filters(self) -> dict[str, Any]:
        return {"cluster_dns_custom": cluster_dns_custom, "cluster_dns_patch": cluster_dns_patch, "cluster_dns_problems": cluster_dns_problems, "cluster_dns_to_move": cluster_dns_to_move}
