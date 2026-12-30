#!/usr/bin/env python3
"""Drives the host agent's own restart of a native agent node on the host itself (tests/mesh/run.sh native_server): the cordon, the wait for runner pods, the Node annotation, a real restart of k3s-agent and the wait for the kubelet's heartbeat from after it, all with the node's own kubelet credential. The Lease and the cluster's health are tests/host_agent_access's to check, so here they are stood in."""

from __future__ import annotations

import importlib.util
import subprocess
import sys
import tempfile
import time
from pathlib import Path

spec = importlib.util.spec_from_file_location("host_agent", sys.argv[1])
assert spec is not None and spec.loader is not None
agent = importlib.util.module_from_spec(spec)
spec.loader.exec_module(agent)


class HealthyCluster:
    def unhealthy(self) -> list[str]:
        return []


def start() -> tuple[list[dict[str, object]], int]:
    subprocess.run(["systemctl", "restart", "k3s-agent"], check=True)
    return [], 0


def main() -> None:
    node = sys.argv[2]
    configuration = {
        "node_name": node,
        "kubectl": ["/usr/local/bin/k3s", "kubectl", "--kubeconfig=/var/lib/rancher/k3s/agent/kubelet.kubeconfig"],
        "user": "root",
        "home": "/root",
        "path": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
        "docker_environment": {},
        "runner_wait_seconds": 120,
        "ready_seconds": 300,
    }
    directory = Path(tempfile.mkdtemp())
    shell = agent.NativeShell(configuration)
    state, reasons, touched = agent.recreate(configuration, HealthyCluster(), shell, directory, "0" * 64, start, time.sleep, lambda: [])
    print(state, reasons)
    if (state, touched) != ("restarted", True) or (directory / agent.CORDON_MARKER).exists():
        sys.exit(1)


if __name__ == "__main__":
    main()
