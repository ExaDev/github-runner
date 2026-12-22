"""The Docker CLI's context store as `colima stop` and `colima start` change it, for the tests' stand-ins. The store is the directory DOCKER_CONFIG names, as it is the CLI's; here it is one file, contexts.json. Colima runs `docker context rm --force <context>` when a profile stops, before it stops the VM, and only when `docker context inspect` finds the context; removing the current context makes `default` current. A start creates the context when it is missing and, with --activate=false, leaves the current one alone (environment/container/docker/context.go and docker.go in abiosoft/colima). A start also copies the registry certificates in the configuration's certs.d into the VM (environment/vm/lima/certs.go), so it needs the user's configuration, and one given the empty directory fails here.

Run as a program, `docker_context_store.py stop|start <context>` makes one of the two changes, for a stand-in that is a shell script.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

STORE = "contexts.json"
# What the role gives a stop, and must not give a start.
EMPTY = Path("/var/empty")


def write_contexts(config: Path, current: str, *contexts: str) -> None:
    """Make `config` a Docker CLI configuration with these contexts, `current` the one in use."""
    config.mkdir(parents=True, exist_ok=True)
    (config / STORE).write_text(json.dumps({"current": current, "contexts": sorted(contexts)}))


def read_contexts(config: Path) -> tuple[str, list[str]]:
    """The current context and the names of all of them; `default` and none for a configuration that has no store."""
    path = config / STORE
    if not path.exists():
        return "default", []
    state = json.loads(path.read_text())
    return state["current"], state["contexts"]


def colima(action: str, context: str) -> None:
    """Change the store DOCKER_CONFIG names as `colima stop` or `colima start --activate=false` does."""
    config = Path(os.environ["DOCKER_CONFIG"])
    if action == "start" and config == EMPTY:
        sys.exit("colima start without the user's Docker configuration copies no registry certificates into the VM and cannot create the context")
    current, contexts = read_contexts(config)
    if action == "stop" and context in contexts:
        write_contexts(config, "default" if current == context else current, *(name for name in contexts if name != context))
    elif action == "start" and context not in contexts:
        write_contexts(config, current, *contexts, context)


if __name__ == "__main__":
    colima(sys.argv[1], sys.argv[2])
