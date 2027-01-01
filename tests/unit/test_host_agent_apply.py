"""Tests for the host agent's apply mode: it writes only where both the host's own install and its published state say so, one host at a time under the fleet-regrade Lease, between health checks, never on a host that needs a central action, and never again for a desired state whose apply failed."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Mapping
from pathlib import Path
from typing import Any
from unittest import mock

import yaml

from test_host_agent import AGENT, DEFAULTS, ROOT, TASKS, TOKEN, Evaluation, agent, b64, configuration, installed_for, state

SETTING = "github_runner_cluster_host_agent_apply"
ETCD_LABEL = "node-role.kubernetes.io/etcd"
CREDENTIAL = {"token": TOKEN, "ca": b64("ca")}


def enabled_state(**variables: Any) -> dict[str, Any]:
    return state(**{SETTING: True, **variables})


def change(file: str = "project_files.yml", task: str = "Place the files") -> dict[str, Any]:
    return {"task": task, "file": file, "changed": True, "failed": False, "delegate_to": None}


def node(name: str, ready: bool = True, voter: bool = True) -> dict[str, Any]:
    labels = {ETCD_LABEL: "true"} if voter else {}
    return {"metadata": {"name": name, "labels": labels}, "status": {"conditions": [{"type": "Ready", "status": "True" if ready else "False"}, *([{"type": "EtcdIsVoter", "status": "True"}] if voter else [])]}}


class FakeApi:
    """The API server as the agent reaches it: the Lease, the Node list and each server's etcd check."""

    def __init__(self) -> None:
        self.lease: dict[str, Any] | None = None
        self.nodes = [node("server-a"), node("server-b"), node("agent-a", voter=False)]
        self.unhealthy_etcd: set[str] = set()
        self.conflict = False
        self.lease_status = 0
        # Seconds since the epoch at which each voter's k3s started: a day before the Date every answer carries.
        self.started = 1798545600.0
        self.requests: list[tuple[str, str]] = []

    def __call__(self, method: str, url: str, token: str, ca: str, body: bytes | None = None) -> tuple[int, bytes]:
        self.requests.append((method, url))
        if url.endswith("/metrics"):
            return 200, f"process_start_time_seconds {self.started}\n".encode(), "Wed, 30 Dec 2026 12:00:00 GMT"
        if url.endswith("/readyz/etcd"):
            host = url.split("//")[1].split(":")[0]
            return (500, b"etcd failed") if host in self.unhealthy_etcd else (200, b"ok")
        if url.endswith("/api/v1/nodes"):
            return 200, json.dumps({"items": self.nodes}).encode()
        assert "/apis/coordination.k8s.io/v1/namespaces/kube-system/leases" in url, url
        if self.lease_status:
            return self.lease_status, b"forbidden"
        if method == "GET":
            return (200, json.dumps(self.lease).encode()) if self.lease else (404, b"not found")
        if self.conflict:
            return 409, b"conflict"
        assert body is not None
        self.lease = json.loads(body)
        return 200, body

    @property
    def holder(self) -> str:
        return str((self.lease or {}).get("spec", {}).get("holderIdentity", ""))


class Play:
    """Stands in for the run of the per-host part outside check mode."""

    def __init__(self, api: FakeApi, returncode: int = 0, raises: BaseException | None = None, after: Any = None) -> None:
        self.api, self.returncode, self.raises, self.after = api, returncode, raises, after
        self.holders: list[str] = []

    def __call__(self, document: Mapping[str, Any]) -> tuple[list[dict[str, Any]], int]:
        self.holders.append(self.api.holder)
        if self.after:
            self.after()
        if self.raises:
            raise self.raises
        return [change()], self.returncode


class ApplyTest(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = Path(tempfile.mkdtemp())
        self.api = FakeApi()
        self.waits: list[float] = []
        self.secrets: dict[str, str] = {}
        self.settings = configuration(self.directory, apply=True, collections_path=str(ROOT / "playbooks" / "collections"), lease_name="fleet-regrade", lease_namespace="kube-system")
        self.play = Play(self.api)

    def apply(self, document: dict[str, Any] | None = None, records: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        document = document or enabled_state()
        cluster = agent.Cluster(document, self.settings, CREDENTIAL, send=self.api)
        records = [change()] if records is None else records
        check = agent.summarise(document, records, returncode=0)
        outcome: dict[str, Any] = agent.apply(document, check, records, self.directory, cluster, self.play, wait=self.waits.append, env_secrets=self.secrets)
        return outcome

    def marker(self) -> Path:
        return self.directory / "apply-failed.json"

    def test_it_is_off_by_default_and_needs_both_the_install_and_the_state(self) -> None:
        self.assertIs(DEFAULTS[SETTING], False)
        for installed, published, expected in ((False, False, False), (True, False, False), (False, True, False), (True, True, True), (True, "true", False)):
            with self.subTest(installed=installed, published=published):
                self.assertIs(agent.apply_enabled({"apply": installed}, state(**{SETTING: published})), expected)
        self.assertIs(agent.apply_enabled({}, enabled_state()), False)

    def test_it_applies_under_the_lease_and_gives_it_back(self) -> None:
        self.assertEqual(self.apply()["state"], "applied")
        self.assertEqual(len(self.play.holders), 1)
        self.assertTrue(self.play.holders[0].startswith("host-agent/server-a/"), self.play.holders)
        self.assertEqual(self.api.holder, "")
        self.assertFalse(self.marker().exists())

    def test_another_holder_an_unreadable_lease_and_a_lost_write_each_wait(self) -> None:
        held = {"metadata": {"resourceVersion": "1"}, "spec": {"holderIdentity": "server-turn/server-b/x", "leaseDurationSeconds": 3600, "renewTime": "2999-01-01T00:00:00.000000Z"}}
        for name, setup in (("held", {"lease": held}), ("forbidden", {"lease_status": 403}), ("conflict", {"conflict": True})):
            with self.subTest(name):
                self.api = FakeApi()
                for key, value in setup.items():
                    setattr(self.api, key, value)
                self.play = Play(self.api)
                self.assertEqual(self.apply()["state"], "waiting")
                self.assertEqual(self.play.holders, [])
                self.assertFalse(self.marker().exists())

    def test_nothing_is_applied_while_a_node_or_etcd_is_unhealthy(self) -> None:
        cases = {
            "own node not ready": lambda api: api.nodes.__setitem__(0, node("server-a", ready=False)),
            "another voter not ready": lambda api: api.nodes.__setitem__(1, node("server-b", ready=False)),
            "a voter gone from the cluster": lambda api: api.nodes.__delitem__(1),
            "a voter's etcd failing": lambda api: api.unhealthy_etcd.add("server-b.example.ts.net"),
            "a voter the state does not name": lambda api: api.nodes.append(node("stranger")),
        }
        for name, break_it in cases.items():
            with self.subTest(name):
                self.api = FakeApi()
                break_it(self.api)
                self.play = Play(self.api)
                outcome = self.apply()
                self.assertEqual(outcome["state"], "waiting", outcome)
                self.assertTrue(outcome["reasons"])
                self.assertEqual(self.play.holders, [])
                self.assertEqual(self.api.holder, "")
                self.assertFalse(self.marker().exists())

    def test_a_failed_apply_keeps_the_lease_and_is_not_retried_until_the_state_changes(self) -> None:
        self.play = Play(self.api, returncode=2)
        self.assertEqual(self.apply()["state"], "failed")
        self.assertTrue(self.api.holder.startswith("host-agent/"))
        self.assertTrue(self.marker().exists())
        self.api.lease = None
        self.play = Play(self.api)
        self.assertEqual(self.apply()["state"], "held_after_failure")
        self.assertEqual(self.play.holders, [])
        self.assertEqual(self.apply(enabled_state(github_runner_cluster_node_labels=["a=b"]))["state"], "applied")
        self.assertFalse(self.marker().exists())

    def test_an_apply_that_leaves_the_cluster_unhealthy_is_a_failure(self) -> None:
        self.play = Play(self.api, after=lambda: self.api.unhealthy_etcd.add("server-b.example.ts.net"))
        self.assertEqual(self.apply()["state"], "failed")
        self.assertTrue(self.marker().exists())
        self.assertNotEqual(self.api.holder, "")

    def test_a_health_check_that_fails_once_after_the_apply_is_read_again(self) -> None:
        def fail_once() -> None:
            self.api.unhealthy_etcd.add("server-b.example.ts.net")

        self.play = Play(self.api, after=fail_once)
        cluster_check = self.api.unhealthy_etcd
        with mock.patch.object(agent.time, "sleep", side_effect=AssertionError("apply waits through its argument")):
            document = enabled_state()
            cluster = agent.Cluster(document, self.settings, CREDENTIAL, send=self.api)
            outcome = agent.apply(document, agent.summarise(document, [change()], returncode=0), [change()], self.directory, cluster, self.play, wait=lambda _: cluster_check.clear())
        self.assertEqual(outcome["state"], "applied", outcome)

    def test_the_wait_after_an_apply_ends_well_inside_the_lease(self) -> None:
        self.play = Play(self.api, after=lambda: self.api.unhealthy_etcd.add("server-b.example.ts.net"))
        self.assertEqual(self.apply()["state"], "failed")
        self.assertTrue(self.waits)
        self.assertLess(agent.RUN_TIMEOUT_SECONDS + sum(self.waits), agent.LEASE_SECONDS)

    def test_a_changed_secret_is_a_new_desired_state(self) -> None:
        self.play = Play(self.api, returncode=2)
        self.assertEqual(self.apply()["state"], "failed")
        self.api.lease = None
        self.play = Play(self.api)
        self.secrets = {"k3s-token": "another"}
        self.assertEqual(self.apply()["state"], "applied")

    def test_a_server_asks_its_own_etcd_over_loopback(self) -> None:
        self.apply()
        etcd = {url for _, url in self.api.requests if url.endswith("/readyz/etcd")}
        self.assertEqual(etcd, {"https://127.0.0.1:6443/readyz/etcd", "https://server-b.example.ts.net:6443/readyz/etcd"})

    def test_a_terminated_apply_gives_the_lease_back_and_is_not_retried(self) -> None:
        self.play = Play(self.api, raises=agent.Terminated())
        with self.assertRaises(agent.Terminated):
            self.apply()
        self.assertEqual(self.api.holder, "")
        self.assertTrue(self.marker().exists())

    def test_an_apply_that_never_returned_is_not_retried(self) -> None:
        for error in (TimeoutError("timed out"), KeyboardInterrupt()):
            with self.subTest(type(error).__name__):
                self.marker().unlink(missing_ok=True)
                self.api = FakeApi()
                self.play = Play(self.api, raises=error)
                try:
                    self.assertEqual(self.apply()["state"], "failed")
                except KeyboardInterrupt:
                    pass
                self.assertTrue(self.marker().exists())

    def test_hosts_that_need_a_central_action_are_refused_before_the_lease_is_touched(self) -> None:
        eligible = enabled_state()
        eligible["node"]["eligible"] = True
        eligible["cluster"]["role_controller"] = True
        peer_on_lan = enabled_state()
        peer_on_lan["peers"][0]["etcd_lan_address"] = "192.0.2.2"
        cases: dict[str, tuple[dict[str, Any], list[dict[str, Any]]]] = {
            "headscale": ({**enabled_state(), "headscale": {"part": "server"}}, [change()]),
            "etcd on the LAN": (enabled_state(github_runner_cluster_etcd_lan_address="192.0.2.1"), [change()]),
            "a peer's etcd on the LAN": (peer_on_lan, [change()]),
            "a move to the other network": (enabled_state(), [change(), change("host_network_check.yml")]),
            "a Colima VM to resize": (enabled_state(), [change(), change("colima_size_check.yml")]),
            "a Colima memory left to be derived": (enabled_state(github_runner_cluster_colima_memory_reserved_gib=4), [change()]),
            "regrade files": (enabled_state(), [change(), change("regrade_files.yml")]),
            "a role directory to move": (enabled_state(), [change(), change("host_part.yml")]),
            "the role actuator's files": (eligible, [change(), change("role_actuator_files.yml")]),
        }
        for name, (document, records) in cases.items():
            with self.subTest(name):
                self.api = FakeApi()
                self.play = Play(self.api)
                outcome = self.apply(document, records)
                self.assertEqual(outcome["state"], "refused", outcome)
                self.assertTrue(outcome["reasons"])
                self.assertEqual(self.api.requests, [])
                self.assertEqual(self.play.holders, [])

    def test_a_host_already_on_the_host_network_with_a_vm_of_the_size_set_is_applied(self) -> None:
        for name, variables in {
            "host network": {"github_runner_cluster_network_mode": "host"},
            "Colima size": {"github_runner_cluster_colima_memory_gib": 16, "github_runner_cluster_colima_cpus": 4, "github_runner_cluster_colima_memory_reserved_gib": 4},
        }.items():
            with self.subTest(name):
                self.assertEqual(self.apply(enabled_state(**variables))["state"], "applied")

    def test_no_change_takes_no_lease_and_a_failed_check_is_never_applied(self) -> None:
        self.assertEqual(self.apply(records=[])["state"], "nothing_to_apply")
        failed = {"task": "t", "file": "docker_role.yml", "changed": False, "failed": True, "delegate_to": None}
        self.assertEqual(self.apply(records=[change(), failed])["state"], "refused")
        self.assertEqual(self.api.requests, [])


class OwnPythonTest(unittest.TestCase):
    """The agent runs on an interpreter of its own, which has no Ansible."""

    def test_the_lease_protocol_loads_without_ansible(self) -> None:
        script = """
import importlib.util, sys
spec = importlib.util.spec_from_file_location("a", sys.argv[1]); agent = importlib.util.module_from_spec(spec); spec.loader.exec_module(agent)
assert importlib.util.find_spec("ansible") is None
guard = agent._guard({"collections_path": sys.argv[2]})
absent = {"rc": 1, "stderr": "Error from server (NotFound)"}
assert guard.cluster_lease_claim(absent, "me", 0, 1, "n", "ns")["verb"] == "create"
assert agent._guard({"collections_path": sys.argv[2]}).cluster_lease_release(absent, "me")["verb"] == ""
assert agent._guard({"collections_path": sys.argv[2]}, "cluster_versions").cluster_k3s_version_change_blockers
"""
        done = subprocess.run([sys.executable, "-I", "-S", "-c", script, str(AGENT), str(ROOT / "playbooks" / "collections")], capture_output=True, text=True, check=False)
        self.assertEqual(done.returncode, 0, done.stderr)


class OperatorRunTest(unittest.TestCase):
    def test_the_installed_agent_is_stopped_before_a_run_writes_what_it_writes(self) -> None:
        main = yaml.safe_load((TASKS / "main.yml").read_text())
        included = [task.get("ansible.builtin.include_tasks") for task in main]
        stop = included.index("host_agent_stop.yml")
        for later in ("fleet_role_move.yml", "project_files.yml", "node_files.yml"):
            self.assertLess(stop, included.index(later))
        tasks = yaml.safe_load((TASKS / "host_agent_stop.yml").read_text())
        self.assertIn("not ansible_check_mode", str(tasks))
        self.assertIn("bootout", str(tasks))


class CommandTest(unittest.TestCase):
    def test_only_an_apply_drops_check_mode(self) -> None:
        settings = configuration(Path("/nowhere"))
        self.assertIn("--check", agent.ansible_command(settings, Path("/i"), Path("/e")))
        self.assertNotIn("--check", agent.ansible_command(settings, Path("/i"), Path("/e"), apply=True))
        self.assertNotIn("github_runner_cluster_host_agent_applying", agent.extra_variables(state()))
        self.assertIs(agent.extra_variables(state(), apply=True)["github_runner_cluster_host_agent_applying"], True)


# Answers as a host whose daemon runs no node container and holds no volume, and accepts the node-files volume being written.
APPLY_DOCKER = """#!/bin/sh
echo "$*" >> "$DOCKER_LOG"
case "$1 $2" in
  "context show") echo default ;;
  "context inspect"|"context ls"|"ps --all"|"volume ls"|"image inspect") ;;
  "volume create"|"run --rm") cat > /dev/null 2>&1 || true ;;
  *) echo "stand-in docker: refused $*" >&2; exit 1 ;;
esac
"""


class PerHostApplyTest(Evaluation):
    """One run of the per-host part outside check mode."""

    def run_apply(self, document: dict[str, Any]) -> tuple[list[dict[str, Any]], int]:
        (self.work / "bin" / "docker").write_text(APPLY_DOCKER)
        # The directories a run of site.yml creates before this part.
        (self.work / "home" / ".github-runner" / "k3s").mkdir(exist_ok=True)
        with mock.patch.dict("os.environ", {"DOCKER_LOG": str(self.log)}):
            records, returncode = agent.run_play(document, installed_for(document, self.configuration), check=False, extra_environment={"DOCKER_LOG": str(self.log)})
        return records, returncode

    def test_it_writes_the_project_files_and_entrypoint_and_starts_nothing(self) -> None:
        records, returncode = self.run_apply(enabled_state())
        self.assertEqual((returncode, [record["task"] for record in records if record["failed"]]), (0, []), records)
        project = self.work / "home" / ".github-runner"
        self.assertEqual((project / "docker-compose.yml").read_bytes(), (ROOT / "roles" / "github_runner_cluster" / "files" / "docker-compose.yml").read_bytes())
        self.assertFalse((project / ".env").exists())
        self.assertFalse((project / "regrade").exists())
        self.assertFalse([call for call in self.calls() if call.startswith("compose")], self.calls())
        self.assertIn("project_files.yml", {record["file"] for record in records if record["changed"]})

    def test_the_check_run_names_the_file_each_change_is_in(self) -> None:
        report, records = agent.check(state(), installed_for(state(), self.configuration), extra_environment={"DOCKER_LOG": str(self.log)})
        self.assertEqual(report["result"], "would_change", report)
        self.assertLessEqual({"project_files.yml", "node_files.yml"}, {record["file"] for record in records if record["changed"]})


SECRETS = {"k3s-token": "sentinel-k3s-token", "mesh-join-key": "sentinel-join-key"}


class UnmovedTest(Evaluation):
    """What tells a host whose node would move to the other network, or whose VM would be resized, from one that is as its settings say."""

    def found(self, part: str, docker: str = APPLY_DOCKER, **variables: Any) -> bool:
        (self.work / "bin" / "docker").write_text(docker)
        document = state(github_runner_cluster_runtime_path=self.configuration["path"], **variables)
        # What the tasks before this part work out on the host. The agent takes no such name from the published state, so they are added to what it gives the play.
        settings = json.loads((ROOT / agent.SETTINGS_FILE).read_text())
        facts = {name: value for name, value in variables.items() if name not in settings["published"] and name not in settings["installed"]}
        given = agent.extra_variables
        with mock.patch.object(agent, "extra_variables", lambda *arguments, **options: {**given(*arguments, **options), **facts}):
            records, returncode = agent.run_play(document, installed_for(document, self.configuration), check=True, part=part, extra_environment={"DOCKER_LOG": str(self.log)})
        self.assertEqual((returncode, [record["task"] for record in records if record["failed"]]), (0, []), records)
        return any(record["changed"] for record in records)

    def test_only_a_node_on_the_other_network_would_move(self) -> None:
        for running, mode, expected in (("running host", "host", False), ("running p_default", "bridge", False), ("running p_default", "host", True), ("running host", "bridge", True), ("exited host", "bridge", False), ("", "host", False)):
            with self.subTest(running=running, mode=mode):
                docker = APPLY_DOCKER.replace('case "$1 $2" in\n', f'case "$1 $2" in\n  "ps --all") echo "{running}" ;;\n', 1)
                self.assertIs(self.found("host_network_check.yml", docker, github_runner_cluster_network_mode=mode, github_runner_cluster_docker_role="server", github_runner_cluster_docker_cli_environment={}), expected)

    def test_only_a_vm_of_another_size_would_be_resized(self) -> None:
        instance = self.work / "colima" / "_lima" / "colima"
        instance.mkdir(parents=True)
        (instance / "lima.yaml").write_text("cpus: 4\nmemory: 16GiB\n")
        docker = APPLY_DOCKER.replace('"context inspect"|', "", 1).replace('case "$1 $2" in\n', f'case "$1 $2" in\n  "context inspect") echo "unix://{self.work}/colima/default/docker.sock" ;;\n', 1)
        for memory, cpus, expected in ((16, 4, False), (16, "", False), ("", 4, False), (12, 4, True), (16, 6, True)):
            with self.subTest(memory=memory, cpus=cpus):
                self.assertIs(self.found("colima_size_check.yml", docker, github_runner_cluster_colima_memory_gib=memory, github_runner_cluster_colima_cpus=cpus, github_runner_cluster_docker_cli_context="colima", github_runner_cluster_docker_cli_environment={}), expected)
        self.assertFalse(self.found("colima_size_check.yml", docker, github_runner_cluster_colima_memory_gib=12, github_runner_cluster_docker_cli_context="desktop-linux", github_runner_cluster_docker_cli_environment={}))

    def test_the_agent_looks_for_both_only_in_a_check_run(self) -> None:
        [look] = [task for task in yaml.safe_load((TASKS / "host_part.yml").read_text()) if "block" in task]
        self.assertIn("github_runner_cluster_host_agent_applying", look["when"])
        self.assertEqual([task["ansible.builtin.include_tasks"] for task in look["block"]], ["host_network_check.yml", "colima_size_check.yml"])


class EnvTest(Evaluation):
    """The node's .env, as the per-host part evaluates and writes it."""

    def bootstrapped(self, env: str = "K3S_TOKEN=old\n") -> Path:
        project = self.work / "home" / ".github-runner"
        (project / "k3s").mkdir(exist_ok=True)
        (project / ".env").write_text(env)
        return project

    def write(self, document: dict[str, Any]) -> dict[str, str]:
        (self.work / "bin" / "docker").write_text(APPLY_DOCKER)
        with mock.patch.dict("os.environ", {"DOCKER_LOG": str(self.log)}):
            records, returncode = agent.run_play(document, installed_for(document, self.configuration), check=False, secrets=SECRETS, extra_environment={"DOCKER_LOG": str(self.log)})
        self.assertEqual((returncode, [record["task"] for record in records if record["failed"]]), (0, []), records)
        self.assertNotIn("sentinel", json.dumps(records))
        text = (self.work / "home" / ".github-runner" / ".env").read_text()
        return dict(line.split("=", 1) for line in text.splitlines() if line and not line.startswith("#"))

    def test_env_is_written_from_the_state_and_the_host_s_secret(self) -> None:
        project = self.bootstrapped()
        written = self.write(enabled_state())
        self.assertEqual((written["K3S_TOKEN"], written["K3S_VPN_AUTH_JOIN_KEY"]), ("sentinel-k3s-token", "sentinel-join-key"))
        self.assertEqual((written["K3S_NODE_NAME"], written["K3S_TLS_SAN_LIST"]), ("server-a", "server-a"))
        self.assertEqual(written["COMPOSE_FILE"], str(project / "docker-compose.yml"))
        self.assertEqual((project / ".env").stat().st_mode & 0o777, 0o600)

    def test_what_only_a_run_of_site_yml_measures_is_kept_from_the_env_it_wrote(self) -> None:
        self.bootstrapped("K3S_IMAGE_GC_HIGH_PERCENT=40\nK3S_IMAGE_GC_LOW_PERCENT=30\nK3S_EVICTION_AVAILABLE=9Gi\nK3S_STORAGE_CEILING_GIB=123\nK3S_NODE_LABELS=a=b github-runner.exadev.com/link=wired\n")
        written = self.write(enabled_state(github_runner_cluster_voter_eligible=True))
        self.assertEqual((written["K3S_IMAGE_GC_HIGH_PERCENT"], written["K3S_STORAGE_CEILING_GIB"]), ("40", "123"))
        self.assertIn("github-runner.exadev.com/link=wired", written["K3S_NODE_LABELS"])

    def test_an_env_the_agent_wrote_reads_as_unchanged(self) -> None:
        self.bootstrapped("K3S_IMAGE_MAXIMUM_GC_AGE=24h\nK3S_NODE_LABELS=github-runner.exadev.com/link=wifi\n")
        document = enabled_state(github_runner_cluster_voter_eligible=True)
        self.assertEqual(self.write(document)["K3S_IMAGE_MAXIMUM_GC_AGE"], "24h")
        _, records = agent.check(document, installed_for(document, self.configuration), secrets=SECRETS, extra_environment={"DOCKER_LOG": str(self.log)})
        self.assertNotIn("env_file.yml", {record["file"] for record in records if record["changed"]})

    def test_a_check_run_reports_the_env_and_writes_nothing(self) -> None:
        project = self.bootstrapped()
        _, records = agent.check(state(), installed_for(state(), self.configuration), secrets=SECRETS, extra_environment={"DOCKER_LOG": str(self.log)})
        self.assertIn("env_file.yml", {record["file"] for record in records if record["changed"]})
        self.assertEqual((project / ".env").read_text(), "K3S_TOKEN=old\n")


def change_restart() -> dict[str, Any]:
    return change("restart_pending.yml", "Report that the container would be recreated")


class FakeShell:
    """This host's node as the agent reaches it through its container."""

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.pods = 0
        self.beat = "2999-01-01T00:00:00.000000Z"

    def cordon(self, on: bool) -> None:
        self.calls.append("cordon" if on else "uncordon")

    def runner_pods(self) -> int:
        return self.pods

    def heartbeat(self) -> str:
        return self.beat

    def started(self) -> str:
        return "2026-12-30T12:00:00.000000000Z"

    def mark(self, value: str) -> None:
        self.calls.append(f"mark {value.split(':')[0]}")

    def refresh(self) -> None:
        pass

    def etcd(self) -> dict[str, Any]:
        return {"id": "abc", "has_leader": True, "is_learner": False, "known_members": 3, "active_peers": 2}

    def restarted(self, at: str) -> None:
        self.calls.append("restarted")


THIRD_SERVER = {"host": "server-c", "node_name": "server-c", "address": "server-c.example.ts.net", "role": "server", "eligible": False, "native": False}


class RestartTest(ApplyTest):
    """The recreate that follows an apply where Compose's configuration changed."""

    def setUp(self) -> None:
        super().setUp()
        project = self.directory / "project"
        project.mkdir()
        (project / ".env").write_text("K3S_VERSION=v1.34.1-k3s1\n")
        self.settings.update(restart=True, project_dir=str(project), runner_wait_seconds=30, ready_seconds=30, stability_window_seconds=900)
        self.api.nodes.append(node("server-c"))
        for item in self.api.nodes:
            item["status"]["nodeInfo"] = {"kubeletVersion": "v1.34.1+k3s1"}
            item["metadata"]["labels"]["node-role.kubernetes.io/control-plane"] = "true" if item["metadata"]["name"].startswith("server") else ""
        self.shell = FakeShell()
        self.starts = 0
        self.start_code = 0

    def start(self) -> tuple[list[dict[str, Any]], int]:
        self.starts += 1
        return [change("restart.yml")], self.start_code

    def restart(self, document: dict[str, Any] | None = None) -> dict[str, Any]:
        document = document or enabled_state(**{"github_runner_cluster_host_agent_restart": True})
        document["peers"].append(THIRD_SERVER)
        cluster = agent.Cluster(document, self.settings, CREDENTIAL, send=self.api)
        records = [change_restart()]

        def write(_: Mapping[str, Any]) -> tuple[list[dict[str, Any]], int]:
            return records, 0

        outcome: dict[str, Any] = agent.apply(document, agent.summarise(document, records, returncode=0), records, self.directory, cluster, write, wait=lambda _: None, restart=(self.settings, self.shell, self.start))
        return outcome

    def test_it_needs_the_apply_setting_and_its_own_in_both_places(self) -> None:
        both = enabled_state(github_runner_cluster_host_agent_restart=True)
        self.assertTrue(agent.restart_enabled({"apply": True, "restart": True}, both))
        for settings, document in (({"apply": True}, both), ({"restart": True}, both), ({"apply": True, "restart": True}, enabled_state())):
            self.assertFalse(agent.restart_enabled(settings, document))

    def test_it_cordons_marks_starts_and_gives_everything_back(self) -> None:
        outcome = self.restart()
        self.assertEqual(outcome["state"], "restarted", outcome)
        self.assertEqual(self.shell.calls, ["cordon", "mark applying", "mark ", "uncordon"])
        self.assertEqual((self.starts, self.api.holder), (1, ""))
        self.assertFalse((self.directory / "cordoned").exists())

    def test_runner_pods_that_do_not_finish_leave_the_node_as_it_was(self) -> None:
        self.shell.pods = 1
        outcome = self.restart()
        self.assertEqual(outcome["state"], "waiting", outcome)
        self.assertEqual((self.shell.calls, self.starts, self.api.holder), (["cordon", "uncordon"], 0, ""))
        self.shell.pods = 0
        self.assertEqual(self.restart()["state"], "restarted", "a refused recreate is found again")

    def test_it_refuses_before_touching_the_node(self) -> None:
        def cordoned(api: FakeApi) -> None:
            api.nodes[0]["spec"] = {"unschedulable": True}

        def peer(state_: str) -> Any:
            return lambda api: api.nodes[2]["metadata"].__setitem__("annotations", {agent.RESTART_ANNOTATION: f"{state_}:abc"})

        def young(api: FakeApi) -> None:
            api.started = 1798631900.0

        def newer(api: FakeApi) -> None:
            api.nodes[0]["status"]["nodeInfo"]["kubeletVersion"] = "v1.35.0+k3s1"

        for name, setup in (("cordoned by someone else", cordoned), ("a peer applying", peer("applying")), ("a peer failed", peer("failed")), ("a voter that just started", young), ("a downgrade", newer)):
            with self.subTest(name):
                self.setUp()
                setup(self.api)
                outcome = self.restart()
                self.assertEqual(outcome["state"], "waiting", outcome)
                self.assertEqual((self.shell.calls, self.starts, self.api.holder), ([], 0, ""))

    def test_an_unreadable_start_time_refuses(self) -> None:
        send = self.api.__call__

        def no_metrics(method: str, url: str, token: str, ca: str, body: bytes | None = None) -> tuple[Any, ...]:
            return (403, b"", "") if url.endswith("/metrics") else send(method, url, token, ca, body)

        document = enabled_state()
        cluster = agent.Cluster(document, self.settings, CREDENTIAL, send=no_metrics)
        self.assertTrue(cluster.unsettled(900))

    def test_a_node_that_does_not_come_back_keeps_the_lease_and_stays_marked(self) -> None:
        self.shell.beat = "2000-01-01T00:00:00.000000Z"
        outcome = self.restart()
        self.assertEqual(outcome["state"], "failed", outcome)
        self.assertEqual(self.shell.calls, ["cordon", "mark applying", "mark failed"])
        self.assertNotEqual(self.api.holder, "")
        self.assertTrue(self.marker().exists() and (self.directory / "cordoned").exists())
        self.tidy()
        self.assertTrue((self.directory / "cordoned").exists(), "held while the failure stands")
        self.marker().unlink()
        self.tidy()
        self.assertEqual(self.shell.calls[-2:], ["mark ", "uncordon"])

    def test_termination_gives_the_lease_back_only_before_the_container_is_touched(self) -> None:
        def stop() -> Any:
            raise agent.Terminated()

        self.shell.runner_pods = stop  # type: ignore[method-assign]
        with self.assertRaises(agent.Terminated):
            self.restart()
        self.assertEqual((self.shell.calls, self.api.holder), (["cordon", "uncordon"], ""))
        self.setUp_again()
        self.start = stop  # type: ignore[method-assign]
        with self.assertRaises(agent.Terminated):
            self.restart()
        self.assertNotEqual(self.api.holder, "")
        self.assertTrue((self.directory / "cordoned").exists())

    def test_a_lease_lost_or_a_peer_marked_during_the_wait_stops_the_recreate(self) -> None:
        for name, happen in (("lease", lambda: self.api.lease["spec"].__setitem__("holderIdentity", "other")), ("peer", lambda: self.api.nodes[2]["metadata"].__setitem__("annotations", {agent.RESTART_ANNOTATION: "applying:abc"}))):
            with self.subTest(name):
                self.setUp()

                def pods(happen: Any = happen) -> int:
                    happen()
                    return 0

                self.shell.runner_pods = pods  # type: ignore[method-assign]
                outcome = self.restart()
                self.assertEqual(outcome["state"], "waiting", outcome)
                self.assertEqual((self.shell.calls, self.starts), (["cordon", "uncordon"], 0))

    def test_a_node_cordoned_by_an_agent_that_died_before_touching_it_is_freed(self) -> None:
        (self.directory / "cordoned").write_text("cordoned")
        self.marker().write_text("{}")
        self.tidy()
        self.assertEqual(self.shell.calls, ["mark ", "uncordon"])
        self.assertFalse(self.marker().exists() or (self.directory / "cordoned").exists())

    def test_a_node_that_cannot_be_marked_failed_still_reports_why(self) -> None:
        self.shell.beat = "2000-01-01T00:00:00.000000Z"
        mark = self.shell.mark

        def refuse(value: str) -> None:
            if value.startswith("failed"):
                raise OSError("no container")
            mark(value)

        self.shell.mark = refuse  # type: ignore[method-assign]
        outcome = self.restart()
        self.assertEqual((outcome["state"], outcome["reasons"]), ("failed", ["the node did not come back healthy"]))

    def tidy(self) -> None:
        agent.tidy(self.directory, self.shell, agent.Cluster(enabled_state(), self.settings, CREDENTIAL, send=self.api))

    def setUp_again(self) -> None:
        self.api.lease = None
        self.marker().unlink(missing_ok=True)
        self.shell = FakeShell()


# The base class's own tests run once, in ApplyTest.
for _name in [name for name in dir(ApplyTest) if name.startswith("test_")]:
    setattr(RestartTest, _name, None)


# A running server container made from one configuration, while Compose now renders another, which `up` accepts.
RECREATE_DOCKER = APPLY_DOCKER.replace('''case "$1 $2" in
''', '''case "$*" in
  *"config --hash"*) echo "k3s new-hash"; exit 0 ;;
  *"up --detach"*) exit 0 ;;
  *com.docker.compose.config-hash*) echo old-hash; exit 0 ;;
  "volume ls"*k3s-node*) echo github-runner_k3s-node; exit 0 ;;
esac
case "$1 $2" in
  "ps --all") case "$*" in *k3s-agent*) echo "" ;; *) echo running ;; esac ;;
''', 1)


class RecreateTaskTest(Evaluation):
    """The tasks that find a container Compose would recreate, and recreate it."""

    def run_part(self, restart: bool) -> list[dict[str, Any]]:
        (self.work / "bin" / "docker").write_text(RECREATE_DOCKER)
        (self.work / "home" / ".github-runner" / "k3s").mkdir(exist_ok=True)
        with mock.patch.dict("os.environ", {"DOCKER_LOG": str(self.log)}):
            records, returncode = agent.run_play(enabled_state(), installed_for(enabled_state(), self.configuration), check=False, restart=restart, part="host_restart.yml" if restart else "", extra_environment={"DOCKER_LOG": str(self.log)})
        self.assertEqual((returncode, [record["task"] for record in records if record["failed"]]), (0, []), records)
        return records

    def test_a_changed_configuration_is_reported_and_only_a_restart_run_starts_compose(self) -> None:
        self.assertTrue(agent.restart_pending(self.run_part(restart=False)))
        self.assertFalse([call for call in self.calls() if "up --detach" in call])
        self.run_part(restart=True)
        [up] = [call for call in self.calls() if "up --detach" in call]
        self.assertIn("--profile server", up)


def change_native(file: str = "config.yml") -> dict[str, Any]:
    return change(file, "Write the k3s agent configuration")


class NativeApplyTest(RestartTest):
    """A native worker: nothing is written until the node is cordoned and empty, and the write and restart are one run."""

    def setUp(self) -> None:
        super().setUp()
        self.written = 0
        self.fetch: list[str] = []
        # The node the state is for is a worker: neither a server nor a voter.
        self.api.nodes[0]["metadata"]["labels"] = {"node-role.kubernetes.io/control-plane": ""}

    def native_state(self, **variables: Any) -> dict[str, Any]:
        document = enabled_state(github_runner_cluster_host_agent_restart=True, github_runner_cluster_k3s_version="v1.34.1-k3s1", **variables)
        document["node"].update(native=True, inventory_role="agent")
        document["peers"].append(THIRD_SERVER)
        return document

    def native(self, document: dict[str, Any] | None = None, records: list[dict[str, Any]] | None = None, with_restart: bool = True) -> dict[str, Any]:
        document = document or self.native_state()
        cluster = agent.Cluster(document, self.settings, CREDENTIAL, send=self.api)
        records = [change_native()] if records is None else records

        def write(_: Mapping[str, Any]) -> tuple[list[dict[str, Any]], int]:
            self.written += 1
            return records, 0

        outcome: dict[str, Any] = agent.apply(document, agent.summarise(document, records, returncode=0), records, self.directory, cluster, write, wait=lambda _: None, restart=(self.settings, self.shell, self.start) if with_restart else None, prepare=lambda: self.fetch)
        return outcome

    def test_it_writes_and_restarts_together_on_an_emptied_node(self) -> None:
        outcome = self.native()
        self.assertEqual(outcome["state"], "restarted", outcome)
        self.assertEqual((self.written, self.starts, self.shell.calls), (0, 1, ["cordon", "mark applying", "mark ", "uncordon"]))

    def test_nothing_is_written_without_restart_with_runners_busy_or_with_no_binary(self) -> None:
        outcome = self.native(with_restart=False)
        self.assertEqual(outcome["state"], "refused", outcome)
        self.shell.pods = 1
        self.assertEqual(self.native()["state"], "waiting")
        self.shell.pods, self.fetch = 0, ["the k3s release binary could not be fetched"]
        self.shell.calls.clear()
        self.assertEqual(self.native()["state"], "waiting")
        self.assertEqual((self.written, self.starts, self.shell.calls, self.api.holder), (0, 0, [], ""))

    def test_a_worker_is_never_taken_ahead_of_the_servers(self) -> None:
        document = self.native_state()
        document["variables"]["github_runner_cluster_k3s_version"] = "v1.35.0-k3s1"
        self.assertEqual(self.native(document)["state"], "waiting")
        self.assertEqual(self.starts, 0)

    def test_an_eligible_standby_is_restarted_and_a_server_and_a_runtime_removal_are_not(self) -> None:
        standby = self.native_state()
        standby["node"]["eligible"], standby["cluster"]["role_controller"] = True, True
        self.assertEqual(self.native(standby)["state"], "restarted")
        server = self.native_state()
        server["node"]["inventory_role"] = "server"
        self.assertEqual(self.native(server)["state"], "refused")
        self.assertEqual(self.native(records=[change_native(), change_native("host_part_native.yml")])["state"], "refused")

    def test_a_restart_left_over_from_a_crash_is_taken_up(self) -> None:
        self.assertEqual(self.native(records=[change_restart()])["state"], "restarted")


for _name in [name for name in dir(RestartTest) if name.startswith("test_")]:
    setattr(NativeApplyTest, _name, None)


class InstallTest(unittest.TestCase):
    def test_the_install_writes_the_setting_and_clears_a_failed_apply(self) -> None:
        text = (TASKS / "host_agent_install.yml").read_text()
        self.assertIn('apply: "{{ github_runner_cluster_host_agent_apply | bool }}"', text)
        self.assertIn("apply-failed.json", text)
        options = yaml.safe_load((TASKS.parent / "meta" / "argument_specs.yml").read_text())["argument_specs"]["main"]["options"]
        self.assertEqual((options[SETTING]["type"], options[SETTING]["default"]), ("bool", False))


# The base class's own tests belong to test_host_agent.
for _name in [name for name in dir(Evaluation) if name.startswith("test_")]:
    setattr(PerHostApplyTest, _name, None)
    setattr(EnvTest, _name, None)
    setattr(UnmovedTest, _name, None)
    setattr(RecreateTaskTest, _name, None)
del Evaluation


if __name__ == "__main__":
    unittest.main()
