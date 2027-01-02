"""Tests for scripts/heartbeat.sh, one tick of the fleet heartbeat, run against scripted stand-ins for kubectl and curl with the real bash and jq."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import textwrap
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "heartbeat.sh"
UNSCHEDULABLE_AFTER_SECONDS = 180
LISTENER_SETTLE_SECONDS = 180
EXPECTED = ("arc-runners-a/runners-a", "arc-runners-b/runners-b")

# Answers the reads heartbeat.sh makes from FAKE_STATE (a JSON file): whether a node is Ready, whether the controller has a ready replica, and the runner pods.
FAKE_KUBECTL = textwrap.dedent(
    """\
    #!/usr/bin/env python3
    import json, os, sys
    args = sys.argv[1:]
    state = json.load(open(os.environ["FAKE_STATE"]))
    if args[:2] == ["get", "nodes"] and "-o" in args:
        sys.stdout.write(json.dumps({"items": state.get("nodes", [])}))
        sys.exit(0)
    if args[:2] == ["get", "deployment"]:
        sys.stdout.write(str(state["controller_replicas"]))
        sys.exit(0)
    if args[:2] == ["get", "cronjob"]:
        cronjob = state.get("cronjobs", {}).get(args[args.index("-n") + 1] + "/" + args[2])
        if cronjob is None:
            sys.exit(1)
        sys.stdout.write(cronjob if isinstance(cronjob, str) else json.dumps(cronjob))
        sys.exit(0)
    if args[:2] == ["get", "autoscalingrunnerset"]:
        sys.exit(0 if args[2] in state["scale_sets"] else 1)
    if args[:2] == ["get", "pods"] and "-A" not in args:
        selector = args[args.index("-l") + 1]
        release = next(part.split("=")[1] for part in selector.split(",") if part.startswith("actions.github.com/scale-set-name"))
        ages = state["listeners"].get(release, [])
        if isinstance(ages, str):
            sys.stdout.write(ages)
            sys.exit(0)
        ages = [10000] * ages if isinstance(ages, int) else ages
        import datetime
        now = datetime.datetime.now(datetime.timezone.utc)
        created = lambda age: (now - datetime.timedelta(seconds=age)).strftime("%Y-%m-%dT%H:%M:%SZ")
        sys.stdout.write(json.dumps({"items": [{"status": {"phase": "Running"}, "metadata": {"creationTimestamp": created(age)}} for age in ages]}))
        sys.exit(0)
    if args[:2] == ["get", "pods"]:
        sys.stdout.write(json.dumps({"items": state["pods"]}))
        sys.exit(0)
    if args[:2] == ["get", "configmap"]:
        key = args[-1].split("data.")[-1].rstrip("}").replace("\\.", ".")
        value = state.get("configmaps", {}).get(args[2], state["configmap"]).get(key)
        if value is None:
            sys.exit(1)
        sys.stdout.write(value)
        sys.exit(0)
    sys.stderr.write("unexpected kubectl call: %s\\n" % args)
    sys.exit(2)
    """
)

# A call with a body is the gist update, whose body is recorded because heartbeat.sh discards curl's output. A call without one is the read of the gist's last document, answered from FAKE_PREVIOUS (a file holding the health document the previous tick published) or refused when the test has none.
FAKE_CURL = textwrap.dedent(
    """\
    #!/usr/bin/env python3
    import json, os, sys
    args = sys.argv[1:]
    if "-d" in args:
        open(os.environ["FAKE_CURL_BODY"], "w").write(args[args.index("-d") + 1])
        sys.exit(0)
    previous = os.environ.get("FAKE_PREVIOUS")
    if not previous or not os.path.exists(previous):
        sys.exit(22)
    sys.stdout.write(json.dumps({"files": {"fleet-health.json": {"content": open(previous).read()}}}))
    """
)

TIMESTAMP_FILE = "arc-healthy-until"
HEALTH_FILE = "fleet-health.json"


def unschedulable_pod(seconds_ago: int) -> dict[str, object]:
    since = (datetime.now(timezone.utc) - timedelta(seconds=seconds_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {"status": {"conditions": [{"type": "PodScheduled", "status": "False", "reason": "Unschedulable", "lastTransitionTime": since}]}}


class HeartbeatTest(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir)
        for name, body in (("kubectl", FAKE_KUBECTL), ("curl", FAKE_CURL)):
            path = self.dir / name
            path.write_text(body)
            path.chmod(0o755)

    def tick(
        self,
        pods: list[dict[str, object]] | None = None,
        controller_replicas: int = 1,
        scale_sets: tuple[str, ...] = ("runners-a", "runners-b"),
        listeners: dict[str, int | list[int] | str] | None = None,
        configmap: dict[str, str] | None = None,
        nodes: list[dict[str, object]] | None = None,
        previous: dict[str, object] | None = None,
        env: dict[str, str] | None = None,
        state_extra: dict[str, object] | None = None,
    ) -> tuple[subprocess.CompletedProcess[str], dict[str, str]]:
        state = self.dir / "state.json"
        state.write_text(
            json.dumps(
                {
                    "controller_replicas": controller_replicas,
                    "pods": pods or [],
                    "scale_sets": list(scale_sets),
                    "listeners": {"runners-a": 1, "runners-b": 1} if listeners is None else listeners,
                    "configmap": configmap or {},
                    "nodes": [self.node("node1", None)] if nodes is None else nodes,
                    **(state_extra or {}),
                }
            )
        )
        body = self.dir / "curl-body.json"
        previous_file = self.dir / "previous-health.json"
        if previous is not None:
            previous_file.write_text(json.dumps(previous))
        env = {
            **os.environ,
            "PATH": f"{self.dir}{os.pathsep}{os.environ['PATH']}",
            "FAKE_STATE": str(state),
            "FAKE_CURL_BODY": str(body),
            "FAKE_PREVIOUS": str(previous_file),
            "HEARTBEAT_GH_TOKEN": "test-token",
            "HEARTBEAT_GIST_ID": "test-gist",
            "HEARTBEAT_UNSCHEDULABLE_AFTER_SECONDS": str(UNSCHEDULABLE_AFTER_SECONDS),
            "HEARTBEAT_LISTENER_SETTLE_SECONDS": str(LISTENER_SETTLE_SECONDS),
            "HEARTBEAT_EXPECTED_SCALE_SETS": " ".join(EXPECTED),
            **(env or {}),
        }
        result = subprocess.run(["bash", str(SCRIPT)], env=env, capture_output=True, text=True, check=False)
        files = {name: entry["content"] for name, entry in json.loads(body.read_text())["files"].items()} if body.exists() else {}
        return result, files

    def assertWithheld(self, files: dict[str, str]) -> None:
        """The refresh is withheld: no timestamp is written, but the health file says why."""
        self.assertNotIn(TIMESTAMP_FILE, files)
        health = json.loads(files[HEALTH_FILE])
        self.assertFalse(health["healthy"])
        self.assertTrue(health["reasons"])

    def test_oom_kills_are_published_as_figures_without_names_and_keep_the_fleet_healthy(self) -> None:
        records = [
            {"at": "2026-01-01T09:00:00Z", "cause": "Evicted", "limit": "4Gi", "scale_set": "arc-runners-a/runners-a", "repository": "example-org/secret-repo", "job": "secret-job"},
            {"at": "2026-01-01T10:00:00Z", "cause": "OOMKilled", "limit": "8Gi", "scale_set": "arc-runners-a/runners-a", "repository": "example-org/secret-repo", "job": "secret-job"},
        ]
        result, files = self.tick(state_extra={"configmaps": {"oom-kills": {"records": json.dumps(records)}}})
        self.assertEqual(result.returncode, 0, result.stderr)
        health = json.loads(files[HEALTH_FILE])
        self.assertTrue(health["healthy"])
        self.assertEqual(health["oom_kills"], {"recorded": 2, "latest_at": "2026-01-01T10:00:00Z", "latest_cause": "OOMKilled", "latest_limit": "8Gi"})
        self.assertNotIn("secret", json.dumps(files))

    def scheduled_job(self, cronjob: dict[str, object] | str | None, previous: dict[str, object] | None = None) -> dict[str, object]:
        """What one tick publishes of a CronJob whose last success may be an hour old. A tick with a late job still refreshes the gist: the fleet takes work whether or not somebody's backup ran."""
        cronjobs = {} if cronjob is None else {"example-ns/example-cronjob": cronjob}
        result, files = self.tick(env={"HEARTBEAT_SCHEDULED_JOBS": "nightly-copy=example-ns/example-cronjob=3600"}, state_extra={"cronjobs": cronjobs}, previous=previous)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(TIMESTAMP_FILE, files)
        self.assertNotIn("example-", files[HEALTH_FILE])
        [entry] = json.loads(files[HEALTH_FILE])["scheduled_jobs"]
        self.assertEqual(entry.pop("label"), "nightly-copy")
        return entry

    @staticmethod
    def ago(seconds: int) -> str:
        return (datetime.now(timezone.utc) - timedelta(seconds=seconds)).strftime("%Y-%m-%dT%H:%M:%SZ")

    def test_a_scheduled_job_that_succeeded_in_time_has_no_problem(self) -> None:
        last = self.ago(3000)
        self.assertEqual(self.scheduled_job({"metadata": {"creationTimestamp": self.ago(90000)}, "status": {"lastSuccessfulTime": last}}), {"last_success_at": last, "problem": None, "since": None})

    def test_a_scheduled_job_past_its_age_is_overdue_since_it_passed_it(self) -> None:
        now = datetime.now(timezone.utc).replace(microsecond=0)
        last, passed = ((now - timedelta(seconds=s)).strftime("%Y-%m-%dT%H:%M:%SZ") for s in (5000, 1400))
        # Suspended and failing alike: only a success counts, not that the job was started.
        cronjob = {"metadata": {"creationTimestamp": self.ago(90000)}, "spec": {"suspend": True}, "status": {"lastScheduleTime": self.ago(60), "lastSuccessfulTime": last}}
        self.assertEqual(self.scheduled_job(cronjob), {"last_success_at": last, "problem": "overdue", "since": passed})

    def test_a_scheduled_job_that_never_succeeded_is_counted_from_its_creation(self) -> None:
        new = self.scheduled_job({"metadata": {"creationTimestamp": self.ago(600)}, "status": {}})
        self.assertEqual(new, {"last_success_at": None, "problem": None, "since": None})
        old = self.scheduled_job({"metadata": {"creationTimestamp": self.ago(5000)}})
        self.assertEqual((old["last_success_at"], old["problem"]), (None, "overdue"))

    def test_a_scheduled_job_that_is_missing_or_unreadable_is_a_problem_since_it_was_first_seen(self) -> None:
        for cronjob in (None, "not json"):
            with self.subTest(cronjob):
                first = self.scheduled_job(cronjob)
                self.assertEqual((first["last_success_at"], first["problem"]), (None, "unreadable"))
                since = self.ago(1000)
                again = self.scheduled_job(cronjob, previous={"healthy": True, "scheduled_jobs": [{"label": "nightly-copy", "last_success_at": None, "problem": "unreadable", "since": since}]})
                self.assertEqual(again["since"], since)

    def test_a_malformed_scheduled_job_setting_stops_the_tick(self) -> None:
        for setting in ("example-ns/example-cronjob=3600", "a=b=3600", "a=b/c=soon"):
            with self.subTest(setting):
                result, files = self.tick(env={"HEARTBEAT_SCHEDULED_JOBS": setting})
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("HEARTBEAT_SCHEDULED_JOBS", result.stderr)
                self.assertEqual(files, {})

    def test_with_no_scheduled_job_configured_the_list_is_empty(self) -> None:
        _, files = self.tick()
        self.assertEqual(json.loads(files[HEALTH_FILE])["scheduled_jobs"], [])

    def test_an_empty_oom_record_differs_from_an_unreadable_one(self) -> None:
        _, files = self.tick(state_extra={"configmaps": {"oom-kills": {"records": "[]"}}})
        self.assertEqual(json.loads(files[HEALTH_FILE])["oom_kills"], {"recorded": 0, "latest_at": None, "latest_cause": None, "latest_limit": None})
        _, files = self.tick()
        self.assertIsNone(json.loads(files[HEALTH_FILE])["oom_kills"])

    def test_a_healthy_fleet_refreshes_the_gist(self) -> None:
        result, files = self.tick()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(TIMESTAMP_FILE, files)
        self.assertTrue(json.loads(files[HEALTH_FILE])["healthy"])

    def test_a_runner_pod_unschedulable_for_the_threshold_withholds_the_refresh(self) -> None:
        result, files = self.tick(pods=[unschedulable_pod(UNSCHEDULABLE_AFTER_SECONDS + 1)])
        self.assertEqual(result.returncode, 1)
        self.assertIn("unschedulable", result.stderr)
        self.assertWithheld(files)

    def test_a_runner_pod_only_just_unschedulable_does_not_withhold_the_refresh(self) -> None:
        result, files = self.tick(pods=[unschedulable_pod(0)])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(TIMESTAMP_FILE, files)

    def test_a_missing_scale_set_withholds_the_refresh(self) -> None:
        result, files = self.tick(scale_sets=("runners-a",))
        self.assertEqual(result.returncode, 1)
        self.assertIn("arc-runners-b/runners-b does not exist", result.stderr)
        self.assertWithheld(files)

    def test_a_scale_set_without_a_running_listener_withholds_the_refresh(self) -> None:
        result, files = self.tick(listeners={"runners-a": 1, "runners-b": 0})
        self.assertEqual(result.returncode, 1)
        self.assertIn("arc-runners-b/runners-b has no running listener", result.stderr)
        self.assertWithheld(files)

    def test_a_listener_recreated_within_the_settle_time_withholds_the_refresh(self) -> None:
        result, files = self.tick(listeners={"runners-a": 1, "runners-b": [LISTENER_SETTLE_SECONDS // 2]})
        self.assertEqual(result.returncode, 1)
        self.assertIn("arc-runners-b/runners-b has no listener older than", result.stderr)
        self.assertWithheld(files)

    def test_a_listener_older_than_the_settle_time_does_not_withhold_the_refresh(self) -> None:
        result, files = self.tick(listeners={"runners-a": 1, "runners-b": [LISTENER_SETTLE_SECONDS + 1]})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(TIMESTAMP_FILE, files)

    def test_an_old_listener_vouches_for_the_scale_set_beside_a_new_one(self) -> None:
        result, files = self.tick(listeners={"runners-a": 1, "runners-b": [0, LISTENER_SETTLE_SECONDS + 1]})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(TIMESTAMP_FILE, files)

    def test_unreadable_listener_pods_fail_loudly_instead_of_reading_as_no_listener(self) -> None:
        result, files = self.tick(listeners={"runners-a": 1, "runners-b": "not json"})
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("has no running listener", result.stderr)
        self.assertIn("parse error", result.stderr)
        self.assertNotIn(TIMESTAMP_FILE, files)

    def test_a_fleet_of_nothing_but_not_ready_nodes_withholds_the_refresh(self) -> None:
        result, files = self.tick(nodes=[self.node("a", None, ready=False), self.node("b", None, ready=False)])
        self.assertEqual(result.returncode, 1)
        self.assertIn("no node reports Ready", result.stderr)
        self.assertWithheld(files)

    def test_one_not_ready_node_among_ready_ones_does_not_withhold_the_refresh(self) -> None:
        result, files = self.tick(nodes=[self.node("a", None), self.node("b", None, ready=False)])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(TIMESTAMP_FILE, files)

    def test_a_cluster_with_no_nodes_withholds_the_refresh(self) -> None:
        result, files = self.tick(nodes=[])
        self.assertEqual(result.returncode, 1)
        self.assertWithheld(files)

    def test_a_controller_without_a_ready_replica_withholds_the_refresh(self) -> None:
        result, files = self.tick(controller_replicas=0)
        self.assertEqual(result.returncode, 1)
        self.assertWithheld(files)

    ROLE_STATUS = {"decision": {"action": "none"}, "hosts": {"a": {"verdict": "fit"}}}

    def role_tick(self, *, role_status: str | None, env: dict[str, str] | None = None, **kwargs: object) -> tuple[subprocess.CompletedProcess[str], dict[str, str]]:
        configmaps: dict[str, dict[str, str]] = {"autoscaler-status": {"status.json": json.dumps({"mode": "autoscaler"})}}
        if role_status is not None:
            configmaps["fleet-role-status"] = {"status.json": role_status}
        return self.tick(env={"FLEET_ROLE_STATUS_CONFIGMAP": "fleet-role-status", **(env or {})}, state_extra={"configmaps": configmaps}, **kwargs)  # type: ignore[arg-type]

    def test_the_role_controllers_status_is_republished_beside_the_autoscalers(self) -> None:
        result, files = self.role_tick(role_status=json.dumps(self.ROLE_STATUS))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(files["fleet-role-status.json"]), self.ROLE_STATUS)
        self.assertEqual(json.loads(files["autoscaler-status.json"]), {"mode": "autoscaler"})

    def test_the_role_controllers_status_goes_to_the_gist_file_it_is_given(self) -> None:
        result, files = self.role_tick(role_status=json.dumps(self.ROLE_STATUS), env={"FLEET_ROLE_STATUS_GIST_FILE": "roles.json"})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(files["roles.json"]), self.ROLE_STATUS)
        self.assertNotIn("fleet-role-status.json", files)

    def test_without_a_role_controller_nothing_is_republished_for_it(self) -> None:
        result, files = self.tick(configmap={"status.json": json.dumps({"mode": "autoscaler"})})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("fleet-role-status.json", files)

    def test_an_empty_role_status_is_not_republished(self) -> None:
        result, files = self.role_tick(role_status="")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("fleet-role-status.json", files)

    def test_the_role_controllers_status_is_withheld_with_the_autoscalers_while_the_fleet_is_not_vouched_for(self) -> None:
        result, files = self.role_tick(role_status=json.dumps(self.ROLE_STATUS), controller_replicas=0)
        self.assertEqual(result.returncode, 1)
        self.assertNotIn("fleet-role-status.json", files)
        self.assertNotIn("autoscaler-status.json", files)

    @staticmethod
    def job_peaks(*peaks: int) -> str:
        return json.dumps(
            {
                f"secret-org/private-repo|secret-org/private-repo/.github/workflows/ci.yml@refs/heads/main|job-{i}": {
                    "repo": "secret-org/private-repo",
                    "workflow": "ci.yml",
                    "job": f"job-{i}",
                    "peak_mib": peak,
                    "last_seen": 1,
                }
                for i, peak in enumerate(peaks)
            }
        )

    def test_the_distribution_of_measured_peaks_is_published_without_any_names(self) -> None:
        configmap = {"job-peak": self.job_peaks(100, 200, 300, 4000), "status.json": json.dumps({"pod_limit_mib": 7168})}
        result, files = self.tick(configmap=configmap)
        self.assertEqual(result.returncode, 0, result.stderr)
        summary = json.loads(files["job-peak-summary.json"])
        self.assertEqual(
            summary,
            {"jobs": 4, "repos": 1, "first_seen": "1970-01-01T00:00:01Z", "last_seen": "1970-01-01T00:00:01Z", "p50_mib": 200, "p95_mib": 4000, "max_mib": 4000, "pod_limit_mib": 7168},
        )
        self.assertNotIn("secret-org", files["job-peak-summary.json"])
        self.assertNotIn("private-repo", files["job-peak-summary.json"])

    def test_no_summary_is_published_before_any_peak_has_been_measured(self) -> None:
        result, files = self.tick()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("job-peak-summary.json", files)

    def test_the_summary_is_published_even_when_the_fleet_is_unhealthy(self) -> None:
        result, files = self.tick(controller_replicas=0, configmap={"job-peak": self.job_peaks(150)})
        self.assertEqual(result.returncode, 1)
        self.assertEqual(json.loads(files["job-peak-summary.json"])["jobs"], 1)

    def test_the_summary_counts_distinct_repositories_and_the_period_covered(self) -> None:
        entries = {
            "a|w|j1": {"repo": "org/a", "workflow": "w", "job": "j1", "peak_mib": 100, "last_seen": 1000},
            "a|w|j2": {"repo": "org/a", "workflow": "w", "job": "j2", "peak_mib": 200, "last_seen": 3000},
            "b|w|j1": {"repo": "org/b", "workflow": "w", "job": "j1", "peak_mib": 300, "last_seen": 2000},
        }
        result, files = self.tick(configmap={"job-peak": json.dumps(entries)})
        self.assertEqual(result.returncode, 0, result.stderr)
        summary = json.loads(files["job-peak-summary.json"])
        self.assertEqual((summary["jobs"], summary["repos"]), (3, 2))
        self.assertEqual((summary["first_seen"], summary["last_seen"]), ("1970-01-01T00:16:40Z", "1970-01-01T00:50:00Z"))
        self.assertNotIn("org/a", files["job-peak-summary.json"])

    def health(self, **kwargs: object) -> dict[str, object]:
        _, files = self.tick(**kwargs)  # type: ignore[arg-type]
        health: dict[str, object] = json.loads(files[HEALTH_FILE])
        return health

    def test_a_healthy_fleet_has_no_unhealthy_onset_and_no_not_ready_nodes(self) -> None:
        health = self.health()
        self.assertIsNone(health["unhealthy_since"])
        self.assertEqual(health["not_ready_nodes"], [])

    def test_a_not_ready_server_is_published_as_one_with_the_time_it_was_first_seen(self) -> None:
        nodes = [self.node("a", None), self.node("b", None, ready=False, control_plane=True), self.node("c", None, ready=False)]
        health = self.health(nodes=nodes)
        self.assertEqual([(n["node"], n["control_plane"]) for n in health["not_ready_nodes"]], [("b", True), ("c", False)])  # type: ignore[attr-defined, union-attr]
        self.assertTrue(all(n["since"] == health["at"] for n in health["not_ready_nodes"]))  # type: ignore[attr-defined, union-attr]

    def test_a_server_regrading_has_stepped_down_is_published_with_its_level(self) -> None:
        nodes = [self.node("a", None), self.node("b", None, ready=False, control_plane=True, regrade_level="etcd-only"), self.node("c", None, ready=False, control_plane=True)]
        health = self.health(nodes=nodes)
        self.assertEqual([(n["node"], n["regrade_level"]) for n in health["not_ready_nodes"]], [("b", "etcd-only"), ("c", None)])  # type: ignore[attr-defined, union-attr]

    def test_a_ready_server_at_a_level_below_full_is_not_listed(self) -> None:
        # control-plane is cordoned and drained but still Ready, so there is nothing to report.
        health = self.health(nodes=[self.node("a", None), self.node("b", None, control_plane=True, regrade_level="control-plane")])
        self.assertEqual(health["not_ready_nodes"], [])

    def test_the_label_the_level_is_read_from_can_be_changed(self) -> None:
        node = self.node("b", None, ready=False, control_plane=True)
        node["metadata"]["labels"]["example.test/level"] = "etcd-only"  # type: ignore[index]
        _, files = self.tick(nodes=[self.node("a", None), node], env={"HEARTBEAT_REGRADE_LEVEL_LABEL": "example.test/level"})
        self.assertEqual(json.loads(files[HEALTH_FILE])["not_ready_nodes"][0]["regrade_level"], "etcd-only")

    def test_a_node_still_not_ready_keeps_the_onset_the_last_tick_published(self) -> None:
        previous = {"healthy": True, "unhealthy_since": None, "not_ready_nodes": [{"node": "b", "control_plane": True, "since": "2000-01-01T00:00:00Z"}]}
        nodes = [self.node("a", None), self.node("b", None, ready=False, control_plane=True), self.node("c", None, ready=False)]
        health = self.health(nodes=nodes, previous=previous)
        since = {n["node"]: n["since"] for n in health["not_ready_nodes"]}  # type: ignore[attr-defined, union-attr]
        self.assertEqual(since["b"], "2000-01-01T00:00:00Z")
        self.assertEqual(since["c"], health["at"])

    def test_an_unhealthy_fleet_publishes_when_it_stopped_being_healthy(self) -> None:
        health = self.health(controller_replicas=0)
        self.assertEqual(health["unhealthy_since"], health["at"])

    def test_a_fleet_still_unhealthy_keeps_the_onset_the_last_tick_published(self) -> None:
        previous = {"healthy": False, "unhealthy_since": "2000-01-01T00:00:00Z", "not_ready_nodes": []}
        health = self.health(controller_replicas=0, previous=previous)
        self.assertEqual(health["unhealthy_since"], "2000-01-01T00:00:00Z")

    def test_a_fleet_that_was_healthy_last_tick_starts_a_new_onset(self) -> None:
        previous = {"healthy": True, "unhealthy_since": "2000-01-01T00:00:00Z", "not_ready_nodes": []}
        health = self.health(controller_replicas=0, previous=previous)
        self.assertEqual(health["unhealthy_since"], health["at"])

    def test_a_failed_read_of_the_last_document_restarts_every_onset_at_now(self) -> None:
        health = self.health(controller_replicas=0, nodes=[self.node("b", None, ready=False, control_plane=True), self.node("a", None)])
        self.assertEqual(health["unhealthy_since"], health["at"])
        self.assertEqual(health["not_ready_nodes"][0]["since"], health["at"])  # type: ignore[index]


    ANNOTATION = "github-runner.exadev.com/deployed-version"

    def node(self, name: str, version: str | None, ready: bool = True, control_plane: bool = False, regrade_level: str | None = None) -> dict[str, object]:
        annotations = {} if version is None else {self.ANNOTATION: version}
        labels = {"node-role.kubernetes.io/control-plane": "true"} if control_plane else {}
        if regrade_level is not None:
            labels["github-runner.exadev.com/regrade-level"] = regrade_level
        return {
            "metadata": {"name": name, "annotations": annotations, "labels": labels},
            "status": {"conditions": [{"type": "Ready", "status": "True" if ready else "False"}]},
        }

    def deployed(self, **kwargs: object) -> dict[str, object]:
        result, files = self.tick(**kwargs)  # type: ignore[arg-type]
        self.assertEqual(result.returncode, 0, result.stderr)
        deployed: dict[str, object] = json.loads(files[HEALTH_FILE])["deployed"]
        return deployed

    # What each Mac's Colima watchdog last recorded on its Node.

    WATCHDOG = "github-runner.exadev.com/colima-watchdog"

    def watchdogs(self, report: str | None, previous: dict[str, object] | None = None, **node: object) -> list[dict[str, object]]:
        item = self.node("mac1", None, **node)  # type: ignore[arg-type]
        if report is not None:
            item["metadata"]["annotations"][self.WATCHDOG] = report  # type: ignore[index]
        result, files = self.tick(nodes=[item], previous=previous)
        self.assertEqual(result.returncode, 0, result.stderr)
        watchdogs: list[dict[str, object]] = json.loads(files[HEALTH_FILE])["watchdogs"]
        return watchdogs

    def report(self, seconds_ago: int, *problems: object) -> str:
        return json.dumps({"at": self.ago(seconds_ago), "problems": problems})

    def test_a_node_without_a_watchdogs_report_is_not_listed(self) -> None:
        self.assertEqual(self.watchdogs(None), [])

    def test_a_recent_report_is_published_with_its_problems_and_keeps_the_fleet_healthy(self) -> None:
        [good] = self.watchdogs(self.report(60))
        self.assertEqual((good["node"], good["problems"], good["since"]), ("mac1", [], None))
        [bad] = self.watchdogs(self.report(60, "mount_unreadable"))
        self.assertEqual(bad["problems"], ["mount_unreadable"])
        self.assertIsNotNone(bad["since"])

    def test_a_problem_keeps_the_time_it_was_first_seen(self) -> None:
        since = self.ago(5000)
        previous = {"healthy": True, "watchdogs": [{"node": "mac1", "reported_at": since, "problems": ["mount_unreadable"], "since": since}]}
        self.assertEqual(self.watchdogs(self.report(60, "mount_unreadable"), previous)[0]["since"], since)

    def test_a_report_older_than_three_intervals_is_silence_since_it_passed_them(self) -> None:
        self.assertEqual(self.watchdogs(self.report(890))[0]["problems"], [])
        [entry] = self.watchdogs(self.report(1000, "mount_unreadable"))
        self.assertEqual(entry["problems"], ["silent"])
        self.assertLess(str(entry["since"]), self.ago(60))

    def test_a_server_regrading_has_stepped_down_is_not_silent(self) -> None:
        # At etcd-only it has no API server or kubelet of its own to record a report through.
        self.assertEqual(self.watchdogs(self.report(5000), control_plane=True, regrade_level="etcd-only")[0]["problems"], [])

    def test_a_report_that_is_no_report_is_a_problem_and_its_text_is_not_published(self) -> None:
        for text in ("nonsense", "[]", '{"at": "yesterday"}', '{"problems": []}'):
            with self.subTest(text=text):
                self.assertEqual(self.watchdogs(text)[0]["problems"], ["unreadable"])
        self.assertEqual(self.watchdogs(self.report(1, "/Users/example", 7, "no_address"))[0]["problems"], ["no_address"])

    def test_each_scope_reports_the_version_it_last_recorded(self) -> None:
        deployed = self.deployed(configmap={"arc": "1.17.0"}, nodes=[self.node("mini", "1.17.0"), self.node("m3", "1.16.0")])
        self.assertEqual(deployed, {"platform": "1.17.0", "nodes": {"mini": "1.17.0", "m3": "1.16.0"}})

    def test_a_scope_with_no_stamp_is_null_so_it_shows_as_behind(self) -> None:
        deployed = self.deployed(nodes=[self.node("mini", None)])
        self.assertEqual(deployed, {"platform": None, "nodes": {"mini": None}})

    def test_the_deployed_state_is_published_even_when_the_fleet_is_unhealthy(self) -> None:
        result, files = self.tick(controller_replicas=0, configmap={"arc": "1.17.0"})
        self.assertEqual(result.returncode, 1)
        self.assertEqual(json.loads(files[HEALTH_FILE])["deployed"]["platform"], "1.17.0")


if __name__ == "__main__":
    unittest.main()
