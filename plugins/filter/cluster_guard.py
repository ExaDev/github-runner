"""Filters the github_runner_cluster role uses before it restarts a node (moving its container between networks, resizing its Colima VM): whether the restart would be safe for the cluster, whether the fleet-regrade Lease that serialises such steps may be taken and how it is given back, whether the role controller holds it for a voter swap, during which no run of the role may change a node, whether every other server's k3s has run for long enough to count as settled, and whether the Docker host has an address on the LAN."""

from __future__ import annotations

import ipaddress
import json
import re
from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
from typing import Any

from ansible.errors import AnsibleFilterError

# The label ARC puts on every ephemeral runner pod (actions-runner-controller, controllers/actions.github.com/resourcebuilder.go, newEphemeralRunnerPod).
RUNNER_POD_LABEL = "actions-ephemeral-runner"
RUNNER_POD_LABEL_VALUE = "True"
# Labels k3s gives a server node (one that runs the API server and, on etcd, an etcd member).
SERVER_NODE_LABELS = ("node-role.kubernetes.io/control-plane", "node-role.kubernetes.io/etcd", "node-role.kubernetes.io/master")
FINISHED_POD_PHASES = ("Succeeded", "Failed")


def _labels(item: Mapping[str, Any]) -> Mapping[str, Any]:
    labels = item.get("metadata", {}).get("labels") or {}
    return labels if isinstance(labels, Mapping) else {}


def _ready(node: Mapping[str, Any]) -> bool:
    conditions = node.get("status", {}).get("conditions") or []
    return any(condition.get("type") == "Ready" and condition.get("status") == "True" for condition in conditions)


def _is_server(node: Mapping[str, Any]) -> bool:
    labels = _labels(node)
    return any(str(labels.get(label, "")).lower() == "true" for label in SERVER_NODE_LABELS)


def _etcd_healthy(result: Any) -> bool:
    """Whether one server's etcd read (an Ansible loop result of ``kubectl get --raw /readyz/etcd`` in its container) answered "ok"."""
    if not isinstance(result, Mapping) or result.get("unreachable") or result.get("skipped"):
        return False
    return result.get("rc") == 0 and str(result.get("stdout", "")).strip() == "ok"


def _reason(result: Mapping[str, Any]) -> str:
    """The last line of what a failed command or task said, or its exit status when it said nothing."""
    lines = [line.strip() for line in str(result.get("stderr", "") or result.get("msg", "") or "").splitlines() if line.strip()]
    return lines[-1] if lines else f"exit status {result.get('rc')}"


def cluster_restart_blockers(nodes: Any, pods: Any, node_name: Any, servers: Any, etcd_results: Any) -> list[str]:
    """Say why restarting (or recreating) this host's node now would be unsafe, or return an empty list when it would not be.

    A server node may restart only while the other servers whose node is Ready and whose own API server reports etcd healthy still form a majority of every server, so etcd keeps its quorum without this one; a cluster with this node as its only server has no quorum to lose. Whatever cannot be told counts against the restart: a server the inventory names whose node is missing or not labelled as a server, a node labelled as a server that the inventory does not name (its etcd was not read), and a server whose etcd read failed or could not reach its host. Any node may restart only while no ARC runner pod that has not finished is on it, since restarting the node ends the job that pod runs.

    :param nodes: the cluster's Node objects (``kubectl get nodes -o json``'s ``items``).
    :param pods: Pod objects (``kubectl get pods -A -o json``'s ``items``); pods on other nodes are ignored.
    :param node_name: this host's node name.
    :param servers: the node names of the cluster's servers as the inventory decides them (tasks/topology.yml), this host's included when it is one.
    :param etcd_results: the loop results of reading ``/readyz/etcd`` through each other server's container, each with the ``item`` it looped over: that server's entry of the topology's hosts as ``dict2items`` gives it (``key`` the host, ``value.node_name`` its node name); empty when this host is not a server.
    :returns: one sentence per reason not to restart, or an empty list.
    """
    if not all(isinstance(value, Sequence) and not isinstance(value, str) for value in (nodes, pods, servers, etcd_results)):
        raise AnsibleFilterError("The nodes, pods, servers and etcd results must be lists.")
    blockers: list[str] = []
    by_name = {node.get("metadata", {}).get("name"): node for node in nodes}
    if node_name not in by_name:
        blockers.append(f"This host's node, {node_name}, is not in the cluster's node list, so whether restarting it is safe cannot be told.")
        return blockers
    known = [str(name) for name in servers]
    unlabelled = sorted(name for name in known if name in by_name and not _is_server(by_name[name]))
    if unlabelled:
        blockers.append(f"The cluster does not label {', '.join(unlabelled)} as server nodes, though the inventory makes them servers, so whether etcd keeps its quorum cannot be told.")
    unknown = sorted(name for name, node in by_name.items() if _is_server(node) and name not in known)
    every_server = sorted(set(known) | set(unknown))
    if node_name in known and len(every_server) > 1:
        etcd_ok = {
            str(result["item"].get("value", {}).get("node_name")): _etcd_healthy(result)
            for result in etcd_results
            if isinstance(result, Mapping) and isinstance(result.get("item"), Mapping)
        }
        healthy = sorted(name for name in every_server if name != node_name and name in by_name and _ready(by_name[name]) and etcd_ok.get(name, False))
        majority = len(every_server) // 2 + 1
        if len(healthy) < majority:
            unhealthy = []
            for name in every_server:
                if name == node_name or name in healthy:
                    continue
                if name not in by_name:
                    unhealthy.append(f"{name} (not in the node list)")
                elif not _ready(by_name[name]):
                    unhealthy.append(f"{name} (not Ready)")
                elif name in unknown:
                    unhealthy.append(f"{name} (not in the inventory, so its etcd was not read)")
                else:
                    unhealthy.append(f"{name} (etcd not reported healthy)")
            blockers.append(
                f"Restarting {node_name} would leave {len(healthy)} of {len(every_server)} servers with a Ready node and a healthy etcd,"
                f" fewer than the {majority} etcd needs for quorum: {', '.join(unhealthy)}."
            )
    runners = sorted(
        pod.get("metadata", {}).get("namespace", "") + "/" + pod.get("metadata", {}).get("name", "")
        for pod in pods
        if pod.get("spec", {}).get("nodeName") == node_name
        and str(_labels(pod).get(RUNNER_POD_LABEL, "")) == RUNNER_POD_LABEL_VALUE
        and pod.get("status", {}).get("phase") not in FINISHED_POD_PHASES
    )
    if runners:
        blockers.append(f"Runner pods are still on {node_name} and would lose their jobs: {', '.join(runners)}. Cordon the node and wait for them to finish.")
    return blockers


# How ansible-core reports a task cut off by its timeout keyword: from 2.18 the result has a "timedout" key; before that only its message says so (as in plugins/filter/cluster_versions.py).
TIMEOUT_MESSAGES = ("failed to execute in the expected time frame", "Timed out after")


def cluster_guard_state(results: Any) -> dict[str, Any]:
    """Take the cluster's state from the first server that answered the guard's read (tasks/host_network.yml), or say why none did.

    :param results: the loop results of reading the nodes and this node's pods through each server of the inventory, each with its host as ``item`` and, on success, ``stdout`` holding ``{"nodes": ..., "pods": ...}``.
    :returns: ``{"state": {"nodes": [...], "pods": [...]}, "problem": ""}`` from the first that answered, or ``{"state": None, "problem": ...}`` saying why for each server, or that the inventory holds none.
    """
    if not isinstance(results, Sequence) or isinstance(results, str):
        raise AnsibleFilterError("The reads must be a list of loop results.")
    if not results:
        return {
            "state": None,
            "problem": "The inventory holds no server of this cluster (its servers are outside it, as for a host bootstrap.sh joins to a cluster), so the role cannot read the cluster to tell whether moving this node is safe. Move it by hand, following the role README's Networking section.",
        }
    reasons: list[str] = []
    for result in results:
        if not isinstance(result, Mapping):
            raise AnsibleFilterError(f"{result!r} is not a loop result.")
        host = str(result.get("item", "?"))
        if result.get("unreachable"):
            reasons.append(f"{host} could not be reached")
            continue
        message = str(result.get("msg", "") or "")
        if result.get("timedout") or any(text in message for text in TIMEOUT_MESSAGES):
            reasons.append(f"{host} did not answer within github_runner_cluster_cluster_read_timeout")
            continue
        if result.get("rc") != 0:
            reasons.append(f"{host} could not be read ({_reason(result)})")
            continue
        try:
            state = json.loads(str(result.get("stdout", "")))
        except ValueError:
            reasons.append(f"{host} gave an answer that is not the cluster's state")
            continue
        if isinstance(state, Mapping) and isinstance(state.get("nodes"), Mapping) and isinstance(state.get("pods"), Mapping):
            return {"state": {"nodes": state["nodes"].get("items", []), "pods": state["pods"].get("items", [])}, "problem": ""}
        reasons.append(f"{host} gave an answer that is not the cluster's state")
    return {"state": None, "problem": f"The cluster could not be read through any server of the inventory, so whether moving this node is safe cannot be told: {'; '.join(reasons)}."}


# The date and time of day, to the second, in both forms a server's start is read in: Docker's RFC 3339 (2026-12-21T11:32:07.123456789Z) and systemd's with --timestamp=utc (Mon 2026-12-21 11:32:07 UTC). Both are UTC.
_START_TIME = re.compile(r"(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2}:\d{2})")


def _utc_second(text: str) -> datetime | None:
    found = _START_TIME.search(text)
    return datetime.strptime(f"{found.group(1)}T{found.group(2)}", "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc) if found else None


def _span(seconds: int) -> str:
    return f"{seconds // 60}m{seconds % 60}s"


def cluster_unsettled_servers(reads: Any, window: Any, hostvars: Any) -> list[str]:
    """Name every other server whose k3s started too recently to be counted on while this server's etcd member is away, or return an empty list.

    A node stays Ready for the node controller's grace period after its k3s restarts, so Ready alone passes a server that restarted a minute ago or restarts every few minutes; taking a voter away forces a leader election, and a peer that restarts during it costs the cluster its quorum. A start that this run made itself and then waited for (the host's ``github_runner_cluster_settled_start``, recorded once its node was Ready on a heartbeat from that start) is no such sign, so it counts as settled while it is still the latest start.

    :param reads: the loop results of tasks/server_started_read.yml, each with its ``item`` (the server's entry of the topology's hosts as ``dict2items`` gives it) and, on success, ``stdout`` lines ``started=<time>``, ``now=<time>`` (the host's clock, so that no two clocks are compared) and ``restarts=<count>`` (empty when not known). :param window: how many seconds a server's k3s must have run, a positive integer. :param hostvars: Ansible's hostvars, read for each server's ``github_runner_cluster_settled_start``. :returns: one sentence per server that started within the window or whose start could not be read. :raises AnsibleFilterError: if the reads are not loop results with an item or the window is not a positive integer.
    """
    if not isinstance(reads, Sequence) or isinstance(reads, str):
        raise AnsibleFilterError("The reads must be a list of loop results.")
    if isinstance(window, bool) or not isinstance(window, int) or window <= 0:
        raise AnsibleFilterError(f"The stability window must be a positive number of seconds, not {window!r}.")
    if not isinstance(hostvars, Mapping):
        raise AnsibleFilterError("The hostvars must be a mapping of host names to their variables.")
    problems: list[str] = []
    for result in reads:
        if not isinstance(result, Mapping) or not isinstance(result.get("item"), Mapping) or not isinstance(result["item"].get("value"), Mapping):
            raise AnsibleFilterError(f"{result!r} is not a loop result over the topology's hosts.")
        host = str(result["item"]["key"])
        node = str(result["item"]["value"]["node_name"])
        if result.get("unreachable"):
            problems.append(f"server {node}'s host could not be reached to read when its k3s last started ({_reason(result)})")
            continue
        message = str(result.get("msg", "") or "")
        if result.get("timedout") or any(text in message for text in TIMEOUT_MESSAGES):
            problems.append(f"when server {node}'s k3s last started could not be read within github_runner_cluster_cluster_read_timeout")
            continue
        if result.get("rc") != 0:
            problems.append(f"when server {node}'s k3s last started could not be read ({_reason(result)})")
            continue
        fields = dict(line.split("=", 1) for line in str(result.get("stdout", "")).splitlines() if "=" in line)
        started_text = fields.get("started", "")
        started, now = _utc_second(started_text), _utc_second(fields.get("now", ""))
        if started is None or now is None:
            problems.append(f"when server {node}'s k3s last started could not be read (its host printed no start time)")
            continue
        # A host outside the inventory has no variables, and one whose start this run did not wait for has no recorded start.
        settled = hostvars[host].get("github_runner_cluster_settled_start") if host in hostvars else None
        if isinstance(settled, str) and _utc_second(settled) == started:
            continue
        age = int((now - started).total_seconds())
        if age >= window:
            continue
        restarts = fields.get("restarts", "").strip()
        counted = f" ({restarts} restarts recorded on its host)" if restarts.isdigit() else ""
        problems.append(f"server {node}'s k3s last started at {started.strftime('%Y-%m-%dT%H:%M:%SZ')}, {_span(age)} before this check, within the stability window of {_span(window)}{counted}")
    return problems


def addresses_in_network(lines: Any, network: Any) -> list[str]:
    """Return the IPv4 addresses in ``ip -4 -o addr show`` output that lie in a network.

    :param lines: the command's output lines, one address per line, such as ``2: eth0    inet 192.0.2.10/24 brd ...``.
    :param network: the network in CIDR notation, for example ``192.0.2.0/24``.
    :returns: the matching addresses, without their prefix length, in the order listed.
    :raises AnsibleFilterError: if the network is not a valid IPv4 network or the lines are not a list.
    """
    try:
        wanted = ipaddress.IPv4Network(str(network).strip(), strict=False)
    except ValueError as error:
        raise AnsibleFilterError(f"{network!r} is not an IPv4 network in CIDR notation, such as 192.0.2.0/24: {error}") from error
    if not isinstance(lines, Sequence) or isinstance(lines, str):
        raise AnsibleFilterError("The address lines must be a list.")
    found: list[str] = []
    for line in lines:
        fields = str(line).split()
        if "inet" not in fields or fields.index("inet") + 1 >= len(fields):
            continue
        address = ipaddress.IPv4Interface(fields[fields.index("inet") + 1]).ip
        if address in wanted:
            found.append(str(address))
    return found


def _micro_time(epoch: float) -> str:
    """A Lease timestamp (RFC 3339 in UTC with microseconds, as the API server's MicroTime) for an epoch time, to the second as fleet-regrade's core writes it (micro_time in files/regrade/fleet-regrade-core.sh)."""
    return datetime.fromtimestamp(int(epoch), tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000000Z")


def _epoch(stamp: str) -> float:
    return datetime.strptime(re.sub(r"\.[0-9]+Z$", "Z", stamp), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp()


def _lease_expires(spec: Mapping[str, Any]) -> float | None:
    """When a Lease's holder's time runs out, as epoch seconds: its renew time (its acquire time when it was never renewed) plus its duration, the rule lease_state applies in files/regrade/fleet-regrade-core.sh; None when it records neither time."""
    renewed = spec.get("renewTime") or spec.get("acquireTime")
    if not renewed:
        return None
    return _epoch(str(renewed)) + int(spec.get("leaseDurationSeconds") or 0)


def _lease_read(read: Any) -> dict[str, Any] | None | str:
    """The Lease a `kubectl get lease --output json` result holds, None when the API server answered that there is none, or the reason the read failed."""
    if not isinstance(read, Mapping):
        raise AnsibleFilterError("The Lease read must be a command result.")
    if read.get("rc") == 0:
        try:
            current = json.loads(str(read.get("stdout", "")))
        except ValueError:
            return "the API server's answer is not a Lease"
        return current if isinstance(current, dict) else "the API server's answer is not a Lease"
    detail = str(read.get("stderr", "") or read.get("msg", "")).strip()
    if "(NotFound)" in detail:
        return None
    return detail or f"kubectl exited with status {read.get('rc')}"


def cluster_lease_claim(read: Any, holder: Any, now: Any, duration: Any, name: Any, namespace: Any) -> dict[str, Any]:
    """Decide whether a holder may take a Lease, and give the Lease it would write: the protocol fleet-regrade's core follows (lease_state and acquire_lease in files/regrade/fleet-regrade-core.sh), so the two never step a node at the same time.

    A Lease nobody holds, whose holder's time has run out (renew time plus duration at or before now) or that the holder already holds is replaced, against the resourceVersion read so that the write fails if anyone changed it since; one that does not exist is created, which fails if anyone created it since; one another holds is refused.

    :param read: the result of `kubectl get lease <name> --namespace <namespace> --output json`, not failed by its own task. :param holder: the identity to hold it as. :param now: the epoch time to take and judge it at. :param duration: how many seconds it is held for if it is never given back. :param name: the Lease's name. :param namespace: its namespace.
    :returns: ``{"state": "absent" | "free" | "expired" | "mine" | "held" | "unreadable", "holder": <the current holder, empty for none>, "verb": "create" | "replace" | "" (refused), "manifest": <the Lease to write>, "problem": <why it could not be read, else empty>}``.
    """
    current = _lease_read(read)
    if isinstance(current, str):
        return {"state": "unreadable", "holder": "", "verb": "", "manifest": {}, "problem": current}
    stamp = _micro_time(float(now))
    manifest: dict[str, Any] = {
        "apiVersion": "coordination.k8s.io/v1",
        "kind": "Lease",
        "metadata": {"name": str(name), "namespace": str(namespace)},
        "spec": {"holderIdentity": str(holder), "leaseDurationSeconds": int(duration), "acquireTime": stamp, "renewTime": stamp},
    }
    if current is None:
        return {"state": "absent", "holder": "", "verb": "create", "manifest": manifest, "problem": ""}
    spec = current.get("spec") or {}
    current_holder = str(spec.get("holderIdentity") or "")
    expires = _lease_expires(spec)
    if not current_holder:
        state = "free"
    elif expires is None or expires <= float(now):
        state = "expired"
    elif current_holder == holder:
        state = "mine"
    else:
        return {"state": "held", "holder": current_holder, "verb": "", "manifest": {}, "problem": ""}
    manifest["metadata"]["resourceVersion"] = str((current.get("metadata") or {}).get("resourceVersion", ""))
    return {"state": state, "holder": current_holder, "verb": "replace", "manifest": manifest, "problem": ""}


def cluster_lease_release(read: Any, holder: Any) -> dict[str, Any]:
    """Give a Lease back if the holder still holds it, as fleet-regrade's core does (release_lease): the holder is cleared, so the next one does not wait for it to expire, and a Lease that has meanwhile passed to another, or gone, is left alone.

    :param read: the result of `kubectl get lease ... --output json`, as cluster_lease_claim takes it. :param holder: the identity it was taken as.
    :returns: ``{"verb": "replace" | "", "manifest": <the Lease with no holder, against the version read>}``; an empty verb writes nothing.
    """
    current = _lease_read(read)
    if not isinstance(current, dict) or str((current.get("spec") or {}).get("holderIdentity") or "") != holder:
        return {"verb": "", "manifest": {}}
    released = {**current, "spec": {**current["spec"], "holderIdentity": ""}}
    return {"verb": "replace", "manifest": released}


def cluster_role_lease_guard(reads: Any, holder: Any, swap_id_annotation: Any) -> dict[str, str]:
    """Say whether the role controller holds the regrade Lease, which it holds for the whole of a voter swap: while it does, a run of the role must change no node, so that it never undoes or races the swap.

    :param reads: the loop results of reading the Lease through each server of the inventory (tasks/role_lease_guard.yml), each with its host as ``item`` and ``stdout`` either "stopped" or "running", the reading host's clock as epoch seconds, then the Lease as ``kubectl get lease -o json`` prints it (nothing when there is none). :param holder: the holderIdentity the role controller takes the Lease as. :param swap_id_annotation: the annotation on the Lease that names the swap. :returns: ``state``, one of ``held`` (by the controller, and unexpired), ``free`` (no server runs, or the Lease is absent, has run out, is unheld or held by anything else, such as a regrading step) and ``unknown`` (no server answered and one could not be read), with ``message``, a sentence saying why. :raises AnsibleFilterError: if a server answered with something that is not a Lease.

    One answer decides, since every server's API reads the same Lease. Its expiry (_lease_expires, as cluster_lease_claim judges it) is compared with the clock of the host that read it, the clock the controller renews by.
    """
    if not isinstance(reads, Sequence) or isinstance(reads, str):
        raise AnsibleFilterError("The reads must be a list of loop results.")
    unread: list[str] = []
    for result in reads:
        if not isinstance(result, Mapping):
            raise AnsibleFilterError(f"{result!r} is not a loop result.")
        host = str(result.get("item", "?"))
        if result.get("unreachable") or result.get("rc") != 0:
            unread.append(f"{host} could not be read ({_reason(result)})")
            continue
        state, _, rest = str(result.get("stdout", "")).partition("\n")
        if state.strip() == "stopped":
            continue
        clock, _, text = rest.partition("\n")
        if state.strip() != "running" or not clock.strip().isdigit():
            raise AnsibleFilterError(f"{host} gave an answer that is not a read of the Lease: {result.get('stdout')!r}")
        if not text.strip():
            return {"state": "free", "message": f"there is no Lease (read through {host})"}
        try:
            lease = json.loads(text)
        except ValueError as exc:
            raise AnsibleFilterError(f"{host} gave a Lease that is not JSON: {exc}") from exc
        if not isinstance(lease, dict):
            raise AnsibleFilterError(f"{host} gave a Lease that is not an object: {text!r}")
        metadata = lease.get("metadata") or {}
        spec = lease.get("spec") or {}
        name = f"{metadata.get('namespace', '?')}/{metadata.get('name', '?')}"
        expires = _lease_expires(spec)
        if str(spec.get("holderIdentity") or "") != str(holder) or expires is None:
            return {"state": "free", "message": f"the Lease {name} is not held by {holder} (read through {host})"}
        if expires <= int(clock):
            return {"state": "free", "message": f"the Lease {name} that {holder} held has run out (read through {host})"}
        swap = str((metadata.get("annotations") or {}).get(str(swap_id_annotation)) or "")
        until = datetime.fromtimestamp(expires, tz=timezone.utc).isoformat(timespec="seconds")
        return {"state": "held", "message": f"the role controller ({holder}) holds the Lease {name} for the voter swap {swap or '(unnamed)'}, read through {host}, until {until} unless it renews it first"}
    if unread:
        return {"state": "unknown", "message": "whether the role controller holds the Lease cannot be told: " + "; ".join(unread)}
    return {"state": "free", "message": "no server of the inventory runs, so there is no Lease"}


class FilterModule:
    """Registers the cluster guard filters with Ansible."""

    def filters(self) -> dict[str, Any]:
        """Return the filters this plugin provides."""
        return {
            "cluster_restart_blockers": cluster_restart_blockers,
            "cluster_guard_state": cluster_guard_state,
            "addresses_in_network": addresses_in_network,
            "cluster_lease_claim": cluster_lease_claim,
            "cluster_lease_release": cluster_lease_release,
            "cluster_role_lease_guard": cluster_role_lease_guard,
            "cluster_unsettled_servers": cluster_unsettled_servers,
        }
