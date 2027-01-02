#!/usr/bin/env python3
"""Runs the host agent once for one Docker host of the mesh test (tests/mesh/run.sh's host_agent scenarios), as its unit does but for the checks that root alone owns the install: the real agent, the host's published state read with the host's own ServiceAccount token, the real per-host part of the role, Compose, the Lease and etcd. The test's nodes publish no API port and are on the mesh inside their containers alone, so every request goes through the node's container.

Usage: host_agent.py <directory> <index> <window> [killed]. <directory> holds credential.json and what the agent keeps between runs, <window> is the stability window in seconds, and `killed` ends the agent, as a power cut would, with the node's containers already removed and the new one not started. Prints the report's outcome as JSON.
"""

from __future__ import annotations

import getpass
import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("host_agent", ROOT / "roles" / "github_runner_cluster" / "files" / "host_agent" / "agent.py")
assert spec is not None and spec.loader is not None
agent = importlib.util.module_from_spec(spec)
spec.loader.exec_module(agent)


def main() -> None:
    directory, index, window = Path(sys.argv[1]), sys.argv[2], int(sys.argv[3])
    node = f"grtest-node{index}"
    containers = [f"{node}-k3s", f"{node}-agent"]
    ansible_playbook = shutil.which(os.environ.get("ANSIBLE_PLAYBOOK", "ansible-playbook"))
    assert ansible_playbook is not None
    settings = json.loads((ROOT / agent.SETTINGS_FILE).read_text())
    # What tasks/host_agent_install.yml records: read from the inventory, never from the published state it is compared with.
    inventory = json.loads(subprocess.run([str(Path(ansible_playbook).with_name("ansible-inventory")), "--inventory", str(directory.parent / "inventory.yml"), "--host", node], check=True, capture_output=True, text=True).stdout)
    configuration = {
        "namespace": "github-runner-hosts",
        "host": node,
        "node_name": node,
        "secret": f"host-state-{node}",
        "api_urls": ["https://127.0.0.1:6443", *(f"https://grtest-node{other}.mesh.grtest.internal:6443" for other in range(1, 5) if str(other) != index)],
        "user": getpass.getuser(),
        "home": os.environ["HOME"],
        "native": False,
        "path": os.environ["PATH"],
        "collection_version": os.environ["STATE_VERSION"],
        "collections_path": str(ROOT / "playbooks" / "collections"),
        "playbook": str(ROOT / "playbooks" / "host_agent.yml"),
        "ansible_playbook": ansible_playbook,
        "installed_variables": {name: inventory[name] for name in [*settings["published"], *settings["installed"]] if name in inventory},
        "node_containers": containers,
        "docker_environment": {},
        "annotation": "github-runner.exadev.com/host-agent",
        "apply": True,
        "restart": True,
        "update": False,
        "project_dir": str(directory.parent / node),
        "runner_wait_seconds": 120,
        "ready_seconds": 600,
        "stability_window_seconds": window,
        "lease_name": "fleet-regrade",
        "lease_namespace": "kube-system",
    }
    if sys.argv[4:] == ["killed"]:
        run_play = agent.run_play

        def cut(*arguments: object, part: str = "", **options: object) -> object:
            if part != "host_restart.yml":
                return run_play(*arguments, part=part, **options)
            for container in containers:
                subprocess.run(["docker", "rm", "--force", container], check=False, capture_output=True)
            print("killed", flush=True)
            os._exit(9)

        agent.run_play = cut
    report = agent.run_once(configuration, directory, owner=os.getuid())
    print(json.dumps({"result": report["result"], "failed": report["failed"], "would_change": report["would_change"], **report.get("apply", {"state": "none", "reasons": []})}))


if __name__ == "__main__":
    main()
