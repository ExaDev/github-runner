"""Tests for scripts/oom-watch.sh, which records the runner pods killed for running out of memory, run against a scripted stand-in for kubectl with the real bash and jq."""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import tempfile
import textwrap
import time
import unittest
from pathlib import Path
from typing import Any, Callable

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "oom-watch.sh"
NAMESPACE = "arc-runners-a"
FINISHED = "2026-01-01T10:00:00Z"

# `get pods --watch` and `get ephemeralrunners... --watch` replay the events in FAKE_STATE as kubectl prints them, one indented document after another; `get ephemeralrunner NAME` answers only for a runner that still exists. The ConfigMap is a file that `patch` rewrites, and patching fails while FAKE_STATE's patch_fails is positive.
FAKE_KUBECTL = textwrap.dedent(
    """\
    #!/usr/bin/env python3
    import json, os, sys
    args = sys.argv[1:]
    state = json.load(open(os.environ["FAKE_STATE"]))
    store = os.environ["FAKE_CONFIGMAP"]
    with open(os.environ["FAKE_LOG"], "a") as log:
        log.write(json.dumps(args) + "\\n")
    if state.get("block") and "--watch" in args:
        for event in state["pod_events" if args[1] == "pods" else "runner_events"]:
            print(json.dumps(event, indent=4), flush=True)
        os.execvp("sleep", ["sleep", "600"])
    if args[:2] == ["get", "pods"] and "--watch" in args:
        for event in state["pod_events"]:
            print(json.dumps(event, indent=4))
    elif args[:2] == ["get", "ephemeralrunners.actions.github.com"] and "--watch" in args:
        for event in state["runner_events"]:
            print(json.dumps(event, indent=4))
    elif args[:2] == ["get", "ephemeralrunners.actions.github.com"]:
        runner = state["runners"].get(args[2])
        if runner is None:
            sys.exit(1)
        print(json.dumps(runner))
    elif args[:2] == ["get", "configmap"]:
        sys.stdout.write(open(store).read())
    elif args[:2] == ["patch", "configmap"]:
        left = int(open(store + ".fails").read()) if os.path.exists(store + ".fails") else state["patch_fails"]
        if left > 0:
            open(store + ".fails", "w").write(str(left - 1))
            sys.exit(1)
        patch = json.load(open(args[args.index("--patch-file") + 1]))
        open(store, "w").write(patch["data"]["records"])
    else:
        sys.stderr.write("unexpected kubectl call: %s\\n" % args)
        sys.exit(2)
    """
)


def terminated(reason: str = "OOMKilled", finished: str = FINISHED, code: int = 137) -> dict[str, Any]:
    return {"terminated": {"reason": reason, "finishedAt": finished, "exitCode": code}}


def pod(
    name: str = "runners-a-abc-runner-xyz",
    containers: list[dict[str, Any]] | None = None,
    init: list[dict[str, Any]] | None = None,
    status: dict[str, Any] | None = None,
    event: str = "MODIFIED",
) -> dict[str, Any]:
    return {
        "type": event,
        "object": {
            "metadata": {"name": name, "namespace": NAMESPACE, "uid": f"uid-{name}", "labels": {"actions.github.com/scale-set-name": "runners-a"}},
            "spec": {"containers": [{"name": "runner", "resources": {"limits": {"memory": "8Gi"}}}], "initContainers": [{"name": "dind", "resources": {"limits": {"memory": "4Gi"}}}]},
            "status": {"containerStatuses": containers or [], "initContainerStatuses": init or [], **(status or {})},
        },
    }


def runner(name: str = "runners-a-abc-runner-xyz", event: str = "MODIFIED") -> dict[str, Any]:
    return {
        "type": event,
        "object": {"metadata": {"name": name, "namespace": NAMESPACE}, "status": {"jobRepositoryName": "example-org/example-repo", "jobWorkflowRef": "example-org/example-repo/.github/workflows/ci.yml@refs/heads/main", "jobDisplayName": "build", "workflowRunId": 42}},
    }


def status(name: str = "runner", **states: Any) -> dict[str, Any]:
    return {"name": name, "state": {"running": {}}, "lastState": {}, **states}


class OomWatchTest(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir)
        kubectl = self.dir / "kubectl"
        kubectl.write_text(FAKE_KUBECTL)
        kubectl.chmod(0o755)
        self.store = self.dir / "records.json"
        self.store.write_text("[]")

    def watch(self, pods: list[dict[str, Any]], runners: list[dict[str, Any]] | None = None, existing: dict[str, Any] | None = None, patch_fails: int = 0, **env: str) -> list[dict[str, Any]]:
        state = self.dir / "state.json"
        state.write_text(json.dumps({"pod_events": pods, "runner_events": runners or [], "runners": existing or {}, "patch_fails": patch_fails}))
        self.result = subprocess.run(
            ["bash", str(SCRIPT)],
            env={**os.environ, "PATH": f"{self.dir}{os.pathsep}{os.environ['PATH']}", "FAKE_STATE": str(state), "FAKE_CONFIGMAP": str(self.store), "FAKE_LOG": str(self.dir / "log"), "OOM_WATCH_ONCE": "true", "OOM_WATCH_RETRY_SECONDS": "1", **env},
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        )
        records: list[dict[str, Any]] = json.loads(self.store.read_text())
        return records

    def start(self, pods: list[dict[str, Any]], runners: list[dict[str, Any]] | None = None, timeout_seconds: int = 30) -> subprocess.Popen[str]:
        """The script as it runs in the pod, with watches that stay open, in a process group of its own so that everything it starts can be cleared up."""
        state = self.dir / "state.json"
        state.write_text(json.dumps({"block": True, "pod_events": pods, "runner_events": runners or [], "runners": {}, "patch_fails": 0}))
        process = subprocess.Popen(
            ["bash", str(SCRIPT)],
            env={**os.environ, "PATH": f"{self.dir}{os.pathsep}{os.environ['PATH']}", "FAKE_STATE": str(state), "FAKE_CONFIGMAP": str(self.store), "FAKE_LOG": str(self.dir / "log"), "OOM_WATCH_TIMEOUT_SECONDS": str(timeout_seconds)},
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            text=True,
            start_new_session=True,
        )

        def clear() -> None:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            process.wait()

        self.addCleanup(clear)
        return process

    def wait_for(self, condition: Callable[[], bool]) -> None:
        deadline = time.monotonic() + 20
        while not condition():
            self.assertLess(time.monotonic(), deadline, "timed out")
            time.sleep(0.1)

    def test_stops_when_its_pod_is_told_to(self) -> None:
        process = self.start([pod(containers=[status(state=terminated())])])
        self.wait_for(lambda: self.store.read_text() != "[]")
        process.send_signal(signal.SIGTERM)
        self.assertEqual(process.wait(timeout=10), 0)

    def test_exits_when_it_can_no_longer_take_events_so_the_container_restarts(self) -> None:
        # A runner name with a slash cannot be kept as a file, which stands for any failure while taking an event.
        process = self.start([], [runner(name="a/b")])
        self.assertNotEqual(process.wait(timeout=20), 0)

    def test_records_an_oom_killed_runner_with_its_job_and_limit(self) -> None:
        [record] = self.watch([pod(containers=[status(state=terminated())])], [runner()])
        self.assertEqual(self.result.returncode, 0, self.result.stderr)
        self.assertEqual(
            {key: record[key] for key in ("at", "scale_set", "cause", "container", "limit", "exit_code", "repository", "job", "run_id")},
            {"at": FINISHED, "scale_set": f"{NAMESPACE}/runners-a", "cause": "OOMKilled", "container": "runner", "limit": "8Gi", "exit_code": 137, "repository": "example-org/example-repo", "job": "build", "run_id": 42},
        )

    def test_records_a_killed_init_container_and_a_restarted_one(self) -> None:
        records = self.watch(
            [
                pod("a", init=[status("dind", state=terminated())]),
                pod("b", init=[status("dind", lastState=terminated())]),
            ]
        )
        self.assertEqual([(r["pod"], r["container"], r["limit"]) for r in records], [("a", "dind", "4Gi"), ("b", "dind", "4Gi")])

    def test_records_a_memory_eviction_and_ignores_other_endings(self) -> None:
        records = self.watch(
            [
                pod("memory", status={"phase": "Failed", "reason": "Evicted", "message": "The node was low on resource: memory. Threshold quantity: 100Mi"}),
                pod("disk", status={"phase": "Failed", "reason": "Evicted", "message": "The node was low on resource: ephemeral-storage."}),
                pod("failed", containers=[status(state=terminated("Error"))]),
                pod("done", containers=[status(state=terminated("Completed", code=0))]),
            ]
        )
        self.assertEqual([(r["pod"], r["cause"]) for r in records], [("memory", "Evicted")])

    def test_a_repeated_event_is_recorded_once(self) -> None:
        kill = pod(containers=[status(state=terminated())])
        self.watch([kill, {**kill, "type": "DELETED"}])
        self.assertEqual(len(self.watch([{**kill, "type": "ADDED"}])), 1)

    def test_the_job_is_kept_after_the_runner_object_is_deleted(self) -> None:
        [record] = self.watch([pod(containers=[status(state=terminated())])], [runner(), runner(event="DELETED")])
        self.assertEqual(record["job"], "build")

    def test_the_job_is_read_from_the_runner_when_the_watch_has_not_shown_it(self) -> None:
        name = "runners-a-abc-runner-xyz"
        [record] = self.watch([pod(containers=[status(state=terminated())])], existing={name: runner()["object"]})
        self.assertEqual(record["repository"], "example-org/example-repo")

    def test_a_kill_with_no_runner_object_is_still_recorded(self) -> None:
        [record] = self.watch([pod(containers=[status(state=terminated())])])
        self.assertIsNone(record["repository"])

    def test_the_record_keeps_the_newest_entries_up_to_its_bound(self) -> None:
        pods = [pod(f"p{i}", containers=[status(state=terminated(finished=f"2026-01-01T10:00:0{i}Z"))]) for i in range(4)]
        self.assertEqual([r["pod"] for r in self.watch(pods, OOM_WATCH_MAX_RECORDS="2")], ["p2", "p3"])

    def test_a_record_emptied_by_hand_still_takes_kills(self) -> None:
        self.store.write_text("")
        self.assertEqual(len(self.watch([pod(containers=[status(state=terminated())])])), 1, self.result.stderr)

    def test_a_failed_write_is_retried(self) -> None:
        records = self.watch([pod(containers=[status(state=terminated())])], patch_fails=1)
        self.assertEqual(len(records), 1, self.result.stderr)
        self.assertEqual(self.result.returncode, 0)

    def test_a_write_that_keeps_failing_is_reported(self) -> None:
        self.watch([pod(containers=[status(state=terminated())])], patch_fails=1000)
        self.assertNotEqual(self.result.returncode, 0)
        self.assertIn("could not record", self.result.stderr)

    def calls(self) -> list[list[str]]:
        log = self.dir / "log"
        return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []

    def test_every_scale_set_is_watched(self) -> None:
        self.watch([])
        watches = [call for call in self.calls() if "--watch" in call]
        self.assertEqual({call[1] for call in watches}, {"pods", "ephemeralrunners.actions.github.com"})
        for call in watches:
            self.assertIn("-A", call)
            # kubectl given --request-timeout no longer takes its in-cluster credentials and dials localhost.
            self.assertFalse(any(arg.startswith("--request-timeout") for arg in call), call)

    def test_a_watch_is_reopened_after_its_bound(self) -> None:
        self.start([], timeout_seconds=1)
        self.wait_for(lambda: sum(1 for call in self.calls() if "--watch" in call and call[1] == "pods") >= 2)

if __name__ == "__main__":
    unittest.main()
