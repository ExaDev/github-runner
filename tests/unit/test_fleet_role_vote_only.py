"""Tests for the role controller's vote-only state: scripts/fleet-role-vote-only.jq alone, played over hours of a host's life a pass at a time, and scripts/fleet-role.sh, whose pass sets and lifts the taint against a stand-in for kubectl. The two are held to one invariant: a server whose host is overloaded, whose path is slow or which keeps dropping out takes no new pod, keeps its vote and its running pods, and takes pods again only after a run of health longer than any it has broken."""

from __future__ import annotations

import json
import re
import subprocess
import time
import unittest
from collections.abc import Callable
from pathlib import Path
from typing import Any

from fleet_role_support import (
    summarise,
    CONTROLLER_ENV,
    ELECTION_TIMEOUT_MS,
    ELIGIBLE_LABEL,
    ROOT,
    SAMPLE_SECONDS,
    SCRIPTS,
    VOTER_LABEL,
    WINDOW_SAMPLES,
    WINDOW_SECONDS,
    Cluster,
    entry,
    node,
    sample,
    times,
)

HEARTBEAT_MS = ELECTION_TIMEOUT_MS / 10
JOB_SECONDS = 360 * 60
KEY = "github-runner.exadev.com/vote-only"
TAINT = {"key": KEY, "value": "fleet-role", "effect": "NoSchedule"}
OTHER_TAINT = {"key": "node-taint.github-runner.exadev.com/pooled-only", "value": "true", "effect": "NoSchedule"}
MINUTE = 60
HOUR = 60 * MINUTE

PROGRAM = """
include "fleet-role-stats";
include "fleet-role-vote-only";
# Plays the passes in the input, each giving the next what it published and the taint its action left, as the cluster does.
reduce .passes[] as $p ({hosts: null, held: false, note: null, out: []};
  . as $state
  | ({metadata: {name: "a", labels: $p.labels, annotations: (if .note == null then {} else {"KEY": .note} end)},
      spec: {taints: (if .held then [TAINT] else [] end)},
      status: {conditions: [{type: "Ready", status: $p.status, lastTransitionTime: ($p.transition | todate)}]}}) as $node
  | ($p.config + {pressure_threshold: 0, available_floor_percent: 0}) as $limit
  | vote_only({config: $p.config, nodes: [$node], probes: {a: ({samples: $p.samples} | window_summary($limit; "a"; {a: $p.transition}))}, previous: $state.hosts}) as $r
  | .hosts = $r.hosts
  | (reduce $r.actions[] as $a (.; if $a.kind == "hold" then .held = true | .note = ({since: $a.since} | tojson) else .held = false | .note = null end))
  | .out += [{t: $p.config.now, held, actions: [$r.actions[].kind], host: $r.hosts.a}])
| .out
""".replace("KEY", KEY).replace("TAINT", json.dumps(TAINT))


def play(hours: float, *, ready: Callable[[int], bool] = lambda t: True, late: Callable[[int], float] = lambda t: 0.0, stalled: Callable[[int], float] | None = None, server: bool = True, period: int = MINUTE) -> list[dict[str, Any]]:
    """One host's life, a pass a `period`, from its readiness and how long its processes are held up at each moment (seconds from the start): late in a sample's own reading, stalled (late when it is not given) over the whole period before the sample. The samples are one each SAMPLE_SECONDS while it is Ready, as its probe publishes them."""
    start = 1_800_000_000
    labels = {VOTER_LABEL: "true"} if server else {ELIGIBLE_LABEL: "true"}
    passes: list[dict[str, Any]] = []
    transition, was = -24 * HOUR, True
    # A day of health behind it.
    samples = [{"t": start + t, "late_ms": 0.0} for t in range(-WINDOW_SECONDS, 0, SAMPLE_SECONDS)]
    for t in range(0, int(hours * HOUR), SAMPLE_SECONDS):
        now = ready(t)
        if now != was:
            transition, was = t, now
        if now:
            samples = [*samples, {"t": start + t, "late_ms": late(t), "stall_ms": (stalled or late)(t)}][-WINDOW_SAMPLES:]
        if t % period == 0:
            config = {"now": start + t, "election_timeout_ms": ELECTION_TIMEOUT_MS, "sample_seconds": SAMPLE_SECONDS, "voter_label": VOTER_LABEL, "eligible_label": ELIGIBLE_LABEL, "vote_only": True}
            passes.append({"config": config, "labels": labels, "status": "True" if now else "Unknown", "transition": start + transition, "samples": samples})
    completed = subprocess.run(["jq", "-c", "-L", str(SCRIPTS), PROGRAM], input=json.dumps({"passes": passes}), capture_output=True, text=True, check=False)
    assert completed.returncode == 0, completed.stderr
    return [{**step, "t": step["t"] - start} for step in json.loads(completed.stdout)]


def changes(steps: list[dict[str, Any]]) -> list[tuple[str, int]]:
    return [(action, step["t"]) for step in steps for action in step["actions"]]


class FlapTest(unittest.TestCase):
    def test_a_host_that_stays_ready_is_never_held(self) -> None:
        self.assertEqual(changes(play(8)), [])

    def test_one_spell_is_a_restart_and_holds_nothing(self) -> None:
        self.assertEqual(changes(play(8, ready=lambda t: not HOUR <= t < HOUR + 5 * MINUTE)), [])

    def test_two_spells_further_apart_than_the_longest_default_job_hold_nothing(self) -> None:
        gap = JOB_SECONDS + 10 * MINUTE
        self.assertEqual(changes(play(9, ready=lambda t: not (HOUR <= t < HOUR + 3 * MINUTE or HOUR + gap <= t < HOUR + gap + 3 * MINUTE))), [])

    def test_a_host_that_keeps_dropping_out_is_held_from_the_second_spell_until_it_stops_whatever_the_interval(self) -> None:
        for interval in (10, 25, 40, 90, 150):
            with self.subTest(minutes=interval):
                spells = 6
                stop = spells * interval * MINUTE
                steps = play(stop / HOUR + 8, ready=lambda t, i=interval, s=stop: not (i * MINUTE <= t < s + 3 * MINUTE and t % (i * MINUTE) < 3 * MINUTE), period=MINUTE)
                [hold, release] = changes(steps)
                self.assertEqual(hold, ("hold", 2 * interval * MINUTE))
                self.assertEqual(release[0], "release")
                healthy_from = stop + 3 * MINUTE
                needed = max(interval * MINUTE, WINDOW_SECONDS)
                self.assertGreaterEqual(release[1], healthy_from + needed)
                self.assertLessEqual(release[1], healthy_from + needed + 2 * MINUTE)

    def test_a_spell_that_began_and_ended_between_two_passes_counts(self) -> None:
        steps = play(3, ready=lambda t: not (HOUR + 15 <= t < HOUR + 45 or 2 * HOUR + 15 <= t < 2 * HOUR + 45))
        self.assertEqual(changes(steps)[0][0], "hold")

    def test_a_spell_that_goes_from_false_to_unknown_is_one_spell(self) -> None:
        # The kubelet reports itself not ready, then stops reporting: the condition changes twice and the node went once.
        base = {"config": {"now": 10_000, "election_timeout_ms": ELECTION_TIMEOUT_MS, "sample_seconds": SAMPLE_SECONDS, "voter_label": VOTER_LABEL, "eligible_label": ELIGIBLE_LABEL, "vote_only": True}, "labels": {VOTER_LABEL: "true"}, "samples": []}
        passes = [{**base, "status": status, "transition": at} for status, at in (("True", 0), ("False", 9_000), ("Unknown", 9_060), ("True", 9_120))]
        completed = subprocess.run(["jq", "-c", "-L", str(SCRIPTS), PROGRAM], input=json.dumps({"passes": passes}), capture_output=True, text=True, check=True)
        self.assertEqual(json.loads(completed.stdout)[-1]["host"]["spells"], [9_000])


class OverloadTest(unittest.TestCase):
    def test_a_host_held_up_for_a_heartbeat_in_half_a_window_is_held_until_the_tail_is_under_it(self) -> None:
        steps = play(4, late=lambda t: HEARTBEAT_MS if HOUR <= t < 2 * HOUR else 0.0)
        [hold, release] = changes(steps)
        self.assertEqual(hold[0], "hold")
        self.assertAlmostEqual(hold[1], HOUR + WINDOW_SECONDS / 2, delta=MINUTE)
        self.assertEqual(release[0], "release")
        # One reading of the window may still be over, so the lift is a window after the last but one.
        self.assertAlmostEqual(release[1], 2 * HOUR + WINDOW_SECONDS, delta=MINUTE)

    def test_a_burst_shorter_than_half_a_window_holds_nothing(self) -> None:
        self.assertEqual(changes(play(3, late=lambda t: 5 * HEARTBEAT_MS if HOUR <= t < HOUR + WINDOW_SECONDS / 2 - MINUTE else 0.0)), [])

    def test_load_that_comes_and_goes_does_not_set_and_lift_the_state_by_turns(self) -> None:
        # Half an hour of overload in every forty minutes: the quiet ten never fill a window.
        steps = play(8, late=lambda t: 3 * HEARTBEAT_MS if t % (40 * MINUTE) < 30 * MINUTE else 0.0)
        self.assertEqual([action for action, _ in changes(steps)], ["hold"])

    def test_a_server_that_stalls_in_bursts_is_held_though_its_typical_reading_is_well(self) -> None:
        # Ten minutes in every twenty-two are bad, and in a bad minute one sample's period in four holds a stall of an election timeout, which the reading a sample takes itself mostly misses.
        steps = play(6, stalled=lambda t: 1.4 * ELECTION_TIMEOUT_MS if HOUR <= t < 3 * HOUR and t % (22 * MINUTE) < 10 * MINUTE and t % MINUTE == 0 else 0.0)
        [hold, release] = changes(steps)
        self.assertEqual(hold[0], "hold")
        self.assertLess(hold[1], HOUR + 22 * MINUTE)
        self.assertEqual(release[0], "release")
        last_stall = max(t for t in range(HOUR, 3 * HOUR, MINUTE) if t % (22 * MINUTE) < 10 * MINUTE)
        self.assertAlmostEqual(release[1], last_stall + WINDOW_SECONDS, delta=MINUTE)

    def test_one_stall_in_a_window_holds_nothing(self) -> None:
        apart = WINDOW_SECONDS + MINUTE
        self.assertEqual(changes(play(4, stalled=lambda t: 3 * ELECTION_TIMEOUT_MS if t % apart == 0 else 0.0)), [])

    def test_stalls_shorter_than_an_election_timeout_are_not_bursts(self) -> None:
        self.assertEqual(changes(play(4, stalled=lambda t: ELECTION_TIMEOUT_MS - 0.001)), [])

    def test_under_a_heartbeat_is_never_overload(self) -> None:
        self.assertEqual(changes(play(4, late=lambda t: HEARTBEAT_MS - 0.001)), [])


class PathTest(unittest.TestCase):
    """The path into a server, read from the connects the other nodes make to it: a (the server judged), b and c (voters) and d (a standby)."""

    NOW = 1_800_000_000
    SLOW, FAST = 4 * HEARTBEAT_MS, 1.0

    def judge(self, into: dict[str, list[float]], *, held: bool = False, ready_for: int = 24 * HOUR, ready: bool = True, server: bool = True, stale: tuple[str, ...] = (), others: str = "bcd") -> dict[str, Any]:
        """What one pass makes of a, given each reader's connects to it, the newest last. Every node is otherwise well."""
        def as_node(name: str) -> dict[str, Any]:
            labels = {VOTER_LABEL: "true"} if name in "bc" or (name == "a" and server) else {ELIGIBLE_LABEL: "true"}
            since = self.NOW - (ready_for if name == "a" else 24 * HOUR)
            condition = {"type": "Ready", "status": "True" if ready or name != "a" else "Unknown", "lastTransitionTime": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(since))}
            return {"metadata": {"name": name, "labels": labels}, "spec": {"taints": [TAINT] if held and name == "a" else []}, "status": {"conditions": [condition]}}

        probes = {"a": {"samples": [{"t": int(at), "late_ms": 0.0, "tcp": {}} for at in times(WINDOW_SAMPLES, self.NOW)]}}
        for name, readings in into.items():
            probes[name] = {"samples": [{"t": int(at), "late_ms": 0.0, "tcp": {"a": ms}} for at, ms in zip(times(len(readings), self.NOW - (HOUR if name in stale else 0)), readings, strict=True)]}
        config = {"now": self.NOW, "election_timeout_ms": ELECTION_TIMEOUT_MS, "sample_seconds": SAMPLE_SECONDS, "voter_label": VOTER_LABEL, "eligible_label": ELIGIBLE_LABEL, "vote_only": True}
        state = {"config": config, "nodes": [as_node(name) for name in "a" + others], "probes": probes, "previous": None}
        state["probes"] = summarise(probes, state["nodes"])
        completed = subprocess.run(["jq", "-c", "-L", str(SCRIPTS), 'include "fleet-role-vote-only"; vote_only(.)'], input=json.dumps(state), capture_output=True, text=True, check=False)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        result: dict[str, Any] = json.loads(completed.stdout)
        return {**result["hosts"]["a"], "action": next((action["kind"] for action in result["actions"] if action["node"] == "a"), None)}

    @staticmethod
    def window(ms: float, last: float | None = None, count: int = 0) -> list[float]:
        return [ms] * (WINDOW_SAMPLES - count) + [ms if last is None else last] * count

    def test_a_path_every_other_node_finds_slow_holds_the_server(self) -> None:
        judged = self.judge({name: self.window(self.SLOW) for name in "bcd"})
        self.assertEqual(judged["action"], "hold")
        self.assertRegex(judged["reasons"][0], "^the path into the node is slow from b, c and d")

    def test_a_path_that_holds_its_frames_in_bursts_holds_the_server_though_most_connects_are_quick(self) -> None:
        # Late in one connect of ten, or never completed in two of the window; one fewer of either is not a slow path.
        for ms, count, action in ((self.SLOW, 9, None), (self.SLOW, 10, "hold"), (ELECTION_TIMEOUT_MS, 1, None), (ELECTION_TIMEOUT_MS, 2, "hold")):
            with self.subTest(ms=ms, count=count):
                self.assertEqual(self.judge({name: self.window(self.FAST, ms, count) for name in "bcd"})["action"], action)

    def test_a_reader_at_fault_neither_holds_a_well_server_nor_keeps_one_held(self) -> None:
        # Two of the three nodes that read it are on bad paths of their own; the third reaches it at once, which it could not through a slow path into it.
        into = {"b": self.window(self.SLOW), "c": self.window(self.SLOW), "d": self.window(self.FAST)}
        self.assertIsNone(self.judge(into)["action"])
        self.assertEqual(self.judge(into, held=True)["action"], "release")

    def test_one_reader_cannot_say_which_end_is_slow(self) -> None:
        self.assertIsNone(self.judge({"b": self.window(self.SLOW)}, others="b")["action"])

    def test_a_held_server_waits_for_the_tail_of_some_reader_to_be_under_a_heartbeat(self) -> None:
        for slow, action in ((2, None), (1, "release")):
            with self.subTest(slow=slow):
                judged = self.judge({name: self.window(self.FAST, self.SLOW, slow) for name in "bcd"}, held=True)
                self.assertEqual(judged["action"], action)
                self.assertEqual(any("path" in reason for reason in judged["waiting"]), action is None)

    def test_a_held_server_is_kept_while_its_readers_say_nothing_and_lifted_when_there_are_none(self) -> None:
        # A probe that is being replaced reports again; a node that is not there never does.
        silent = {name: self.window(self.FAST) for name in "bcd"}
        judged = self.judge(silent, held=True, stale=("b", "c", "d"))
        self.assertIsNone(judged["action"])
        self.assertRegex(judged["waiting"][0], "path into the node")
        self.assertEqual(self.judge({}, held=True, others="")["action"], "release")

    def test_a_held_node_that_is_no_longer_a_server_does_not_wait_for_connects_nobody_makes(self) -> None:
        self.assertEqual(self.judge({}, held=True, server=False)["action"], "release")

    def test_connects_that_failed_while_the_server_was_down_say_nothing_of_its_path(self) -> None:
        # Down for most of the window, as a planned restart of its VM can be, then back with a fast path.
        back = 10
        into = {name: self.window(ELECTION_TIMEOUT_MS, self.FAST, back) for name in "bcd"}
        self.assertIsNone(self.judge(into, ready_for=back * SAMPLE_SECONDS)["action"])
        self.assertIsNone(self.judge({name: self.window(ELECTION_TIMEOUT_MS) for name in "bcd"}, ready=False, ready_for=WINDOW_SECONDS)["action"])


class ScopeTest(unittest.TestCase):
    def test_only_a_server_is_held(self) -> None:
        self.assertEqual(changes(play(4, late=lambda t: 5 * HEARTBEAT_MS, server=False)), [])


class ControllerCase(unittest.TestCase):
    def setUp(self) -> None:
        self.cluster = Cluster()
        self.addCleanup(self.cluster.cleanup)
        self.late: dict[str, float | None] = {name: 0.0 for name in "abc"}

    def arrange(self, **nodes: dict[str, Any]) -> None:
        self.cluster.nodes = [node(name, voter=True, eligible=True, **nodes.get(name, {})) for name in "abc"]

    def pass_(self, expected: int | None = 0, **env: str) -> str:
        self.cluster.set_probes({name: entry([{**sample(at, tcp={peer: 1.0 for peer in self.late if peer != name}), "late_ms": late} for at in times(WINDOW_SAMPLES)]) for name, late in self.late.items()})
        completed = self.cluster.run("fleet-role.sh", **{**CONTROLLER_ENV, **env})
        if expected is not None:
            self.assertEqual(completed.returncode, expected, completed.stdout + completed.stderr)
        return completed.stdout

    def of(self, name: str) -> dict[str, Any]:
        [found] = [n for n in self.cluster.nodes if n["metadata"]["name"] == name]
        return found

    def taints(self, name: str) -> list[dict[str, Any]]:
        return self.of(name)["spec"].get("taints", [])

    def node_writes(self) -> int:
        return sum(json.loads(line)[:2] == ["patch", "node"] for line in self.cluster.calls.read_text().splitlines())

    def verbs(self) -> list[str]:
        return [json.loads(line)[0] for line in self.cluster.calls.read_text().splitlines()]


class PassTest(ControllerCase):
    def test_an_overloaded_voter_is_tainted_and_neither_cordoned_nor_drained_even_in_a_dry_run(self) -> None:
        self.arrange()
        self.late["a"] = 4 * HEARTBEAT_MS
        log = self.pass_(FLEET_ROLE_DRY_RUN="true")
        self.assertEqual(self.taints("a"), [TAINT])
        self.assertFalse(self.of("a")["spec"].get("unschedulable", False))
        self.assertEqual((self.taints("b"), self.taints("c")), ([], []))
        self.assertFalse({"drain", "cordon", "uncordon", "delete", "create"} & set(self.verbs()))
        self.assertEqual(self.of("a")["metadata"]["labels"][VOTER_LABEL], "true")
        self.assertIn("vote-only: a keeps its vote and takes no new pod", log)

    def test_the_node_says_who_set_it_when_and_why_and_so_does_the_status(self) -> None:
        self.arrange()
        self.late["a"] = 4 * HEARTBEAT_MS
        self.pass_()
        note = json.loads(self.of("a")["metadata"]["annotations"][KEY])
        self.assertEqual(note["by"], "fleet-role")
        self.assertAlmostEqual(note["since"], time.time(), delta=60)
        self.assertRegex(note["reasons"][0], "held up")
        published = self.cluster.status()["vote_only"]["a"]
        self.assertTrue(published["held"])
        self.assertEqual((published["since"], published["reasons"]), (note["since"], note["reasons"]))
        self.pass_()
        self.assertEqual(self.cluster.status()["vote_only"]["a"]["since"], note["since"])
        self.assertEqual(self.node_writes(), 1)

    def test_the_status_command_says_which_servers_are_held_why_and_what_lifts_it(self) -> None:
        self.arrange()
        self.pass_()
        completed = self.cluster.run("fleet-role.sh", "status", **CONTROLLER_ENV)
        self.assertIn("no server is held vote-only", completed.stdout)
        self.late["a"] = 4 * HEARTBEAT_MS
        self.pass_()
        completed = self.cluster.run("fleet-role.sh", "status", **CONTROLLER_ENV)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertRegex(completed.stdout, r"a is held vote-only since \d{4}-\S+: .*held up.*; lifted by .*under a heartbeat")
        self.assertNotIn("b is held", completed.stdout)

    def test_a_host_well_for_a_window_loses_only_the_controllers_taint_and_its_note(self) -> None:
        self.arrange(a={"cordoned": True})
        self.of("a")["spec"]["taints"] = [OTHER_TAINT, TAINT]
        self.of("a")["metadata"]["annotations"] = {KEY: '{"since":1}', "example.com/cordon-reason": "by hand"}
        self.pass_()
        self.assertEqual(self.taints("a"), [OTHER_TAINT])
        self.assertTrue(self.of("a")["spec"]["unschedulable"], "a cordon someone else made is theirs to lift")
        self.assertEqual(self.of("a")["metadata"]["annotations"], {"example.com/cordon-reason": "by hand"})

    def test_a_host_with_a_cordon_and_no_taint_of_the_controllers_is_left_as_it_is(self) -> None:
        self.arrange(a={"cordoned": True})
        self.pass_()
        self.assertTrue(self.of("a")["spec"]["unschedulable"])
        self.assertNotIn("uncordon", self.verbs())
        self.assertEqual(self.node_writes(), 0)

    def test_a_host_whose_probe_says_nothing_yet_keeps_the_state(self) -> None:
        self.arrange()
        self.of("a")["spec"]["taints"] = [TAINT]
        self.late["a"] = None
        self.pass_()
        self.assertEqual(self.taints("a"), [TAINT])
        self.assertRegex(self.cluster.status()["vote_only"]["a"]["waiting"][0], "fresh window")

    def test_a_taint_of_the_same_key_that_someone_else_set_is_neither_replaced_nor_lifted(self) -> None:
        theirs = {**TAINT, "value": "someone"}
        for late in (0.0, 4 * HEARTBEAT_MS):
            with self.subTest(late=late):
                self.arrange()
                self.of("a")["spec"]["taints"] = [theirs]
                self.late["a"] = late
                self.pass_()
                self.assertEqual(self.taints("a"), [theirs])

    def test_turned_off_it_lifts_what_it_had_set_and_sets_nothing(self) -> None:
        self.arrange()
        self.of("a")["spec"]["taints"] = [TAINT]
        self.late = {"a": 4 * HEARTBEAT_MS, "b": 4 * HEARTBEAT_MS, "c": 0.0}
        self.pass_(FLEET_ROLE_VOTE_ONLY="false")
        self.assertEqual((self.taints("a"), self.taints("b")), ([], []))

    def test_a_node_the_probe_no_longer_measures_is_released(self) -> None:
        self.arrange()
        agent = node("d")
        agent["spec"]["taints"] = [TAINT]
        self.cluster.nodes.append(agent)
        self.pass_()
        self.assertEqual(self.taints("d"), [])

    def test_no_failed_write_leaves_the_taint_without_its_note_or_the_note_without_its_taint(self) -> None:
        # Whatever a pass writes with, a reader never finds half of a hold or of a lift, and the next pass finishes what failed.
        for failing in ("patch node", "taint nodes", "annotate node", "annotate --overwrite"):
            for held, late in ((False, 4 * HEARTBEAT_MS), (True, 0.0)):
                with self.subTest(failing=failing, held=held):
                    self.arrange()
                    if held:
                        self.of("a")["spec"]["taints"] = [TAINT]
                        self.of("a")["metadata"]["annotations"] = {KEY: '{"since":1}'}
                    self.late["a"] = late
                    completed = self.pass_(expected=None, FAKE_FAIL_CALLS=failing)
                    self.assertEqual(TAINT in self.taints("a"), KEY in self.of("a")["metadata"].get("annotations", {}), completed)
                    self.pass_()
                    self.assertEqual(TAINT in self.taints("a"), not held)
                    self.assertEqual(KEY in self.of("a")["metadata"].get("annotations", {}), not held)

    def test_a_taint_that_cannot_be_set_fails_the_pass_after_the_status_is_published_and_is_tried_again(self) -> None:
        self.arrange()
        self.late["a"] = 4 * HEARTBEAT_MS
        self.pass_(expected=1, FAKE_FAIL_CALLS="patch node")
        self.assertIn("a", self.cluster.status()["vote_only"])
        self.assertEqual(self.taints("a"), [])
        self.pass_()
        self.assertEqual(self.taints("a"), [TAINT])


class SeamTest(unittest.TestCase):
    def test_the_mesh_scenario_waits_for_the_status_to_report_the_state(self) -> None:
        # A pass taints the node before it publishes the status, so a reader that has seen the taint may still read the status of the pass before.
        lines = (ROOT / "tests/mesh/run.sh").read_text().splitlines()
        reads = [line.strip() for line in lines if ".vote_only" in line and "role_status" in line]
        self.assertTrue(reads, "the scenario no longer reads the state from the status, so this checks nothing")
        for read in reads:
            with self.subTest(read=read[:80]):
                self.assertTrue(read.startswith("wait_for "), read)

    """What the rest of the collection does with the taint."""

    def test_the_autoscalers_ceiling_leaves_a_held_node_out(self) -> None:
        def ceiling(taints: list[dict[str, Any]]) -> dict[str, Any]:
            nodes = [{"metadata": {"name": "a"}, "spec": {"taints": taints}, "status": {"conditions": [{"type": "Ready", "status": "True"}], "allocatable": {"cpu": "4", "memory": "16Gi", "pods": "110"}}}]
            template = {"containers": [{"resources": {"requests": {"cpu": "1", "memory": "4Gi"}}}], "tolerations": [{"key": OTHER_TAINT["key"], "operator": "Exists", "effect": "NoSchedule"}]}
            completed = subprocess.run(
                ["jq", "-L", str(SCRIPTS), "--argjson", "templates", json.dumps([template]), "--argjson", "nodes", json.dumps([{"items": nodes}]), "--argjson", "pooled", '["example"]', "-f", str(SCRIPTS / "autoscaler-ceiling.jq")],
                input='{"items": []}', capture_output=True, text=True, check=False)
            self.assertEqual(completed.returncode, 0, completed.stderr)
            return json.loads(completed.stdout)

        self.assertEqual(ceiling([OTHER_TAINT])["ceiling"], 4)
        held = ceiling([OTHER_TAINT, TAINT])
        self.assertEqual((held["ceiling"], held["skipped"]), (0, [{"name": "a", "reason": f"has the taint {KEY}:NoSchedule"}]))

    def test_nothing_else_in_the_collection_writes_or_removes_the_taint(self) -> None:
        own = {SCRIPTS / "fleet-role-vote-only.jq", ROOT / "roles" / "github_runner_arc" / "vars" / "main.yml", ROOT / "plugins" / "filter" / "arc.py"}
        found: set[Path] = set()
        for directory in ("scripts", "roles", "plugins", "playbooks"):
            for path in (ROOT / directory).rglob("*"):
                if path.is_file() and not path.is_symlink() and "collections" not in path.parts and path.suffix in (".sh", ".jq", ".yml", ".j2", ".py") and KEY in path.read_text():
                    found.add(path)
        self.assertEqual(found, own)

    def test_the_module_reads_neither_the_cluster_nor_the_clock(self) -> None:
        program = re.sub(r"^\s*#.*$", "", (SCRIPTS / "fleet-role-vote-only.jq").read_text(), flags=re.MULTILINE)
        # jq's own clock is a bare `now`; the pass's time is $c.now, bound as $now.
        self.assertNotRegex(program, r"(?<![.$\w])now\b|\$ENV|\benv\b|\binputs?\b")


if __name__ == "__main__":
    unittest.main()
