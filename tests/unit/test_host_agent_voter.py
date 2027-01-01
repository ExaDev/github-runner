"""Tests for the host agent on servers and voter-eligible hosts while the role controller is on (docs/host-agent.md, Servers and voter-eligible hosts): it never acts beside a voter swap, runs the role the host's role file names, takes an etcd member away only while the quorum conditions hold, and leaves a node that does not come back marked and cordoned."""

from __future__ import annotations

import base64
import http.server
import json
import os
import ssl
import subprocess
import tempfile
import threading
import time
import unittest
from collections.abc import Callable
from pathlib import Path
from typing import Any
from unittest import mock

import yaml

from test_host_agent import DEFAULTS, ROLE, ROOT, TASKS, Evaluation, agent, configuration, installed_for
from test_host_agent_apply import APPLY_DOCKER, CREDENTIAL, ETCD_LABEL, FakeApi, FakeShell, change, change_restart, enabled_state, node

DOMAIN = "github-runner.exadev.com/"
FAR = "2999-01-01T00:00:00.000000Z"
PAST = "2000-01-01T00:00:00.000000Z"


def lease(holder: str, renewed: str = FAR, **annotations: str) -> dict[str, Any]:
    return {"metadata": {"resourceVersion": "1", "annotations": {DOMAIN + key.replace("_", "-"): value for key, value in annotations.items()}}, "spec": {"holderIdentity": holder, "leaseDurationSeconds": 60, "renewTime": renewed}}


def voter_state(**variables: Any) -> dict[str, Any]:
    document = enabled_state(github_runner_cluster_host_agent_restart=True, github_runner_cluster_k3s_version="v1.34.1-k3s1", **variables)
    document["node"].update(eligible=True, role_authority="role_file")
    document["cluster"].update(role_controller=True, voters=3)
    document["peers"].append({"host": "server-c", "node_name": "server-c", "address": "server-c.example.ts.net", "role": "server", "eligible": True, "native": False})
    return document


class VoterShell(FakeShell):
    """The node's container on a server: its role and its own etcd's metrics."""

    def __init__(self) -> None:
        super().__init__()
        self.running = "server"
        self.member: dict[str, Any] = {"id": "abc", "has_leader": True, "is_learner": False, "known_members": 3, "active_peers": 2}
        self.starts = 0

    def refresh(self) -> None:
        self.calls.append("refresh")

    def role(self) -> str:
        return self.running

    def etcd(self) -> dict[str, Any]:
        return dict(self.member)

    def started(self) -> str:
        return f"2026-12-30T12:00:0{self.starts}.000000000Z"

    def restarted(self, at: str) -> None:
        self.calls.append("restarted")


class Switch:
    """The role actuator's lock on the host, and what it reads while it holds it."""

    def __init__(self) -> None:
        self.facts: dict[str, str] = {"role": "server", "datastore": "yes", "tombstone": "no"}
        self.held, self.taken = False, 0
        self.busy = False

    def take(self) -> dict[str, str]:
        if self.busy:
            raise OSError("the role actuator is switching this host")
        self.held = True
        self.taken += 1
        return dict(self.facts)

    def release(self) -> None:
        self.held = False


class VoterCase(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = Path(tempfile.mkdtemp())
        (self.directory / "project").mkdir()
        (self.directory / "project" / ".env").write_text("K3S_VERSION=v1.34.1-k3s1\n")
        self.api = FakeApi()
        self.api.nodes = [node("server-a"), node("server-b"), node("server-c"), node("agent-a", voter=False)]
        for item in self.api.nodes:
            item["status"]["nodeInfo"] = {"kubeletVersion": "v1.34.1+k3s1"}
            item["metadata"]["labels"]["node-role.kubernetes.io/control-plane"] = "true" if item["metadata"]["name"].startswith("server") else ""
        self.settings = configuration(self.directory, apply=True, restart=True, project_dir=str(self.directory / "project"), runner_wait_seconds=30, ready_seconds=30, stability_window_seconds=900, collections_path=str(ROOT / "playbooks" / "collections"), lease_name="fleet-regrade", lease_namespace="kube-system")
        self.shell, self.switch = VoterShell(), Switch()
        self.events: list[str] = []
        self.document = voter_state()
        self.on_stage: Callable[[], Any] = lambda: None
        self.on_start: Callable[[], Any] = lambda: None
        self.stage_code = self.start_code = 0
        self.images: list[str] = []

    def stage(self) -> tuple[list[dict[str, Any]], int]:
        self.events.append(f"write lease={self.api.holder.split('/')[0]} lock={self.switch.held}")
        self.on_stage()
        return [change()], self.stage_code

    def fetch(self) -> list[str]:
        self.events.append("images")
        return self.images

    def start(self) -> tuple[list[dict[str, Any]], int]:
        self.events.append(f"start lease={self.api.holder.split('/')[0]} lock={self.switch.held}")
        self.shell.starts += 1
        self.on_start()
        return [change("restart.yml")], self.start_code

    def run_agent(self, records: list[dict[str, Any]] | None = None, restart: bool = True) -> dict[str, Any]:
        records = [change("env_file.yml")] if records is None else records
        self.cluster = agent.Cluster(self.document, self.settings, CREDENTIAL, send=self.api)

        def write(_: Any) -> tuple[list[dict[str, Any]], int]:
            self.events.append("write uncordoned")
            return records, 0

        outcome: dict[str, Any] = agent.apply(self.document, agent.summarise(self.document, records, returncode=0), records, self.directory, self.cluster, write, wait=lambda _: None, restart=(self.settings, self.shell, self.start) if restart else None, prepare=self.fetch, stage=self.stage, switch=self.switch)
        return outcome

    def assert_untouched(self, outcome: dict[str, Any], state: str = "waiting") -> None:
        self.assertEqual(outcome["state"], state, outcome)
        self.assertTrue(outcome["reasons"])
        self.assertEqual([event for event in self.events if event.startswith(("write", "start"))], [])
        self.assertFalse(self.switch.held)
        self.assertFalse((self.directory / "cordoned").exists())
        self.assertEqual(self.shell.calls.count("cordon"), self.shell.calls.count("uncordon"))


class RecreateTest(VoterCase):
    def test_a_voter_is_written_and_recreated_under_the_lease_and_the_lock_once_it_is_empty(self) -> None:
        outcome = self.run_agent()
        self.assertEqual(outcome["state"], "restarted", outcome)
        self.assertEqual(self.events, ["write lease=host-agent lock=True", "images", "start lease=host-agent lock=True"])
        self.assertEqual([call for call in self.shell.calls if call != "refresh"], ["cordon", "mark applying", "restarted", "mark ", "uncordon"])
        self.assertEqual((self.api.holder, self.switch.held), ("", False))
        self.assertFalse((self.directory / "apply-failed.json").exists() or (self.directory / "cordoned").exists())

    def test_a_standby_is_recreated_as_the_agent_its_role_file_names_though_the_inventory_says_server(self) -> None:
        self.api.nodes = [node("server-b"), node("server-c"), node("server-d"), node("server-a", voter=False)]
        for item in self.api.nodes:
            item["status"]["nodeInfo"] = {"kubeletVersion": "v1.34.1+k3s1"}
            item["metadata"]["labels"]["node-role.kubernetes.io/control-plane"] = "true"
        self.document["peers"].append({"host": "server-d", "node_name": "server-d", "address": "server-d.example.ts.net", "role": "agent", "eligible": True, "native": False})
        self.shell.running, self.switch.facts = "agent", {"role": "agent", "datastore": "no", "tombstone": "no"}
        self.shell.etcd = mock.Mock(side_effect=OSError("no etcd on an agent"))  # type: ignore[method-assign]
        self.assertEqual(self.run_agent()["state"], "restarted")

    def test_a_container_compose_leaves_alone_is_not_reported_as_restarted(self) -> None:
        self.on_start = lambda: setattr(self.shell, "starts", 0)
        self.assertEqual(self.run_agent()["state"], "applied")
        self.assertNotIn("restarted", self.shell.calls)

    def test_without_the_restart_setting_nothing_compose_reads_is_written(self) -> None:
        self.assert_untouched(self.run_agent(restart=False), "refused")
        self.assertEqual(self.api.requests, [])

    def test_changed_actuator_files_are_refused(self) -> None:
        self.assert_untouched(self.run_agent([change("env_file.yml"), change("role_actuator_files.yml")]), "refused")
        self.assertEqual(self.api.requests, [])

    def test_runner_pods_are_waited_for_and_never_cut(self) -> None:
        self.shell.pods = 1
        self.assert_untouched(self.run_agent())
        self.assertEqual(self.api.holder, "")

    def test_images_that_cannot_be_fetched_take_no_member_away_and_are_tried_again(self) -> None:
        self.images = ["the images could not be fetched"]
        outcome = self.run_agent()
        self.assertEqual((outcome["state"], self.shell.starts, self.api.holder), ("waiting", 0, ""), outcome)
        self.assertEqual(self.shell.calls[-2:], ["mark ", "uncordon"])
        self.images = []
        self.assertEqual(self.run_agent([change_restart()])["state"], "restarted")

    def test_a_voter_that_does_not_come_back_holds_the_lease_no_longer_than_its_recreate_may_take(self) -> None:
        self.start_code = 1
        self.assertEqual(self.run_agent()["state"], "failed")
        assert self.api.lease is not None
        self.assertEqual(self.api.lease["spec"]["leaseDurationSeconds"], agent.LEASE_SECONDS + self.settings["ready_seconds"])

    def test_files_that_could_not_be_written_leave_the_node_marked(self) -> None:
        self.stage_code = 2
        outcome = self.run_agent()
        self.assertEqual((outcome["state"], self.shell.starts), ("failed", 0), outcome)
        self.assertEqual(self.shell.calls[-1], "mark failed")
        self.assertTrue(self.api.holder)


class SwapTest(VoterCase):
    def test_a_lease_of_a_swap_is_never_taken_even_expired(self) -> None:
        for name, held in {
            "held by the controller": lease("fleet-role", swap_id="x", swap_nodes="a,b"),
            "the controller's, expired": lease("fleet-role", PAST, swap_id="x", swap_nodes="a,b"),
            "the controller's, expired, without its annotations": lease("fleet-role", PAST),
            "a swap's id on a Lease nobody holds": lease("", PAST, swap_id="x"),
        }.items():
            with self.subTest(name):
                self.setUp()
                self.api.lease = held
                self.assert_untouched(self.run_agent())
                self.assertEqual(self.api.lease, held)
                self.assertEqual(self.switch.taken, 0)

    def test_an_expired_lease_of_another_step_is_taken(self) -> None:
        self.api.lease = lease("server-turn/server-b/x", PAST)
        self.assertEqual(self.run_agent()["state"], "restarted")

    def test_a_swap_any_node_carries_the_marks_of_refuses(self) -> None:
        for key in (DOMAIN + "role-swap", DOMAIN + "role-step", DOMAIN + "snapshot-request", DOMAIN + "role-member-gone", "etcd.k3s.cattle.io/remove"):
            for index in (0, 1, 3):
                with self.subTest(key=key, node=index):
                    self.setUp()
                    self.api.nodes[index]["metadata"]["annotations"] = {key: "x"}
                    self.assert_untouched(self.run_agent())
                    self.assertEqual(self.api.holder, "")

    def test_a_worker_waits_for_a_swap_too(self) -> None:
        self.document["node"].update(eligible=False, inventory_role="agent")
        self.api.nodes[1]["metadata"]["annotations"] = {DOMAIN + "role-swap": "x"}
        self.assertEqual(self.run_agent()["state"], "waiting")

    def test_a_host_its_actuator_is_switching_is_left(self) -> None:
        self.switch.busy = True
        outcome = self.run_agent()
        self.assert_untouched(outcome)
        self.assertEqual(self.api.holder, "")

    def test_a_swap_that_begins_during_the_wait_for_runner_pods_stops_the_recreate(self) -> None:
        def pods() -> int:
            self.api.lease = lease("fleet-role", swap_id="x")
            return 0

        self.shell.runner_pods = pods  # type: ignore[method-assign]
        self.assert_untouched(self.run_agent())
        self.assertEqual(self.api.holder, "fleet-role")

    def test_a_cordon_left_by_a_killed_agent_is_not_lifted_during_a_swap(self) -> None:
        cluster = agent.Cluster(self.document, self.settings, CREDENTIAL, send=self.api)
        marker = self.directory / "cordoned"
        marker.write_text("cordoned")
        self.api.lease = lease("fleet-role", swap_id="x")
        agent.tidy(self.directory, self.shell, cluster)
        self.api.lease = None
        self.api.nodes[0]["metadata"]["annotations"] = {DOMAIN + "role-swap": "x"}
        agent.tidy(self.directory, self.shell, cluster)
        self.assertEqual((self.shell.calls, marker.exists()), ([], True))
        self.api.nodes[0]["metadata"]["annotations"] = {}
        agent.tidy(self.directory, self.shell, cluster)
        self.assertEqual((self.shell.calls, marker.exists(), self.api.holder), (["mark ", "uncordon"], False, ""))

    def test_the_lease_a_killed_agent_of_this_host_left_does_not_hold_up_its_own_tidying(self) -> None:
        cluster = agent.Cluster(self.document, self.settings, CREDENTIAL, send=self.api)
        for holder, lifted in (("host-agent/server-b/x", False), ("host-agent/server-a/x", True)):
            (self.directory / "cordoned").write_text("cordoned")
            self.api.lease = lease(holder)
            agent.tidy(self.directory, self.shell, cluster)
            self.assertEqual(not (self.directory / "cordoned").exists(), lifted, holder)
        self.assertEqual(self.api.holder, "")


class RoleFileTest(VoterCase):
    def test_a_role_that_does_not_agree_everywhere_is_refused(self) -> None:
        def label(value: str) -> Callable[[], None]:
            return lambda: self.api.nodes[0]["metadata"]["labels"].update({DOMAIN + "desired-role": value})

        cases: dict[str, Callable[[], Any]] = {
            "the role file names the agent": lambda: self.switch.facts.update(role="agent"),
            "no role file": lambda: self.switch.facts.update(role=""),
            "the role file names no role": lambda: self.switch.facts.update(role="serverr"),
            "the agent's container runs": lambda: setattr(self.shell, "running", "agent"),
            "the Node is no etcd member": lambda: self.api.nodes[0]["metadata"]["labels"].pop(ETCD_LABEL),
            "the Node is asked to be an agent": label("agent"),
            "a tombstone": lambda: self.switch.facts.update(tombstone="yes"),
            "no datastore": lambda: self.switch.facts.update(datastore="no"),
        }
        for name, setup in cases.items():
            with self.subTest(name):
                self.setUp()
                setup()
                self.assert_untouched(self.run_agent())
                self.assertEqual(self.api.holder, "")
        self.setUp()
        label("server")()
        self.assertEqual(self.run_agent()["state"], "restarted")

    def test_an_agent_that_still_holds_a_datastore_is_refused(self) -> None:
        self.api.nodes[0]["metadata"]["labels"].pop(ETCD_LABEL)
        self.api.nodes.append(node("server-d"))
        self.document["peers"].append({"host": "server-d", "node_name": "server-d", "address": "server-d.example.ts.net", "role": "agent", "eligible": True, "native": False})
        self.api.nodes[-1]["status"]["nodeInfo"] = {"kubeletVersion": "v1.34.1+k3s1"}
        self.shell.running, self.switch.facts = "agent", {"role": "agent", "datastore": "yes", "tombstone": "no"}
        self.assert_untouched(self.run_agent())

    def test_the_container_is_looked_for_again_while_the_lease_is_held(self) -> None:
        self.run_agent()
        self.assertEqual(self.shell.calls[0], "refresh")


class QuorumTest(VoterCase):
    def breakages(self) -> dict[str, Callable[[], Any]]:
        labels = lambda index: self.api.nodes[index]["metadata"]["labels"]
        return {
            "a voter is not Ready": lambda: self.api.nodes.__setitem__(1, {**node("server-b", ready=False), "status": {**node("server-b", ready=False)["status"], "nodeInfo": {"kubeletVersion": "v1.34.1+k3s1"}}}),
            "a voter's etcd fails": lambda: self.api.unhealthy_etcd.add("server-b.example.ts.net"),
            "a learner": lambda: self.api.nodes[1]["status"]["conditions"].pop(),
            "a fourth member that does not vote": lambda: labels(3).update({ETCD_LABEL: "true"}),
            "a removed member that keeps its label": lambda: self.api.nodes[1]["metadata"].update(annotations={"etcd.k3s.cattle.io/removed-node-name": "server-b-1"}),
            "fewer voters than the target": lambda: labels(2).pop(ETCD_LABEL),
            "a voter at a regrade level": lambda: labels(1).update({DOMAIN + "regrade-level": "etcd-only"}),
            "a voter that has just started": lambda: setattr(self.api, "started", 1798631900.0),
            "no leader": lambda: self.shell.member.update(has_leader=False),
            "this member a learner": lambda: self.shell.member.update(is_learner=True),
            "a member without a Node": lambda: self.shell.member.update(known_members=4),
            "a peer this member is not connected to": lambda: self.shell.member.update(active_peers=1),
            "metrics that cannot be read": lambda: setattr(self.shell, "etcd", mock.Mock(side_effect=OSError("refused"))),
            "metrics that time out": lambda: setattr(self.shell, "etcd", mock.Mock(side_effect=subprocess.TimeoutExpired("docker", 1))),
        }

    def test_each_condition_refuses_before_the_node_is_touched(self) -> None:
        for name in self.breakages():
            with self.subTest(name):
                self.setUp()
                self.breakages()[name]()
                self.assert_untouched(self.run_agent())
                self.assertNotIn("cordon", self.shell.calls)
                self.assertEqual(self.api.holder, "")

    def test_each_condition_is_read_again_after_the_runner_wait(self) -> None:
        for name in self.breakages():
            with self.subTest(name):
                self.setUp()

                def pods(name: str = name) -> int:
                    self.breakages()[name]()
                    return 0

                self.shell.runner_pods = pods  # type: ignore[method-assign]
                self.assert_untouched(self.run_agent())
                self.assertIn("cordon", self.shell.calls)

    def test_each_condition_is_read_again_just_before_the_container_is_replaced(self) -> None:
        for name in self.breakages():
            with self.subTest(name):
                self.setUp()
                self.on_stage = self.breakages()[name]
                outcome = self.run_agent()
                self.assertEqual((outcome["state"], self.shell.starts), ("waiting", 0), outcome)
                self.assertEqual(self.shell.calls[-2:], ["mark ", "uncordon"])
                self.assertEqual(self.api.holder, "")

    def test_each_condition_must_hold_after_the_recreate(self) -> None:
        after = {name: value for name, value in self.breakages().items() if name != "a voter that has just started"}
        after["another member id"] = lambda: self.shell.member.update(id="def")
        for name in after:
            with self.subTest(name):
                self.setUp()
                self.on_start = {**self.breakages(), "another member id": lambda: self.shell.member.update(id="def")}[name]
                outcome = self.run_agent()
                self.assertEqual(outcome["state"], "failed", outcome)
                self.assertEqual(self.shell.calls[-1], "mark failed")
                self.assertTrue(self.api.holder, "the Lease is left to expire")
                self.assertTrue((self.directory / "cordoned").exists())
                self.api.lease = None
                self.assertEqual(self.run_agent()["state"], "held_after_failure")

    def test_a_node_list_that_fails_at_any_single_read_never_skips_the_checks_after_a_recreate(self) -> None:
        reads = 0

        def failing_at(which: int) -> Callable[..., Any]:
            def answer(method: str, url: str, token: str, ca: str, body: bytes | None = None) -> tuple[Any, ...]:
                nonlocal reads
                if url.endswith("/api/v1/nodes"):
                    reads += 1
                    if reads == which:
                        raise OSError("connection reset")
                return FakeApi.__call__(self.api, method, url, token, ca, body)

            return answer

        which = 0
        while True:
            which += 1
            self.setUp()
            reads = 0
            # The server comes back as another member, which only the checks after the recreate can tell.
            self.on_start = lambda: self.shell.member.update(id="def")
            cluster = agent.Cluster(self.document, self.settings, CREDENTIAL, send=failing_at(which))
            records = [change("env_file.yml")]
            outcome = agent.apply(self.document, agent.summarise(self.document, records, returncode=0), records, self.directory, cluster, lambda _: (records, 0), wait=lambda _: None, restart=(self.settings, self.shell, self.start), prepare=self.fetch, stage=self.stage, switch=self.switch)
            with self.subTest(read=which):
                self.assertIn(outcome["state"], ("waiting", "failed"), outcome)
                self.assertEqual(outcome["state"] == "failed", self.shell.starts > 0, outcome)
                self.assertEqual(bool(self.api.holder), self.shell.starts > 0)
            if reads < which:
                break
        self.assertGreater(which, 5)

    def test_one_of_two_voters_is_never_taken_without_the_role_controller_either(self) -> None:
        self.document["cluster"].update(role_controller=False)
        self.document["node"]["eligible"] = False
        labels = self.api.nodes[2]["metadata"]["labels"]
        labels.pop(ETCD_LABEL)
        self.shell.member.update(known_members=2, active_peers=1)
        outcome = self.run_agent([change_restart()])
        self.assertEqual((outcome["state"], self.shell.starts), ("waiting", 0), outcome)

    def test_a_target_that_is_missing_or_no_number_refuses(self) -> None:
        for target in (None, "", "three"):
            with self.subTest(target):
                self.setUp()
                self.document["cluster"]["voters"] = target
                self.assert_untouched(self.run_agent())


class ResumeTest(VoterCase):
    """An agent killed while Compose replaced the container leaves none, and nothing else starts it."""

    def resume(self, running: str = "", returncode: int = 0) -> list[str]:
        parts: list[str] = []

        def play(document: Any, _: Any, check: bool, restart: bool = False, part: str = "", **__: Any) -> tuple[list[Any], int]:
            parts.append(f"{part} {document['host']} check={check} restart={restart} lock={self.switch.held}")
            return [], returncode

        with mock.patch.object(agent, "node_container", return_value=running), mock.patch.object(agent, "run_play", side_effect=play):
            agent.resume(self.settings, self.directory, self.switch)
        return parts

    def interrupted(self, state: str = "touched") -> None:
        (self.directory / "cordoned").write_text(state)
        (self.directory / "applying.json").write_text(json.dumps(self.document))

    def test_the_role_file_s_service_is_started_from_the_kept_state_under_the_lock(self) -> None:
        self.interrupted()
        self.assertEqual(self.resume(), ["host_restart.yml server-a check=False restart=True lock=True"])
        self.assertFalse(self.switch.held)

    def test_nothing_is_started_beside_a_running_container_or_when_no_recreate_was_interrupted(self) -> None:
        self.assertEqual(self.resume(), [])
        self.interrupted("cordoned")
        self.assertEqual(self.resume(), [])
        self.interrupted()
        self.assertEqual(self.resume(running="github-runner-k3s"), [])
        self.document["collection_version"] = "9.9.9"
        self.interrupted()
        self.assertEqual(self.resume(), [])

    def test_a_host_its_actuator_is_switching_is_left(self) -> None:
        self.interrupted()
        self.switch.busy = True
        self.assertEqual(self.resume(), [])

    def test_the_state_kept_for_it_is_there_when_the_container_is_replaced_and_gone_after(self) -> None:
        kept: list[Any] = []
        self.on_start = lambda: kept.append(json.loads((self.directory / "applying.json").read_text())["host"])
        self.run_agent()
        self.assertEqual(kept, ["server-a"])
        self.assertFalse((self.directory / "applying.json").exists())


class TerminationTest(VoterCase):
    """A run of site.yml stops the agent and needs the Lease."""

    def test_stopping_the_agent_anywhere_before_the_container_goes_gives_the_lease_back(self) -> None:
        def stop(*_: Any) -> Any:
            raise agent.Terminated()

        for name, target, attribute in (
            ("taking the actuator's lock", "switch", "take"),
            ("looking for the container", "shell", "refresh"),
            ("reading this member", "shell", "etcd"),
            ("waiting for runner pods", "shell", "runner_pods"),
            ("writing the files", "case", "stage"),
            ("fetching the images", "case", "fetch"),
        ):
            with self.subTest(name):
                self.setUp()
                holder = {"switch": self.switch, "shell": self.shell, "case": self}[target]
                with mock.patch.object(holder, attribute, side_effect=stop), self.assertRaises(agent.Terminated):
                    self.run_agent()
                self.assertEqual((self.api.holder, self.switch.held, self.shell.starts), ("", False, 0))

    def test_stopping_it_once_the_container_is_being_replaced_keeps_the_lease(self) -> None:
        def stop() -> None:
            raise agent.Terminated()

        self.on_start = stop
        with self.assertRaises(agent.Terminated):
            self.run_agent()
        self.assertTrue(self.api.holder)


class ClaimTest(VoterCase):
    def test_a_write_the_api_took_without_answering_counts_as_taken(self) -> None:
        send = self.api.__call__

        def lost(method: str, url: str, token: str, ca: str, body: bytes | None = None) -> tuple[Any, ...]:
            answer = send(method, url, token, ca, body)
            if method == "PUT" or method == "POST":
                raise OSError("connection reset")
            return answer

        cluster = agent.Cluster(self.document, self.settings, CREDENTIAL, send=lost)
        self.assertEqual(cluster.claim("host-agent/server-a/x"), "")

    def test_a_wait_ends_at_its_time_however_long_each_look_takes(self) -> None:
        clock = iter(range(0, 10000, 100))
        looks: list[int] = []
        self.assertFalse(agent._until(lambda: bool(looks.append(1)), 250, lambda _: None, clock=lambda: float(next(clock))))
        self.assertLess(len(looks), 5)


METRICS = """# TYPE etcd_server_has_leader gauge
etcd_server_has_leader 1
etcd_server_is_learner 0
etcd_server_id{server_id="abc"} 1
etcd_network_known_peers{Local="abc",Remote="abc"} 1
etcd_network_known_peers{Local="abc",Remote="def"} 1
etcd_network_known_peers{Local="abc",Remote="123"} 1
etcd_network_known_peers{Local="abc",Remote="old"} 0
etcd_network_active_peers{Local="abc",Remote="def"} 2
etcd_network_active_peers{Local="abc",Remote="123"} 0
etcd_network_active_peers{Local="abc",Remote="old"} 1
"""


class ReadingTest(unittest.TestCase):
    def test_this_member_s_metrics_are_read_as_the_role_controller_s_probe_reads_them(self) -> None:
        shell = agent.NodeShell(configuration(Path("/nowhere")), "github-runner-k3s")
        with mock.patch.object(shell, "_docker", return_value=METRICS):
            read = shell.etcd()
        self.assertEqual(read, {"id": "abc", "has_leader": True, "is_learner": False, "known_members": 3, "active_peers": 1})
        probe = subprocess.run(["jq", "-Rsc", "-L", str(ROOT / "scripts"), 'include "fleet-role-stats"; etcd_reading | {id, has_leader, is_learner, known_members, active_peers}'], input=METRICS, capture_output=True, text=True, check=True)
        self.assertEqual(json.loads(probe.stdout), read)

    def test_metrics_without_the_figures_are_an_error(self) -> None:
        shell = agent.NodeShell(configuration(Path("/nowhere")), "github-runner-k3s")
        with mock.patch.object(shell, "_docker", return_value="unrelated 1\n"), self.assertRaises(OSError):
            shell.etcd()

    def test_the_container_s_role_is_the_service_it_was_made_for(self) -> None:
        settings = configuration(Path("/nowhere"))
        self.assertEqual([agent.NodeShell(settings, name).role() for name in settings["node_containers"]], ["server", "agent"])

    def test_the_names_shared_with_the_controller_and_actuator_are_theirs(self) -> None:
        swap = (ROOT / "scripts" / "fleet-role-swap.jq").read_text()
        for name in agent.SWAP_ANNOTATIONS:
            self.assertIn(f'"{name.removeprefix(DOMAIN)}"', swap)
        self.assertIn(agent.DESIRED_ROLE_LABEL.removeprefix(DOMAIN), swap)
        self.assertIn(agent.REMOVE_ANNOTATION, swap)
        self.assertIn(agent.REMOVED_ANNOTATION, (ROOT / "scripts" / "fleet-role-stats.jq").read_text())
        self.assertIn(agent.RESTARTED_ANNOTATION, (ROOT / "scripts" / "fleet-role-stats.jq").read_text())
        self.assertIn(agent.RESTART_ANNOTATION, (ROOT / "scripts" / "fleet-role-stats.jq").read_text())
        self.assertEqual(agent.SWAP_HOLDER, DEFAULTS["github_runner_cluster_role_lease_holder"])
        self.assertEqual(agent.SWAP_ID_ANNOTATION, DEFAULTS["github_runner_cluster_role_lease_swap_id_annotation"])
        self.assertIn(agent.LEVEL_LABEL, (ROLE / "defaults" / "main.yml").read_text())


# Runs what it is given as `docker exec --interactive <container> ...`, on the host itself.
EXEC_DOCKER = """#!/bin/sh
[ "$1 $2 $3" = "exec --interactive proj-role-actuator-1" ] || { echo "no such container" >&2; exit 1; }
shift 3
exec "$@"
"""
# flock(1) as the actuator's image has it, for a machine without it: holds the lock while the command runs.
FLOCK = """#!/usr/bin/env python3
import fcntl, subprocess, sys
assert sys.argv[1] == "--nonblock", sys.argv
handle = open(sys.argv[2], "w")
try:
    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
except OSError:
    sys.exit(1)
sys.exit(subprocess.run(sys.argv[3:]).returncode)
"""


class SwitchLockTest(unittest.TestCase):
    def setUp(self) -> None:
        self.work = Path(tempfile.mkdtemp())
        for name, text in (("docker", EXEC_DOCKER), ("flock", FLOCK)):
            (self.work / "bin").mkdir(exist_ok=True)
            (self.work / "bin" / name).write_text(text)
            (self.work / "bin" / name).chmod(0o755)
        self.role, self.data = self.work / "role-dir", self.work / "data"
        self.role.mkdir()
        (self.data / "server" / "db").mkdir(parents=True)
        (self.role / "role").write_text("server")
        project = self.work / "project"
        (project / "role").mkdir(parents=True)
        self.env = project / "role" / "fleet-role-actuator.env"
        self.env.write_text(f'# comment\nCOMPOSE_PROJECT=proj\nCOMPOSE_FILES="a b"\nSTATE_DIR={project / "role"}\nROLE_DIR={self.role}\nK3S_DATA_DIR={self.data}\n')
        self.settings = configuration(self.work, project_dir=str(project), path=f"{self.work / 'bin'}{os.pathsep}{os.environ['PATH']}")

    def lock(self) -> Any:
        return agent.SwitchLock(self.settings)

    def test_it_reads_the_role_and_the_datastore_while_it_holds_the_actuator_s_lock(self) -> None:
        held = self.lock()
        self.assertEqual(held.take(), {"role": "server", "datastore": "yes", "tombstone": "no"})
        with self.assertRaises(OSError):
            self.lock().take()
        held.release()
        (self.role / "role").unlink()
        (self.data / "server" / "db" / "etcd").mkdir()
        (self.data / "server" / "db" / "etcd" / "tombstone").touch()
        again = self.lock()
        self.assertEqual(again.take(), {"role": "", "datastore": "yes", "tombstone": "yes"})
        again.release()

    def test_a_host_without_the_actuator_is_an_error(self) -> None:
        self.env.write_text(self.env.read_text().replace("=proj", "=other"))
        with self.assertRaises(OSError):
            self.lock().take()
        self.env.unlink()
        with self.assertRaises(OSError):
            self.lock().take()

    def test_the_lock_and_settings_are_the_actuator_s_own(self) -> None:
        actuator = (ROLE / "files" / "role" / "fleet-role-actuator-docker.sh").read_text()
        self.assertIn(f"SWITCH_LOCK=$STATE_DIR/{agent.SWITCH_LOCK}", actuator)
        template = (ROLE / "templates" / "role-actuator.env.j2").read_text()
        for name in ("COMPOSE_PROJECT", "STATE_DIR", "ROLE_DIR", "K3S_DATA_DIR"):
            self.assertIn(f"\n{name}=", template)


class RouteTest(unittest.TestCase):
    """Where a server cannot be reached directly, the request goes through the node's container."""

    def test_a_server_that_does_not_answer_directly_is_reached_through_the_container_from_then_on(self) -> None:
        tried: list[str] = []

        def direct(method: str, url: str, token: str, ca: str, body: bytes | None = None) -> tuple[Any, ...]:
            tried.append(f"direct {url}")
            if "peer" in url:
                raise OSError("no route")
            return 200, b"own", ""

        def tunnel(container: str, method: str, url: str, token: str, ca: str, body: bytes | None = None) -> tuple[Any, ...]:
            tried.append(f"{container} {url}")
            return 200, b"peer", ""

        route = agent.Route(configuration(Path("/nowhere")), direct=direct, tunnel=tunnel, find=lambda: "node")
        self.assertEqual(route("GET", "https://own:1/a", "t", "c")[1], b"own")
        self.assertEqual(route("GET", "https://peer:1/a", "t", "c")[1], b"peer")
        self.assertEqual(route("GET", "https://peer:1/b", "t", "c")[1], b"peer")
        self.assertEqual(tried, ["direct https://own:1/a", "direct https://peer:1/a", "node https://peer:1/a", "node https://peer:1/b"])
        route = agent.Route(configuration(Path("/nowhere")), direct=direct, tunnel=tunnel, find=lambda: "")
        with self.assertRaises(OSError):
            route("GET", "https://peer:1/a", "t", "c")


# Carries its standard streams to and from a TCP port, as `docker exec --interactive <container> tailscale nc <host> <port>` does.
PIPE_DOCKER = """#!/usr/bin/env python3
import os, socket, sys, threading
peer = socket.create_connection(("127.0.0.1", int(sys.argv[-1])))
def up():
    while data := os.read(0, 65536):
        peer.sendall(data)
threading.Thread(target=up, daemon=True).start()
while data := peer.recv(65536):
    os.write(1, data)
"""


class TunnelTest(unittest.TestCase):
    def test_a_long_answer_whose_body_follows_its_headers_late_is_read_whole(self) -> None:
        work = Path(tempfile.mkdtemp())
        (work / "docker").write_text(PIPE_DOCKER)
        (work / "docker").chmod(0o755)
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2", "-subj", "/CN=peer.invalid", "-addext", "subjectAltName=DNS:peer.invalid", "-keyout", str(work / "key.pem"), "-out", str(work / "cert.pem")], check=True, capture_output=True)
        body = b"x" * 2_000_000

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                assert self.headers["Authorization"] == "Bearer t"
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.flush()
                time.sleep(0.5)
                self.wfile.write(body)

            def log_message(self, *_: Any) -> None:
                pass

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(work / "cert.pem", work / "key.pem")
        server.socket = context.wrap_socket(server.socket, server_side=True)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        route = agent.Route(configuration(work, path=f"{work}{os.pathsep}{os.environ['PATH']}"))
        status, answer, date = route._through("node", "GET", f"https://peer.invalid:{server.server_port}/api", "t", base64.b64encode((work / "cert.pem").read_bytes()).decode())
        self.assertEqual((status, len(answer), bool(date)), (200, len(body), True))


class TaskTest(Evaluation):
    """The per-host part's own tasks for these hosts."""

    def run_part(self, part: str, docker: str, **options: Any) -> tuple[list[dict[str, Any]], int]:
        (self.work / "bin" / "docker").write_text(docker)
        project = self.work / "home" / ".github-runner"
        (project / "k3s").mkdir(exist_ok=True)
        (project / ".env").write_text("K3S_NODE_LABELS=github-runner.exadev.com/link=wired\nK3S_IMAGE_MAXIMUM_GC_AGE=24h\n")
        records, returncode = agent.run_play(voter_state(), installed_for(voter_state(), self.configuration), check=False, part=part, extra_environment={"DOCKER_LOG": str(self.log)}, **options)
        return records, returncode

    def docker(self, role: str = "server", pull: int = 0) -> str:
        return APPLY_DOCKER.replace('case "$1 $2" in\n', f'''case "$*" in
  *" pull "*) exit {pull} ;;
  *"up --detach"*) exit 0 ;;
  *fleet-role*) case "$*" in *"volume ls"*) echo github-runner_fleet-role ;; *) printf {role} ;; esac; exit 0 ;;
esac
case "$1 $2" in
''', 1)

    def test_the_container_is_started_as_the_role_its_role_file_names(self) -> None:
        for role in ("server", "agent"):
            with self.subTest(role):
                self.log.unlink(missing_ok=True)
                records, returncode = self.run_part("host_restart.yml", self.docker(role), restart=True)
                self.assertEqual((returncode, [r["task"] for r in records if r["failed"]]), (0, []), records)
                [up] = [call for call in self.calls() if "up --detach" in call]
                self.assertIn(f"--profile {role}", up)
                self.assertIn("docker-compose.fleet-role.yml", up)
                self.assertIn("docker-compose.node-labels.yml", up, "the list depends on the link's medium and storage bound the .env keeps")
                self.assertIn("docker-compose.kubelet-config.yml", up)

    def test_it_starts_nothing_unless_the_agent_is_restarting(self) -> None:
        _, returncode = self.run_part("host_restart.yml", self.docker())
        self.assertNotEqual(returncode, 0)
        self.assertFalse([call for call in self.calls() if "up --detach" in call])

    def test_images_are_fetched_and_a_registry_that_fails_is_a_failure(self) -> None:
        _, returncode = self.run_part("host_images.yml", self.docker(), restart=True)
        self.assertEqual(returncode, 0)
        self.assertTrue([call for call in self.calls() if " pull " in call])
        self.assertFalse([call for call in self.calls() if "up --detach" in call])
        _, returncode = self.run_part("host_images.yml", self.docker(pull=1), restart=True)
        self.assertNotEqual(returncode, 0)

    def test_the_actuator_s_files_are_compared_and_never_written(self) -> None:
        (self.work / "bin" / "docker").write_text(self.docker())
        report, records = agent.check(voter_state(), installed_for(voter_state(), self.configuration), extra_environment={"DOCKER_LOG": str(self.log)})
        self.assertIn("role_actuator_files.yml", {record["file"] for record in records if record["changed"]}, report)
        included = [task.get("ansible.builtin.include_tasks") for task in yaml.safe_load((TASKS / "host_part.yml").read_text())]
        self.assertLess(included.index("role_actuator_files.yml"), included.index("compose_files_in_use.yml"), "in a check run that file shortens the list of Compose files the settings name")
        self.assertFalse((self.work / "home" / ".github-runner" / "role").exists())


for _name in [name for name in dir(Evaluation) if name.startswith("test_")]:
    setattr(TaskTest, _name, None)
del Evaluation


if __name__ == "__main__":
    unittest.main()
