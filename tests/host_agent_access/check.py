#!/usr/bin/env python3
"""Drives the host agent's own cluster code against a real k3s (run.sh): with the ServiceAccount token the reconciler grants, the Lease, the Node list, etcd's check and the API server's start time; with a worker's own kubelet credential, what a restart does to its node. Exits non-zero on the first thing the API refuses or answers differently from what the agent reads."""

from __future__ import annotations

import base64
import getpass
import importlib.util
import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("host_agent", ROOT / "roles" / "github_runner_cluster" / "files" / "host_agent" / "agent.py")
assert spec is not None and spec.loader is not None
agent = importlib.util.module_from_spec(spec)
spec.loader.exec_module(agent)


def expect(what: str, ok: bool, detail: object = "") -> None:
    print(("ok " if ok else "FAIL ") + what + ("" if ok else f": {detail}"), flush=True)
    if not ok:
        sys.exit(1)


def main() -> None:
    port, server_name, agent_container, agent_name = int(sys.argv[1]), sys.argv[2], sys.argv[3], sys.argv[4]
    secret = json.loads(subprocess.check_output(["kubectl", "get", "secret", "host-agent-agent-token", "--namespace", "github-runner-hosts", "--output", "json"]))["data"]
    credential = {"token": base64.b64decode(secret["token"]).decode(), "ca": secret["ca.crt"]}
    document = {
        "node_name": agent_name,
        "node": {"address": "unused.invalid", "eligible": False},
        "cluster": {"datastore": "etcd", "role_controller": False, "api_port": port, "servers": [{"node_name": server_name, "address": "127.0.0.1"}]},
        "peers": [{"node_name": server_name, "address": "127.0.0.1"}],
    }
    configuration = {
        "api_urls": [f"https://127.0.0.1:{port}"],
        "node_name": agent_name,
        "collections_path": str(ROOT / "playbooks" / "collections"),
        "lease_name": "fleet-regrade",
        "lease_namespace": "kube-system",
        "user": getpass.getuser(),
        "home": os.environ["HOME"],
        "path": os.environ["PATH"],
        "docker_environment": {},
    }
    cluster = agent.Cluster(document, configuration, credential)
    refused = cluster.claim("check/first")
    expect("the Lease can be created", refused == "", refused)
    refused = cluster.claim("check/second")
    expect("a held Lease is refused", "held by check/first" in refused, refused)
    cluster.release("check/first")
    refused = cluster.claim("check/second")
    expect("a released Lease can be replaced", refused == "", refused)
    cluster.release("check/second")
    unhealthy = cluster.unhealthy()
    expect("the Nodes and each voter's etcd check read as healthy", unhealthy == [], unhealthy)
    unsettled = cluster.unsettled(1)
    expect("each voter's start time reads from /metrics", unsettled == [], unsettled)
    unsettled = cluster.unsettled(10**9)
    expect("a young voter is told apart", bool(unsettled), unsettled)

    shell = agent.NodeShell(configuration, agent_container)
    shell.cordon(True)
    nodes = {node["metadata"]["name"]: node for node in cluster.nodes() or []}
    expect("the node's credential cordons its own node", nodes[agent_name]["spec"].get("unschedulable") is True, nodes[agent_name]["spec"])
    pods = shell.runner_pods()
    expect("it lists its own node's pods", pods == 0, pods)
    shell.mark("applying:check")
    nodes = {node["metadata"]["name"]: node for node in cluster.nodes() or []}
    expect("it annotates its own node", nodes[agent_name]["metadata"]["annotations"].get(agent.RESTART_ANNOTATION) == "applying:check")
    shell.mark("")
    # A kubelet's Lease can follow its Node's Ready by a while on a new cluster; the agent's own wait retries for as long.
    expect("it reads its kubelet heartbeat", agent._until(lambda: shell.heartbeat()[:19] > shell.started()[:19], 120, time.sleep), "no heartbeat was read")
    shell.cordon(False)
    nodes = {node["metadata"]["name"]: node for node in cluster.nodes() or []}
    expect("it uncordons its own node", not nodes[agent_name]["spec"].get("unschedulable"), nodes[agent_name]["spec"])
    other = agent.NodeShell({**configuration, "node_name": server_name}, agent_container)
    try:
        other.cordon(True)
        expect("it cannot cordon another node", False, "the API allowed it")
    except OSError:
        expect("it cannot cordon another node", True)


if __name__ == "__main__":
    main()
