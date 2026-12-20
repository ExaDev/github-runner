"""Filters the github_runner_cluster role uses to place the cluster's DNS (tasks/cluster_dns.yml): the patch that spreads k3s's CoreDNS Deployment over several nodes, preferring nodes that are not etcd voters, and the check that says what is still wrong with where its pods run."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from ansible.errors import AnsibleFilterError

# The label k3s's packaged CoreDNS manifest gives its Deployment's pods (and kube-dns Service selector).
DNS_POD_LABEL = "k8s-app"
DNS_POD_LABEL_VALUE = "kube-dns"
# The label k3s gives a node that runs an etcd member, which the role controller moves with the vote.
VOTER_LABEL = "node-role.kubernetes.io/etcd"
HOSTNAME_KEY = "kubernetes.io/hostname"
# Two is the fewest replicas with which one node's restart leaves a pod answering.
MIN_REPLICAS = 2


def _replicas(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < MIN_REPLICAS:
        raise AnsibleFilterError(f"github_runner_cluster_dns_replicas must be a whole number of at least {MIN_REPLICAS}, so that one node's restart leaves cluster DNS answering, not {value!r}.")
    return value


def cluster_dns_patch(replicas: Any) -> dict[str, Any]:
    """Return a strategic merge patch for k3s's ``kube-system/coredns`` Deployment.

    :param replicas: github_runner_cluster_dns_replicas, at least two.
    :returns: the patch: ``replicas`` pods, never two on one node (a required pod anti-affinity on the hostname), preferring nodes without the etcd voter label. A preference, not a requirement, so that the pods still run on voters when no other node is Ready. k3s's packaged manifest sets neither field, so k3s's own reapply of that manifest (a three-way apply) leaves them in place.
    :raises AnsibleFilterError: if ``replicas`` is not a whole number of at least two.
    """
    count = _replicas(replicas)
    selector = {"matchLabels": {DNS_POD_LABEL: DNS_POD_LABEL_VALUE}}
    return {
        "spec": {
            "replicas": count,
            "template": {
                "spec": {
                    "affinity": {
                        "nodeAffinity": {"preferredDuringSchedulingIgnoredDuringExecution": [{"weight": 100, "preference": {"matchExpressions": [{"key": VOTER_LABEL, "operator": "DoesNotExist"}]}}]},
                        "podAntiAffinity": {"requiredDuringSchedulingIgnoredDuringExecution": [{"labelSelector": selector, "topologyKey": HOSTNAME_KEY}]},
                    }
                }
            },
        }
    }


def _labels(item: Mapping[str, Any]) -> Mapping[str, Any]:
    labels = item.get("metadata", {}).get("labels") or {}
    return labels if isinstance(labels, Mapping) else {}


def _condition(item: Mapping[str, Any], kind: str) -> bool:
    return any(isinstance(c, Mapping) and c.get("type") == kind and c.get("status") == "True" for c in item.get("status", {}).get("conditions") or [])


def cluster_dns_problems(pods: Any, nodes: Any, replicas: Any) -> list[str]:
    """Say what is wrong with where the cluster's DNS pods run, or return an empty list.

    :param pods: the ``resources`` of a Pod read of kube-system labelled ``k8s-app=kube-dns``. :param nodes: the ``resources`` of a Node read. :param replicas: github_runner_cluster_dns_replicas.
    :returns: one sentence per problem: fewer Ready pods than ``replicas`` (a pod being deleted or not Ready does not count); Ready pods on fewer distinct nodes than there are Ready pods; and a Ready pod on an etcd voter's node while a Ready, schedulable node that is not a voter runs none.
    :raises AnsibleFilterError: if ``replicas`` is not valid, or either read is not a list.
    """
    count = _replicas(replicas)
    if not isinstance(pods, list) or not isinstance(nodes, list):
        raise AnsibleFilterError("cluster_dns_problems takes the resources lists of a Pod read and a Node read.")
    ready = [p for p in pods if isinstance(p, Mapping) and not p.get("metadata", {}).get("deletionTimestamp") and _condition(p, "Ready")]
    on = [str(p.get("spec", {}).get("nodeName", "")) for p in ready]
    problems: list[str] = []
    if len(ready) < count:
        problems.append(f"{len(ready)} Ready cluster DNS pod{'' if len(ready) == 1 else 's'}, fewer than the {count} github_runner_cluster_dns_replicas asks for, so one node's restart can stop every pod's name lookups.")
    if len(set(on)) < len(on):
        problems.append(f"The {len(on)} Ready cluster DNS pods run on {len(set(on))} node{'' if len(set(on)) == 1 else 's'} ({', '.join(sorted(set(on)))}), so one node's restart stops more than one.")
    by_name = {str(n.get("metadata", {}).get("name")): n for n in nodes if isinstance(n, Mapping)}
    voters_used = sorted({name for name in on if VOTER_LABEL in _labels(by_name.get(name, {}))})
    free = sorted(
        name
        for name, n in by_name.items()
        if VOTER_LABEL not in _labels(n) and _condition(n, "Ready") and not n.get("spec", {}).get("unschedulable") and name not in on
    )
    if voters_used and free:
        problems.append(f"Cluster DNS runs on the etcd voter{'' if len(voters_used) == 1 else 's'} {', '.join(voters_used)} while the Ready node{'' if len(free) == 1 else 's'} {', '.join(free)}, not voters, run{'s' if len(free) == 1 else ''} none; a voter's node container restarts whenever the control plane loses its leader election.")
    return problems


class FilterModule:
    def filters(self) -> dict[str, Any]:
        return {"cluster_dns_patch": cluster_dns_patch, "cluster_dns_problems": cluster_dns_problems}
