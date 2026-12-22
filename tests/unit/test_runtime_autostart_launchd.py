"""Tests for the launchd daemon or agent the cluster role installs to start the runtime, the Colima home and context it runs with, and the other runtimes and check mode, run through the role against stand-ins (runtime_autostart_support.py)."""

from __future__ import annotations

import os
import plistlib
import re
import subprocess
import unittest
from pathlib import Path

from runtime_autostart_support import READS, UID, RoleFixture, failed_task


class LaunchdJobTest(RoleFixture):
    def test_the_node_profile_is_started_by_a_daemon_at_boot_with_nobody_logged_in(self) -> None:
        # The state of a Mac that has rebooted to the login window: no session, so no gui domain to load an agent into.
        result = self.run_node()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.changes(), ["colima-node colima start --profile node --activate=false", f"colima-node launchctl bootstrap system {self.node_daemon}"])
        daemon = plistlib.loads(self.node_daemon.read_bytes())
        self.assertEqual((daemon["Label"], daemon["UserName"], daemon["RunAtLoad"]), (self.LABEL, "example", True))
        self.assertEqual(daemon["EnvironmentVariables"], {"PATH": f"{self.bin}{os.pathsep}/usr/bin{os.pathsep}/bin", "HOME": str(self.home), "COLIMA_HOME": self.node_home})
        self.assertEqual(self.node_daemon.stat().st_mode & 0o777, 0o644)
        self.assertTrue((self.stub / "daemon-loaded").exists())
        self.assertFalse(self.node_agent.exists())
        self.assertFalse((self.home / "Library" / "LaunchAgents").exists())
        self.assertNotIn("loads at the next login", result.stdout)

    def test_the_daemon_is_written_and_loaded_as_root_and_nothing_else_is(self) -> None:
        self.run_node()
        sudo = (self.stub / "sudo.log").read_text().splitlines()
        self.assertTrue(any(f"{self.LABEL}.plist" in line or "ansible" in line for line in sudo), sudo)
        # The stand-in launchctl refuses the system domain without root, and the run passed, so the load and any unload went through sudo; the read-only calls and the colima start did not need it.
        self.assertEqual(len(self.system_calls()), 1)

    def test_the_daemon_is_also_installed_for_a_user_with_a_login_session_and_the_agent_never_is(self) -> None:
        self.state("session")
        result = self.run_node()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.changes()[-1], f"colima-node launchctl bootstrap system {self.node_daemon}")
        self.assertFalse((self.stub / "loaded").exists())
        self.assertEqual([call for call in self.calls() if "gui/" in call], [])

    def test_a_running_node_profile_is_not_started_again_when_the_daemon_is_installed(self) -> None:
        self.state("runtime-up")
        result = self.run_node()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.changes(), [f"colima-node launchctl bootstrap system {self.node_daemon}"])

    def test_a_host_the_previous_release_set_up_moves_from_the_agent_to_the_daemon(self) -> None:
        self.state("session", "runtime-up")
        self.v2_19_agent()
        result = self.run_node()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.changes(), [f"colima-node launchctl bootstrap system {self.node_daemon}", f"colima-node launchctl bootout gui/{UID}/{self.LABEL}"])
        self.assertFalse(self.node_agent.exists())
        self.assertFalse((self.stub / "loaded").exists())
        self.assertTrue((self.stub / "daemon-loaded").exists())
        self.assertTrue(self.node_daemon.exists())

    def test_an_agent_that_was_never_loaded_because_nobody_logged_in_is_only_deleted(self) -> None:
        # What m1 looked like after its reboot: the agent file on disk, the login window up.
        self.state("runtime-up")
        self.v2_19_agent()
        result = self.run_node()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertFalse(self.node_agent.exists())
        self.assertEqual([call for call in self.calls() if "gui/" in call and "launchctl print gui/" not in call], [])
        self.assertEqual(self.changes(), [f"colima-node launchctl bootstrap system {self.node_daemon}"])

    def test_the_agent_of_another_profile_is_left_alone(self) -> None:
        self.state("session", "runtime-up")
        other = self.home / "Library" / "LaunchAgents" / "com.exadev.github-runner.colima.default.plist"
        other.parent.mkdir(parents=True)
        other.write_text("<plist/>")
        self.run_node()
        self.assertEqual(other.read_text(), "<plist/>")

    def test_a_second_run_with_the_daemon_in_place_changes_nothing_and_loads_nothing(self) -> None:
        self.state("runtime-up")
        self.run_node()
        before = self.calls()
        sudo_before = (self.stub / "sudo.log").read_text()
        result = self.run_node()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.recap(result)["changed"], 0, result.stdout)
        self.assertEqual([call for call in self.calls()[len(before):] if not re.match(READS, call)], [])
        # The template runs as root to compare ownership; it is the only thing that does, and it changes nothing.
        self.assertEqual(self.system_calls(), [call for call in before if "launchctl bootstrap system" in call])
        self.assertTrue((self.stub / "sudo.log").read_text().startswith(sudo_before))

    def test_a_changed_daemon_is_unloaded_before_it_is_loaded_again(self) -> None:
        self.state("runtime-up")
        self.run_node()
        self.node_daemon.write_text(self.node_daemon.read_text().replace("start", "stop"))
        before = len(self.changes())
        result = self.run_node()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.changes()[before:], [f"colima-node launchctl bootout system/{self.LABEL}", f"colima-node launchctl bootstrap system {self.node_daemon}"])
        self.assertEqual(plistlib.loads(self.node_daemon.read_bytes())["ProgramArguments"], ["/bin/bash", f"{self.home}/.local/share/exadev-github-runner/colima-start/colima-start.sh", "node"])

    def test_a_daemon_that_is_in_place_but_not_loaded_is_loaded(self) -> None:
        self.state("runtime-up")
        self.run_node()
        (self.stub / "daemon-loaded").unlink()
        result = self.run_node()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.changes()[-1], f"colima-node launchctl bootstrap system {self.node_daemon}")

    def test_check_mode_installs_and_loads_nothing_and_removes_nothing(self) -> None:
        self.state("session", "runtime-up")
        self.v2_19_agent()
        result = self.run_node("--check", "--diff")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.changes(), [])
        self.assertFalse(self.node_daemon.exists())
        self.assertTrue(self.node_agent.exists())
        self.assertIn("UserName", result.stdout, "the diff shows the daemon's property list")
        self.assertGreater(self.recap(result)["changed"], 0)

    def test_a_host_set_back_to_login_retires_the_daemon(self) -> None:
        self.state("session", "runtime-up")
        self.run_node()
        result = self.run_node(github_runner_cluster_runtime_autostart_at="login")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.changes()[-2:], [f"colima-node launchctl bootstrap gui/{UID} {self.node_agent}", f"colima-node launchctl bootout system/{self.LABEL}"])
        self.assertFalse(self.node_daemon.exists())
        self.assertFalse((self.stub / "daemon-loaded").exists())
        self.assertTrue(self.node_agent.exists())

    def test_a_host_can_ask_for_a_daemon_for_any_profile(self) -> None:
        self.state("runtime-up")
        result = self.run_role(github_runner_cluster_runtime_autostart_at="boot")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(plistlib.loads((self.daemons / "com.exadev.github-runner.colima.default.plist").read_bytes())["UserName"], "example")
        self.assertFalse(self.plist.exists())

    def test_a_value_that_is_not_a_choice_is_refused_before_anything_changes(self) -> None:
        self.state("session")
        result = self.run_node(github_runner_cluster_runtime_autostart_at="sometimes")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("must be auto, login or boot, not sometimes", result.stdout)
        self.assertEqual(self.calls(), [])

    def test_the_default_profile_keeps_its_login_agent_and_never_touches_the_system_domain(self) -> None:
        self.state("session")
        result = self.run_role()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.changes(), ["colima colima start --profile default --activate=false", f"colima launchctl bootstrap gui/{UID} {self.plist}"])
        self.assertEqual(list(self.daemons.iterdir()), [])
        self.assertFalse((self.stub / "sudo.log").exists())
        # The profile's own job, by its label or its property list, never reaches the system domain; the VM priority daemon is a host-wide job of its own that does (below).
        self.assertEqual([call for call in self.calls() if re.search(r"launchctl \S+ system", call) and "com.exadev.github-runner.colima." in call], [])

    def test_the_default_profile_keeps_its_login_agent_beside_the_vm_priority_daemon_in_the_system_domain(self) -> None:
        self.state("session")
        result = self.run_role(github_runner_cluster_vm_priority=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        daemon = self.daemons / "com.exadev.github-runner.vm-priority.plist"
        self.assertEqual(self.changes(), ["colima colima start --profile default --activate=false", f"colima launchctl bootstrap gui/{UID} {self.plist}", f"- launchctl bootstrap system {daemon}"])
        self.assertEqual(list(self.daemons.iterdir()), [daemon])
        self.assertEqual(self.system_calls(), [f"- launchctl bootstrap system {daemon}"])
        self.assertEqual([call for call in self.calls() if re.search(r"launchctl \S+ system", call) and "com.exadev.github-runner.colima." in call], [])

    def test_autostart_off_leaves_an_installed_daemon_and_agent_as_they_are(self) -> None:
        self.state("runtime-up")
        self.node_daemon.write_text("<plist/>")
        self.v2_19_agent()
        result = self.run_node(github_runner_cluster_runtime_autostart=False)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual((self.node_daemon.read_text(), self.node_agent.read_text()), ("<plist/>", "<plist/>"))
        self.assertEqual(self.changes(), [])

    def test_the_variable_wins_over_the_context_and_the_context_is_not_read(self) -> None:
        # A profile that is stopped never reaches the stop's own read of the context, so the home comes from the variable alone.
        self.state("session")
        result = self.run_role(context="colima-node", github_runner_cluster_colima_home=self.elsewhere)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assert_colima_ran_in(self.elsewhere)
        self.assertFalse([call for call in self.calls() if " docker context " in call])

    def test_a_profile_in_the_default_home_runs_with_no_variable(self) -> None:
        self.state("session")
        self.run_role()
        self.assert_colima_ran_in("-")
        self.assertNotIn("COLIMA_HOME", plistlib.loads(self.plist.read_bytes())["EnvironmentVariables"])

    def test_a_context_that_is_not_the_profiles_socket_fails_before_anything_changes(self) -> None:
        self.state("session")
        result = self.run_role(context="colima-node", context_host="tcp://127.0.0.1:2375")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("set github_runner_cluster_colima_home", result.stdout)
        self.assertEqual(self.changes(), [])

    def test_a_stopped_profile_in_a_home_of_its_own_is_started_under_check_mode_reading_only(self) -> None:
        self.state("session")
        result = self.run_role("--check", context="colima-node", context_host=f"unix://{self.home}/.colima-node/node/docker.sock")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.changes(), [])

    def test_docker_desktop_and_other_runtimes_read_no_context(self) -> None:
        for context in ("desktop-linux", "orbstack"):
            with self.subTest(context=context):
                self.run_role(context=context)
                self.assertFalse([call for call in self.calls() if " docker context " in call])

    def test_a_second_run_changes_nothing(self) -> None:
        self.assert_a_second_run_changes_nothing("colima", None)

    def test_a_second_run_changes_nothing_for_a_profile_in_a_home_of_its_own(self) -> None:
        self.assert_a_second_run_changes_nothing("colima-node", f"unix://{self.home}/.colima-node/node/docker.sock")

    def test_a_running_runtime_is_not_started_again_but_still_gets_the_agent(self) -> None:
        self.state("session", "runtime-up")
        result = self.run_role()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.changes(), [f"colima launchctl bootstrap gui/{UID} {self.plist}"])
        self.assertTrue(self.plist.exists())

    def test_a_changed_definition_is_unloaded_before_it_is_loaded(self) -> None:
        self.state("session")
        self.run_role()
        self.plist.write_text(self.plist.read_text().replace("start", "stop"))
        before = len(self.changes())
        result = self.run_role()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.changes()[before:], [f"colima launchctl bootout gui/{UID}/com.exadev.github-runner.colima.default", f"colima launchctl bootstrap gui/{UID} {self.plist}"])
        self.assertEqual(plistlib.loads(self.plist.read_bytes())["ProgramArguments"], ["/bin/bash", f"{self.home}/.local/share/exadev-github-runner/colima-start/colima-start.sh", "default"])

    def test_without_a_login_session_the_agent_is_installed_and_left_for_the_next_login(self) -> None:
        result = self.run_role()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue(self.plist.exists())
        self.assertNotIn("bootstrap", " ".join(self.calls()))
        self.assertIn("loads at the next login", result.stdout)

    def test_a_malformed_property_list_never_replaces_the_installed_one(self) -> None:
        self.state("session")
        self.run_role()
        installed = self.plist.read_bytes()
        (self.bin / "plutil").write_text("#!/bin/sh\nexit 1\n")
        result = self.run_role("-e", "github_runner_cluster_runtime_path=" + f"{self.bin}{os.pathsep}/usr/bin{os.pathsep}/bin{os.pathsep}/changed")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.plist.read_bytes(), installed)

    def test_a_colima_that_will_not_start_fails_the_run_at_that_task(self) -> None:
        self.state("session", "colima-start-fails")
        result = self.run_role()
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(failed_task(result.stdout), "Start the Colima profile if it is stopped")
        self.assertFalse(self.plist.exists())

    def test_autostart_off_installs_nothing_and_a_stopped_runtime_fails_with_the_fix(self) -> None:
        self.state("session")
        result = self.run_role(github_runner_cluster_runtime_autostart=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(failed_task(result.stdout), "Fail unless the container runtime is up")
        self.assertIn("Colima profile default is not running on node1. Start it with `colima start --profile default`", result.stdout)
        self.assertEqual(self.changes(), [])
        self.assertFalse(self.plist.exists())

    def test_autostart_off_with_a_running_runtime_passes(self) -> None:
        self.state("runtime-up")
        result = self.run_role(github_runner_cluster_runtime_autostart=False)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.changes(), [])

    def test_docker_desktop_is_never_started_and_a_stopped_one_says_which_setting_to_turn_on(self) -> None:
        self.state("session")
        result = self.run_role(context="desktop-linux")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Docker Desktop is not running on node1, and this role cannot start it", result.stdout)
        self.assertIn("Settings > General > Start Docker Desktop when you sign in to your computer", result.stdout)
        self.assertEqual(self.changes(), [])
        self.assertFalse(self.plist.parent.exists())

    def test_a_running_docker_desktop_installs_nothing(self) -> None:
        self.state("session", "runtime-up")
        result = self.run_role(context="desktop-linux")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.changes(), [])
        self.assertFalse(self.plist.parent.exists())

    def test_another_runtime_is_only_checked(self) -> None:
        result = self.run_role(context="orbstack")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("The container runtime is not running on node1", result.stdout)
        self.assertEqual(self.changes(), [])

    def test_a_linux_host_is_not_touched(self) -> None:
        result = self.run_role(system="Linux")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.calls(), [])
        self.assertFalse((self.home / "Library").exists())

    def test_check_mode_starts_and_installs_nothing_and_does_not_fail_on_a_stopped_runtime(self) -> None:
        self.state("session")
        result = self.run_role("--check", "--diff")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.changes(), [])
        self.assertFalse(self.plist.exists())
        self.assertIn("com.exadev.github-runner.colima.default", result.stdout, "the diff shows the property list")

    def test_check_mode_reports_a_changed_definition(self) -> None:
        self.state("session")
        self.run_role()
        self.plist.write_text(self.plist.read_text().replace("start", "stop"))
        result = self.run_role("--check", "--diff")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertGreater(self.recap(result)["changed"], 0)
        self.assertIn("stop", self.plist.read_text())


class VmnetTierTest(RoleFixture):
    """The network bridge of the node's profile (socket_vmnet) inherits the tier of the launchd job that started the profile, and the role fails while it is in the background tier without restarting anything."""

    BRIDGE = "/opt/colima/bin/socket_vmnet --vmnet-mode bridged --socket-group staff --vmnet-interface en0 --pidfile /opt/colima/run/vmnet-node.pid"

    def bridge(self, apptype: str, darwin_bg: str, *, profile: str = "node") -> None:
        """A running bridge for a profile, started through sudo, with the policy taskinfo reports for it."""
        socket = f"{self.node_home}/{profile}/daemon/vmnet.sock"
        (self.stub / "processes").write_text(f"  4241 sudo {self.BRIDGE} {socket}\n  4242 {self.BRIDGE} {socket}\n    1 /sbin/launchd\n")
        (self.stub / "taskinfo-4242").write_text(f'process: "socket_vmnet" [4242]\nrequested policy\n\treq apptype: {apptype}\n\treq darwin BG: {darwin_bg}\neffective policy\n\teff darwin BG: {darwin_bg}\n')

    def taskinfo_calls(self) -> list[str]:
        return [call for call in self.calls() if " taskinfo " in call]

    def test_a_bridge_in_the_background_tier_fails_the_run_naming_the_restart_and_restarts_nothing(self) -> None:
        self.state("runtime-up", "daemon-loaded")
        self.bridge("TASK_APPTYPE_DAEMON_BACKGROUND", "YES")
        result = self.run_node()
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(failed_task(result.stdout), "Fail while the profile's network bridge runs in the background tier")
        self.assertIn("failed: [node1] (item=4242)", result.stdout)
        message = " ".join(result.stdout.split())
        for words in ("socket_vmnet (pid 4242)", "TASK_APPTYPE_DAEMON_BACKGROUND, darwin BG YES", "DOCKER_CONFIG=/var/empty colima stop --profile node", f"sudo launchctl kickstart system/{self.LABEL}"):
            self.assertIn(words, message)
        self.assertEqual([change for change in self.changes() if " colima " in f" {change} "], [])
        self.assertEqual(self.taskinfo_calls(), [call for call in self.taskinfo_calls() if call.endswith(" taskinfo 4242")])

    def test_a_bridge_the_interactive_job_started_passes(self) -> None:
        self.state("runtime-up", "daemon-loaded")
        self.bridge("TASK_APPTYPE_DAEMON_INTERACTIVE", "NO")
        result = self.run_node()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(len(self.taskinfo_calls()), 1)

    def test_another_profiles_bridge_is_not_read(self) -> None:
        self.state("runtime-up", "daemon-loaded")
        self.bridge("TASK_APPTYPE_DAEMON_BACKGROUND", "YES", profile="default")
        result = self.run_node()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.taskinfo_calls(), [])

    def test_a_profile_with_no_bridge_running_passes_without_reading_one(self) -> None:
        self.state("runtime-up", "daemon-loaded")
        result = self.run_node()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.taskinfo_calls(), [])


class RunningVmTest(RoleFixture):
    """Applying the role to a Mac whose VM runs, set up by a release whose start job ran `colima start` itself: the job is replaced and loaded again, and the VM and its network bridge are left as they are."""

    def test_the_new_start_job_replaces_the_old_one_and_neither_the_role_nor_the_job_touches_the_vm(self) -> None:
        self.state("runtime-up")
        self.assertEqual(self.run_node().returncode, 0)
        # The earlier release's definition.
        old = plistlib.loads(self.node_daemon.read_bytes())
        new_arguments = old["ProgramArguments"]
        old["ProgramArguments"] = ["/usr/bin/env", "colima", "start", "--profile", "node", "--activate=false"]
        self.node_daemon.write_bytes(plistlib.dumps(old))
        self.vm_running(Path(self.node_home))
        os.rename(f"{self.node_home}/_lima/colima", f"{self.node_home}/_lima/colima-node")
        bridges = self.work / "bridge-pids"
        bridges.mkdir()
        (bridges / "vmnet-node.pid").write_text("4242\n")
        (self.stub / "processes").write_text(f"4242 /opt/colima/bin/socket_vmnet --pidfile {bridges}/vmnet-node.pid {self.node_home}/node/daemon/vmnet.sock\n")
        (self.stub / "taskinfo-4242").write_text("\treq apptype: TASK_APPTYPE_DAEMON_INTERACTIVE\n\teff darwin BG: NO\n")
        sudo = self.stub / "sudo.log"
        before, sudo_before = len(self.calls()), len(sudo.read_text().splitlines())
        result = self.run_node()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(plistlib.loads(self.node_daemon.read_bytes())["ProgramArguments"], new_arguments)
        self.assertEqual([call for call in self.calls()[before:] if " colima " in f" {call.split(' ', 1)[1]} "], [])
        # Loading the job runs it (RunAtLoad). With the VM running it goes straight to `colima start`, which does nothing to a running profile.
        job = plistlib.loads(self.node_daemon.read_bytes())
        env = {**job["EnvironmentVariables"], "RUNTIME_STUB": str(self.stub), "RUNTIME_PROFILE": "node", "RUNTIME_HOME": str(self.home), "RUNTIME_VM_PID": str(os.getpid()), "COLIMA_BRIDGE_PID_DIR": str(bridges), "DOCKER_CONFIG": str(self.work / "docker-config")}
        before = len(self.calls())
        ran = subprocess.run(job["ProgramArguments"], env=env, capture_output=True, text=True, check=False, timeout=60)
        self.assertEqual(ran.returncode, 0, ran.stderr)
        self.assertEqual([call for call in self.calls()[before:] if " ps " not in call], ["- colima start --profile node --activate=false"])
        self.assertEqual([call for call in sudo.read_text().splitlines()[sudo_before:] if "pkill" in call], [])


class MissingAddressTest(RoleFixture):
    """A Colima profile set to have a network address whose VM was started without the interface that carries it, which Colima does with a warning only when the profile's network bridge fails. The role fails at the end of the run, naming the recovery, and restarts nothing."""

    def vm(self, *, attached: bool, address: bool = True) -> None:
        instance = Path(self.node_home) / "_lima" / "colima-node"
        instance.mkdir(parents=True, exist_ok=True)
        (instance / "lima.yaml").write_text("vmType: vz\ncpus: 4\nmemory: 8GiB\nnetworks:\n    - lima: user-v2\n" + ("    - socket: /vmnet.sock\n      interface: col0\n" if attached else ""))
        profile = Path(self.node_home) / "node"
        profile.mkdir(parents=True, exist_ok=True)
        (profile / "colima.yaml").write_text(f"network:\n  address: {str(address).lower()}\n  mode: bridged\n")

    def test_a_vm_without_its_address_fails_the_run_naming_the_recovery_and_restarts_nothing(self) -> None:
        self.state("runtime-up", "daemon-loaded")
        self.vm(attached=False)
        result = self.run_node()
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(failed_task(result.stdout), "Fail while the Colima VM runs without the network address its profile is set to have")
        message = " ".join(result.stdout.split())
        for words in ("DOCKER_CONFIG=/var/empty colima stop --profile node", f"sudo launchctl kickstart system/{self.LABEL}"):
            self.assertIn(words, message)
        self.assertEqual([change for change in self.changes() if " colima " in f" {change} "], [])

    def test_a_vm_with_its_address_or_set_for_none_passes(self) -> None:
        self.state("runtime-up", "daemon-loaded")
        for state in ({"attached": True}, {"attached": False, "address": False}):
            with self.subTest(**state):
                self.vm(**state)
                result = self.run_node()
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
