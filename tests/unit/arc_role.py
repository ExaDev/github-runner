"""Shared reader of the ARC role's main task file, for the tests of the order its steps run in."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

ROLE = Path(__file__).resolve().parents[2] / "roles" / "github_runner_arc"


def locked_steps() -> list[dict[str, Any]]:
    """The steps tasks/main.yml runs against the cluster, in order: those of the block that holds the deploy lock (tasks/deploy_lock.yml)."""
    [install] = [task for task in yaml.safe_load((ROLE / "tasks" / "main.yml").read_text()) if task.get("name") == "Install into the cluster"]
    [locked] = [task for task in install["block"] if "block" in task]
    steps: list[dict[str, Any]] = locked["block"]
    return steps
