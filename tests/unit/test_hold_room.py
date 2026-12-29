"""Tests for scripts/hold-room.jq, which works out the node each waiting large runner pod is nominated to, run with the real jq."""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
CLASS = "github-runner-holds-room"

Json = dict[str, object]


def node(name: str, cpu: str = "8", memory: str = "28Gi", *, cordoned: bool = False, labels: dict[str, str] | None = None) -> Json:
    return {
        "metadata": {"name": name, "labels": labels or {}},
        "spec": {"unschedulable": cordoned},
        "status": {"allocatable": {"cpu": cpu, "memory": memory}, "conditions": [{"type": "Ready", "status": "True"}]},
    }


def pod(name: str, cpu: str, memory: str, *, on: str | None = None, holder: bool = False, runner: bool = True, nominated: str | None = None, created: str = "2026-01-01T00:00:00Z", hosts: list[str] | None = None) -> Json:
    spec: dict[str, object] = {"containers": [{"resources": {"requests": {"cpu": cpu, "memory": memory}}}]}
    status: dict[str, object] = {}
    if on is not None:
        spec["nodeName"] = on
    else:
        status["conditions"] = [{"type": "PodScheduled", "status": "False", "reason": "Unschedulable"}]
    if holder:
        spec["priorityClassName"] = CLASS
    if nominated is not None:
        status["nominatedNodeName"] = nominated
    if hosts is not None:
        spec["affinity"] = {"nodeAffinity": {"requiredDuringSchedulingIgnoredDuringExecution": {"nodeSelectorTerms": [{"matchExpressions": [{"key": "host", "operator": "In", "values": hosts}]}]}}}
    labels = {"actions-ephemeral-runner": "True"} if runner else {}
    return {"metadata": {"namespace": "ns", "name": name, "labels": labels, "creationTimestamp": created}, "spec": spec, "status": status}


def large(name: str, **kwargs: object) -> Json:
    return pod(name, "3500m", "10Gi", holder=True, **kwargs)  # type: ignore[arg-type]


@unittest.skipUnless(shutil.which("jq"), "jq is not installed")
class HoldRoomTest(unittest.TestCase):
    def nominations(self, pods: list[Json], nodes: list[Json]) -> dict[str, str]:
        with tempfile.TemporaryDirectory() as directory:
            nodes_file = Path(directory) / "nodes"
            nodes_file.write_text(json.dumps({"items": nodes}))
            result = subprocess.run(["jq", "-c", "-L", str(SCRIPTS), "--arg", "class", CLASS, "--slurpfile", "nodes", str(nodes_file), "-f", str(SCRIPTS / "hold-room.jq")], input=json.dumps({"items": pods}), capture_output=True, text=True, check=True)
        return {change["name"]: change["node"] for change in json.loads(result.stdout)}

    def test_a_full_node_that_could_take_the_pod_once_drained_is_nominated(self) -> None:
        busy = [pod(f"small-{i}", "1", "3Gi", on="a") for i in range(8)]
        self.assertEqual(self.nominations([*busy, large("big")], [node("a")]), {"big": "a"})

    def test_the_node_nearest_to_having_room_is_chosen(self) -> None:
        pods = [pod("s1", "7", "3Gi", on="a"), pod("s2", "2", "3Gi", on="b"), large("big")]
        self.assertEqual(self.nominations(pods, [node("a"), node("b")]), {"big": "b"})

    def test_a_nomination_that_can_still_be_met_is_kept(self) -> None:
        pods = [pod("s1", "7", "3Gi", on="a"), large("big", nominated="a")]
        self.assertEqual(self.nominations(pods, [node("a"), node("b")]), {})

    def test_room_already_held_is_not_held_twice(self) -> None:
        # Node a takes two of these beside its platform pod and node b one, so the fourth has nowhere to be held.
        waiting = [large(name, created=f"2026-01-01T00:0{minute}:00Z") for minute, name in enumerate(("first", "second", "third", "fourth"))]
        nominated = self.nominations([pod("platform", "200m", "1Gi", on="a", runner=False), *waiting], [node("a", "8"), node("b", "6", "14Gi")])
        self.assertEqual(sorted(nominated), ["first", "second", "third"])
        self.assertEqual(sorted(nominated.values()), ["a", "a", "b"])

    def test_a_large_pod_already_running_counts_against_the_node(self) -> None:
        pods = [large("running", on="a"), large("running-2", on="a"), large("waiting")]
        self.assertEqual(self.nominations(pods, [node("a")]), {})

    def test_a_node_the_pod_may_not_use_is_never_nominated(self) -> None:
        nodes = [node("cordoned", cordoned=True), node("elsewhere", labels={"host": "x"}), node("small", "2")]
        self.assertEqual(self.nominations([large("big", hosts=["cordoned", "small"])], nodes), {})

    def test_a_nomination_that_can_no_longer_be_met_is_withdrawn(self) -> None:
        self.assertEqual(self.nominations([large("big", nominated="a")], [node("a", cordoned=True)]), {"big": ""})

    def test_a_waiting_pod_of_no_holding_class_is_left_alone(self) -> None:
        self.assertEqual(self.nominations([pod("small", "1", "3Gi")], [node("a")]), {})

    def test_a_pod_that_requests_no_memory_is_placed_by_its_cpu(self) -> None:
        waiting = pod("big", "3500m", "0", holder=True)
        self.assertEqual(self.nominations([pod("s1", "7", "3Gi", on="a"), pod("s2", "2", "3Gi", on="b"), waiting], [node("a"), node("b")]), {"big": "b"})


if __name__ == "__main__":
    unittest.main()
