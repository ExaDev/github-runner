"""Tests for the filters the github_runner_cluster role reads a Colima profile's network bridge with: which running socket_vmnet serves the profile, and whether taskinfo puts that process in the darwin background tier."""

from __future__ import annotations

import importlib.util
import unittest
from pathlib import Path

PLUGIN = Path(__file__).resolve().parents[2] / "plugins" / "filter" / "vmnet_tier.py"
_spec = importlib.util.spec_from_file_location("vmnet_tier_filters", PLUGIN)
assert _spec is not None and _spec.loader is not None
vmnet_tier = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(vmnet_tier)

pids = vmnet_tier.cluster_socket_vmnet_pids
tier = vmnet_tier.cluster_task_tier
AnsibleFilterError = vmnet_tier.AnsibleFilterError
SOCKET = "/Users/example/.colima/node/daemon/vmnet.sock"
BRIDGE = "/opt/colima/bin/socket_vmnet --vmnet-mode bridged --socket-group staff --vmnet-interface en0 --pidfile /opt/colima/run/vmnet-node.pid"


def taskinfo(apptype: str, darwin_bg: str) -> str:
    """A taskinfo report cut down to the lines the filter reads, in the layout taskinfo prints them."""
    return "\n".join([
        'process: "socket_vmnet" [4242]',
        "requested policy",
        f"\treq apptype: {apptype}",
        f"\treq darwin BG: {darwin_bg}  ",
        "effective policy",
        "\teff role: TASK_UNSPECIFIED (PRIO_DARWIN_ROLE_DEFAULT)",
        f"\teff darwin BG: {darwin_bg}",
        "\teff iotier: THROTTLE_LEVEL_TIER1 (STANDARD)",
    ])


class SocketVmnetPidsTest(unittest.TestCase):
    def test_the_bridge_for_the_profiles_socket_is_found_and_not_the_sudo_that_started_it(self) -> None:
        listing = f"  101 sudo {BRIDGE} {SOCKET}\n  102 {BRIDGE} {SOCKET}\n  103 /usr/sbin/sshd -D\n"
        self.assertEqual(pids(listing, SOCKET), [102])

    def test_another_profiles_bridge_is_not_this_profiles(self) -> None:
        listing = f"  102 {BRIDGE} /Users/example/.colima/default/daemon/vmnet.sock\n"
        self.assertEqual(pids(listing, SOCKET), [])

    def test_no_bridge_running_is_an_empty_list(self) -> None:
        self.assertEqual(pids("  1 /sbin/launchd\n", SOCKET), [])

    def test_a_relative_socket_is_refused(self) -> None:
        with self.assertRaises(AnsibleFilterError):
            pids("", "node/daemon/vmnet.sock")


class TaskTierTest(unittest.TestCase):
    def test_a_background_daemon_is_in_the_background_tier(self) -> None:
        self.assertEqual(tier(taskinfo("TASK_APPTYPE_DAEMON_BACKGROUND", "YES")), {"apptype": "TASK_APPTYPE_DAEMON_BACKGROUND", "darwin_bg": True, "background": True})

    def test_a_process_put_in_the_background_by_its_policy_alone_is_in_it(self) -> None:
        self.assertTrue(tier(taskinfo("TASK_APPTYPE_DAEMON_INTERACTIVE", "YES"))["background"])

    def test_an_interactive_or_standard_daemon_is_not(self) -> None:
        for apptype in ("TASK_APPTYPE_DAEMON_INTERACTIVE", "TASK_APPTYPE_DAEMON_STANDARD"):
            with self.subTest(apptype=apptype):
                self.assertFalse(tier(taskinfo(apptype, "NO"))["background"])

    def test_a_report_without_the_lines_is_refused_rather_than_read_as_not_background(self) -> None:
        for report in ("", "pid 4242 no longer active, skipping", taskinfo("TASK_APPTYPE_DAEMON_STANDARD", "NO").replace("eff darwin BG", "eff other")):
            with self.subTest(report=report[:30]):
                with self.assertRaises(AnsibleFilterError):
                    tier(report)

    def test_the_filters_are_registered(self) -> None:
        self.assertEqual(set(vmnet_tier.FilterModule().filters()), {"cluster_socket_vmnet_pids", "cluster_task_tier"})


if __name__ == "__main__":
    unittest.main()
