"""The Colima watchdog's alert from end to end: files/colima-watchdog.sh with a made-up failure, its report carried by the Node to scripts/heartbeat.sh, and the document that publishes read by scripts/fleet-alert.sh, each the real script against the stand-ins of its own tests. No share is hung for it."""

from __future__ import annotations

import json
import time
import unittest
from datetime import datetime, timedelta, timezone
from typing import Any

import test_colima_watchdog
import test_fleet_alert
import test_heartbeat

ANNOTATION = "github-runner.exadev.com/colima-watchdog"


class Watchdog(test_colima_watchdog.Watchdog):
    def runTest(self) -> None:
        """Instantiated for its fixture only."""


class Heartbeat(test_heartbeat.HeartbeatTest):
    def runTest(self) -> None:
        """Instantiated for its fixture only."""


class FleetAlert(test_fleet_alert.FleetAlertTest):
    def runTest(self) -> None:
        """Instantiated for its fixture only."""


def load_tests(loader: unittest.TestLoader, _tests: unittest.TestSuite, _pattern: str | None) -> unittest.TestSuite:
    """Only the route's own tests: the fixtures above inherit every test of the module they come from."""
    return loader.loadTestsFromTestCase(TheWholeRoute)


class TheWholeRoute(unittest.TestCase):
    def setUp(self) -> None:
        self.watchdog, self.heartbeat, self.notifier = Watchdog(), Heartbeat(), FleetAlert()
        for fixture in (self.watchdog, self.heartbeat, self.notifier):
            fixture.setUp()
            self.addCleanup(fixture.doCleanups)

    def run_watchdog(self, times: int = 1, **env: str) -> None:
        for _ in range(times):
            self.watchdog.run_watchdog(STUB_DOCKER_INFO="0", WATCHDOG_COMPOSE_PROJECT="github-runner", WATCHDOG_NODE_NAME="mac1", **env)

    def publish(self, report: str) -> dict[str, Any]:
        node = self.heartbeat.node("mac1", None)
        node["metadata"]["annotations"][ANNOTATION] = report  # type: ignore[index]
        result, files = self.heartbeat.tick(nodes=[node])
        self.assertEqual(result.returncode, 0, result.stderr)
        document: dict[str, Any] = json.loads(files[test_heartbeat.HEALTH_FILE])
        return document

    def announced(self, document: dict[str, Any]) -> tuple[list[str], list[str]]:
        """The bodies of the issues opened and the events of the webhooks sent."""
        self.notifier.log.unlink(missing_ok=True)
        result = self.notifier.alert(document, **self.notifier.issue_env(), **self.notifier.webhook_env())
        self.assertEqual(result.returncode, 0, result.stderr)
        bodies = [json.loads(call["body"]) for call in self.notifier.writes()]
        return [body["body"] for body in bodies if "title" in body], [body["event"] for body in bodies if "event" in body]

    def test_three_failed_reads_alert_and_two_do_not_and_nothing_is_restarted(self) -> None:
        self.run_watchdog(2, STUB_MOUNT_READ="1")
        self.assertEqual(self.announced(self.publish(self.watchdog.reports()[-1])), ([], []))
        self.run_watchdog(1, STUB_MOUNT_READ="1")
        issues, events = self.announced(self.publish(self.watchdog.reports()[-1]))
        self.assertEqual(events, ["watchdog_problem"])
        self.assertIn("mac1", issues[0])
        self.assertIn("could not be read", issues[0])
        self.assertEqual([call for call in self.watchdog.calls.read_text().splitlines() if call.startswith("colima") or "restart" in call], [])
        self.run_watchdog()
        self.assertEqual(self.announced(self.publish(self.watchdog.reports()[-1])), ([], ["watchdog_recovered"]))

    def test_a_drill_raises_the_same_alert_without_reading_the_share_and_ends_by_itself(self) -> None:
        drill = self.watchdog.state / "drill-until"
        drill.parent.mkdir(exist_ok=True)
        drill.write_text(f"{int(time.time()) + 600}\n")
        self.run_watchdog(3)
        self.assertNotIn("flock", self.watchdog.limactl.read_text())
        self.assertEqual(self.announced(self.publish(self.watchdog.reports()[-1]))[1], ["watchdog_problem"])
        drill.write_text(f"{int(time.time()) - 1}\n")
        self.run_watchdog()
        self.assertEqual(self.announced(self.publish(self.watchdog.reports()[-1]))[1], ["watchdog_recovered"])

    def test_a_watchdog_that_stops_reporting_alerts_though_its_last_report_was_good(self) -> None:
        self.run_watchdog()
        report = json.loads(self.watchdog.reports()[-1])
        self.assertEqual(report["problems"], [])
        report["at"] = (datetime.now(timezone.utc) - timedelta(seconds=901)).strftime("%Y-%m-%dT%H:%M:%SZ")
        issues, events = self.announced(self.publish(json.dumps(report)))
        self.assertEqual(events, ["watchdog_problem"])
        self.assertIn("has not reported since", issues[0])


if __name__ == "__main__":
    unittest.main()
