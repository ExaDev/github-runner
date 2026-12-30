"""Records, for the host agent, each task's name and file, whether it would change or failed, and where it was delegated, and nothing of its result, which may quote a value."""

from __future__ import annotations

import json
import os
from typing import Any

from ansible.plugins.callback import CallbackBase


class CallbackModule(CallbackBase):
    CALLBACK_VERSION = 2.0
    CALLBACK_TYPE = "aggregate"
    CALLBACK_NAME = "host_agent_report"
    CALLBACK_NEEDS_ENABLED = True

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.records: list[dict[str, Any]] = []

    def _record(self, result: Any, failed: bool) -> None:
        task = result._task
        self.records.append({"task": task.get_name(), "file": os.path.basename(task.get_path().rsplit(":", 1)[0]), "changed": bool(result._result.get("changed")), "failed": failed, "delegate_to": task.delegate_to})

    def v2_runner_on_ok(self, result: Any) -> None:
        self._record(result, failed=False)

    def v2_runner_on_failed(self, result: Any, ignore_errors: bool = False) -> None:
        self._record(result, failed=not ignore_errors)

    def v2_runner_on_unreachable(self, result: Any) -> None:
        self._record(result, failed=True)

    def v2_playbook_on_stats(self, stats: Any) -> None:
        with open(os.environ["HOST_AGENT_RECORDS"], "w", encoding="utf-8") as records:
            json.dump(self.records, records)
