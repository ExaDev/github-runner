"""Tests for how the cluster role sizes a Colima node VM from the inventory (tasks/colima_size.yml and tasks/colima_size_turn.yml): the filters that read the profile's size and the fleet-regrade Lease (plugins/filter/cluster_colima.py, plugins/filter/cluster_guard.py), and the tasks run through the role (tests/colima_size/run.yml) against stand-ins for docker and colima, so no real VM, Docker daemon or cluster is reached. Each profile's VM is also a fixture Lima instance under COLIMA_HOME, which the role reads its size from, and the stand-in `colima list` and `colima status` hang, as they do while a VM's Lima host agent does not answer although the VM runs."""

from __future__ import annotations

import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import ModuleType
from typing import Any

import yaml

from docker_context_store import read_contexts, write_contexts

ROOT = Path(__file__).resolve().parents[2]
ROLE = ROOT / "roles" / "github_runner_cluster"
RUN = ROOT / "tests" / "colima_size" / "run.yml"
ANSIBLE_PLAYBOOK = os.environ.get("ANSIBLE_PLAYBOOK", "ansible-playbook")
DEFAULTS: dict[str, Any] = yaml.safe_load((ROLE / "defaults" / "main.yml").read_text())
GIB = 1024**3


def load_filter(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(f"{name}_filters", ROOT / "plugins" / "filter" / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


colima = load_filter("cluster_colima")
guard = load_filter("cluster_guard")


# Writes a profile's VM as its Lima instance: the size in lima.yaml, as Lima writes it, and vz.pid naming a live process while it runs. Shared by the stand-in (as source, through STUB) and the test's own setup.
MIRROR = """def mirror(state, home, vm_pid):
    import os
    instance = os.path.join(home, "_lima", "colima" if state["name"] == "default" else "colima-" + state["name"])
    os.makedirs(instance, exist_ok=True)
    with open(os.path.join(instance, "lima.yaml"), "w") as config:
        config.write("vmType: vz\\ncpus: %d\\nmemory: %dMiB\\nmounts:\\n" % (state["cpus"], state["memory"] // 1024 ** 2))
        # The folders the VM shares, each as colima start --mount takes it; by default the role's own, under the home beside the Colima home.
        for mount in state.get("mounts", [os.path.join(os.path.dirname(home), ".github-runner") + ":w"]):
            config.write("    - location: %s/\\n      writable: %s\\n" % (mount.removesuffix(":w"), str(mount.endswith(":w")).lower()))
    pid = os.path.join(instance, "vz.pid")
    if state["status"] == "Running":
        with open(pid, "w") as handle:
            handle.write(vm_pid + "\\n")
    elif os.path.exists(pid):
        os.remove(pid)
"""
exec(MIRROR)


def listing(name: str = "node", cpus: int = 2, memory_gib: int = 4, status: str = "Running") -> str:
    """What files/colima_vm.pl prints for a profile, as `colima list --profile <name> --json` does: one JSON document per line, memory in bytes (the fields the reader gives, and arch, disk and runtime, which only colima prints)."""
    return json.dumps({"name": name, "status": status, "arch": "aarch64", "cpus": cpus, "memory": memory_gib * GIB, "disk": 100 * GIB, "runtime": "docker"}) + "\n"


class ColimaSizeFilterTest(unittest.TestCase):
    def test_a_profile_of_another_size_is_resized_to_the_values_set(self) -> None:
        plan = colima.cluster_colima_resize(listing(cpus=2, memory_gib=4), "node", 8, 4)
        self.assertEqual(plan["arguments"], ["--memory", "8", "--cpus", "4"])
        self.assertEqual(plan["changes"], ["memory from 4 GiB to 8 GiB", "CPUs from 2 to 4"])

    def test_a_profile_of_the_size_set_needs_nothing(self) -> None:
        self.assertEqual(colima.cluster_colima_resize(listing(cpus=4, memory_gib=8), "node", "8", "4")["changes"], [])

    def test_an_empty_value_keeps_that_part_of_the_size(self) -> None:
        plan = colima.cluster_colima_resize(listing(cpus=2, memory_gib=4), "node", "", 4)
        self.assertEqual((plan["arguments"], plan["changes"]), (["--cpus", "4"], ["CPUs from 2 to 4"]))
        self.assertEqual(colima.cluster_colima_resize(listing(), "node", "", "")["arguments"], [])

    def test_memory_that_is_not_a_whole_number_of_gib_is_reported_as_it_is(self) -> None:
        line = json.dumps({"name": "node", "cpus": 2, "memory": 6 * GIB + GIB // 2}) + "\n"
        self.assertEqual(colima.cluster_colima_resize(line, "node", 6, "")["changes"], ["memory from 6.5 GiB to 6 GiB"])

    def test_the_profile_asked_for_is_the_one_read(self) -> None:
        plan = colima.cluster_colima_resize(listing("other", cpus=8, memory_gib=16) + listing("node", cpus=4, memory_gib=8), "node", 8, 4)
        self.assertEqual(plan["changes"], [])

    def test_a_profile_without_a_lima_instance_is_an_error(self) -> None:
        with self.assertRaisesRegex(colima.AnsibleFilterError, "Colima has no Lima instance for the profile node"):
            colima.cluster_colima_resize(listing("other"), "node", 8, 4)

    def test_a_value_that_is_not_a_positive_whole_number_is_refused_with_its_name(self) -> None:
        for memory, cpus, name in ((8.5, "", "github_runner_cluster_colima_memory_gib"), ("8.5", "", "github_runner_cluster_colima_memory_gib"), ("", "four", "github_runner_cluster_colima_cpus"), (0, "", "github_runner_cluster_colima_memory_gib"), ("", -2, "github_runner_cluster_colima_cpus"), (True, "", "github_runner_cluster_colima_memory_gib"), ("", "4 ", "github_runner_cluster_colima_cpus")):
            with self.subTest(memory=memory, cpus=cpus), self.assertRaisesRegex(colima.AnsibleFilterError, name):
                colima.cluster_colima_size(memory, cpus)

    def test_whole_numbers_given_as_text_or_numbers_are_taken(self) -> None:
        self.assertEqual(colima.cluster_colima_size("12", 6), {"memory_gib": 12, "cpus": 6, "arguments": ["--memory", "12", "--cpus", "6"]})
        self.assertEqual(colima.cluster_colima_size("", None), {"memory_gib": None, "cpus": None, "arguments": []})

    def test_the_filters_are_registered(self) -> None:
        filters = colima.FilterModule().filters()
        self.assertIs(filters["cluster_colima_size"], colima.cluster_colima_size)
        self.assertIs(filters["cluster_colima_resize"], colima.cluster_colima_resize)


# A 32 GiB host as ansible_facts['memtotal_mb'] gives it (MiB). With a 3.4 GiB guest baseline and a 7 GiB runner limit the node floor is ceil(3.4 + 7) = 11 GiB.
HOST_MIB = 32 * 1024


NO_TART: dict[str, Any] = colima.cluster_colima_tart(False, "", "", "")


def memory(explicit: Any = "", reserved: Any = "", host_reserve: Any = 2, runner: Any = 7, host_mib: Any = HOST_MIB, baseline: Any = 3.4, tart: dict[str, Any] = NO_TART) -> dict[str, Any]:
    result: dict[str, Any] = colima.cluster_colima_memory(explicit, host_mib, reserved, host_reserve, baseline, runner, tart)
    return result


# A Tart runner as the fleet's Macs run one: one slot of a macOS VM with 8 CPUs and 8 GiB.
TART = colima.cluster_colima_tart(True, 1, 8, 8192)


class ColimaTartFilterTest(unittest.TestCase):
    def test_a_tart_runner_takes_every_slot_at_once(self) -> None:
        self.assertEqual(colima.cluster_colima_tart(True, 2, 4, 8192), {"present": True, "cpus": 8, "memory_gib": 16})
        self.assertEqual(colima.cluster_colima_tart("true", 1, 4, 6144), {"present": True, "cpus": 4, "memory_gib": 6})

    def test_without_a_tart_runner_nothing_is_taken_and_its_sizes_are_not_read(self) -> None:
        self.assertEqual(colima.cluster_colima_tart(False, "", "", ""), {"present": False, "cpus": 0, "memory_gib": 0})

    def test_an_enabled_runner_with_a_size_that_is_not_a_whole_number_is_refused_with_its_name(self) -> None:
        with self.assertRaisesRegex(colima.AnsibleFilterError, "github_runner_macos_tart_runner_cpu"):
            colima.cluster_colima_tart(True, 1, "four", 8192)

    def test_the_tart_runners_memory_is_taken_beside_the_reserves(self) -> None:
        # 32 - 2 for other work - 8 for the Tart VM - 8 for macOS = 14 GiB.
        plan = memory(reserved=2, host_reserve=8, tart=TART)
        self.assertEqual((plan["memory_gib"], plan["available_gib"]), (14, 14))

    def test_an_explicit_memory_that_fit_without_the_tart_runner_is_refused_beside_it(self) -> None:
        # The figures of a host whose reserve counted the Tart VM in itself: 32 - 10 - 8 = 14 fit before; with the Tart VM counted on its own it is 6.
        self.assertEqual(memory(explicit=14, reserved=10, host_reserve=8)["memory_gib"], 14)
        with self.assertRaises(colima.AnsibleFilterError) as raised:
            memory(explicit=14, reserved=10, host_reserve=8, tart=TART)
        for figure in ("github_runner_cluster_colima_memory_gib 14", "6 GiB this host can spare", "8 GiB for the Tart runner's macOS VMs"):
            self.assertIn(figure, str(raised.exception))

    def test_a_tart_runner_bounds_the_memory_without_a_reserve_and_derives_nothing(self) -> None:
        plan = memory(host_reserve=8, runner="", tart=TART)
        self.assertEqual((plan["memory_gib"], plan["source"], plan["available_gib"]), (None, "none", 16))
        with self.assertRaisesRegex(colima.AnsibleFilterError, "16 GiB this host can spare"):
            memory(explicit=20, host_reserve=8, tart=TART)


class ColimaBudgetFilterTest(unittest.TestCase):
    def budget(self, vm_cpus: int = 2, vm_gib: int = 14, cpus: Any = "", plan: dict[str, Any] | None = None, host_cpus: Any = 10, tart: dict[str, Any] = TART) -> dict[str, Any]:
        result: dict[str, Any] = colima.cluster_colima_budget(listing("node", vm_cpus, vm_gib), "node", plan or memory(host_reserve=8, tart=tart), cpus, host_cpus, tart)
        return result

    def test_a_vm_that_fits_beside_the_tart_runner_passes(self) -> None:
        self.assertEqual(self.budget(), {"memory_gib": 14, "cpus": 2, "available_gib": 16, "available_cpus": 2})

    def test_cpus_the_profile_has_are_held_to_the_host_less_the_tart_runners(self) -> None:
        # The case that starved a voter: a 6-CPU node VM beside an 8-CPU Tart VM on a 10-CPU host.
        with self.assertRaises(colima.AnsibleFilterError) as raised:
            self.budget(vm_cpus=6)
        for figure in ("its 6 CPUs (as the profile has them)", "the Tart runner's 8", "the host's 10"):
            self.assertIn(figure, str(raised.exception))

    def test_cpus_set_are_what_is_checked_not_the_profiles(self) -> None:
        self.assertEqual(self.budget(vm_cpus=6, cpus=2)["cpus"], 2)
        with self.assertRaisesRegex(colima.AnsibleFilterError, "set by github_runner_cluster_colima_cpus"):
            self.budget(vm_cpus=2, cpus=3)

    def test_memory_the_profile_has_is_held_to_what_the_host_can_spare(self) -> None:
        with self.assertRaisesRegex(colima.AnsibleFilterError, "its memory, 20 GiB \\(as the profile has it\\), is more than the 16 GiB"):
            self.budget(vm_gib=20)

    def test_without_a_tart_runner_nothing_is_checked(self) -> None:
        self.assertEqual(self.budget(vm_cpus=64, vm_gib=64, plan=memory(), tart=NO_TART), {})

    def test_the_filters_are_registered(self) -> None:
        filters = colima.FilterModule().filters()
        self.assertIs(filters["cluster_colima_tart"], colima.cluster_colima_tart)
        self.assertIs(filters["cluster_colima_budget"], colima.cluster_colima_budget)


class ColimaMemoryFilterTest(unittest.TestCase):
    def test_the_derived_memory_is_the_host_less_what_its_other_workloads_and_its_os_need(self) -> None:
        plan = memory(reserved=6, host_reserve=2)
        self.assertEqual((plan["memory_gib"], plan["source"], plan["clamped"]), (24, "derived", False))

    def test_changing_the_reserved_memory_changes_the_derived_cap(self) -> None:
        self.assertEqual([memory(reserved=reserved)["memory_gib"] for reserved in (4, 10, "12.5")], [26, 20, 17])

    def test_a_part_of_a_gib_left_over_is_kept_by_the_host(self) -> None:
        # 32 - 6.5 - 2 = 23.5 GiB available: the VM gets the whole GiB below it, never more than the host can spare.
        self.assertEqual(memory(reserved="6.5")["memory_gib"], 23)

    def test_the_floor_is_the_guest_baseline_and_one_runner_rounded_up_to_a_whole_gib(self) -> None:
        self.assertEqual(memory(reserved=6)["floor_gib"], 11)
        self.assertEqual(memory(reserved=6, runner=8, baseline=3)["floor_gib"], 11)

    def test_a_derivation_below_the_floor_is_clamped_to_it(self) -> None:
        plan = memory(reserved=20, host_reserve=4)
        self.assertEqual((plan["memory_gib"], plan["available_gib"], plan["clamped"]), (11, 8, True))

    def test_a_memory_set_explicitly_wins_over_the_derivation(self) -> None:
        plan = memory(explicit=16, reserved=6)
        self.assertEqual((plan["memory_gib"], plan["source"], plan["clamped"]), (16, "set", False))

    def test_nothing_declared_keeps_the_profile_as_it_is(self) -> None:
        plan = memory()
        self.assertEqual((plan["memory_gib"], plan["source"]), (None, "none"))
        # Without a derivation the host's memory and the runner's limit are not needed.
        self.assertEqual(memory(runner="", host_mib="")["memory_gib"], None)

    def test_a_derivation_needs_the_runner_limit_and_the_host_memory(self) -> None:
        with self.assertRaisesRegex(colima.AnsibleFilterError, "github_runner_cluster_colima_runner_memory_limit_gib"):
            memory(reserved=6, runner="")
        with self.assertRaisesRegex(colima.AnsibleFilterError, "memtotal_mb"):
            memory(reserved=6, host_mib="")

    def test_a_reserve_that_is_not_a_number_is_refused_with_its_name(self) -> None:
        for arguments, name in (({"reserved": "six"}, "github_runner_cluster_colima_memory_reserved_gib"), ({"reserved": -1}, "github_runner_cluster_colima_memory_reserved_gib"), ({"reserved": 6, "host_reserve": "two"}, "github_runner_cluster_colima_memory_host_reserve_gib"), ({"reserved": True}, "github_runner_cluster_colima_memory_reserved_gib")):
            with self.subTest(arguments=arguments), self.assertRaisesRegex(colima.AnsibleFilterError, name):
                memory(**arguments)

    def test_the_filter_is_registered(self) -> None:
        self.assertIs(colima.FilterModule().filters()["cluster_colima_memory"], colima.cluster_colima_memory)

    def test_an_explicit_memory_within_the_budget_is_kept(self) -> None:
        # 32 - 6 - 2 = 24 GiB the host can spare: an explicit 20, or exactly 24, fits.
        for explicit in (20, 24):
            with self.subTest(explicit=explicit):
                plan = memory(explicit=explicit, reserved=6, host_reserve=2)
                self.assertEqual((plan["memory_gib"], plan["source"], plan["available_gib"]), (explicit, "set", 24))

    def test_an_explicit_memory_above_the_budget_is_refused_naming_the_figures(self) -> None:
        with self.assertRaises(colima.AnsibleFilterError) as raised:
            memory(explicit=25, reserved=6, host_reserve=2)
        message = str(raised.exception)
        for figure in ("github_runner_cluster_colima_memory_gib 25", "32 GiB", "6 GiB", "2 GiB", "24 GiB"):
            self.assertIn(figure, message)

    def test_the_budget_needs_neither_the_runner_limit_nor_the_baseline(self) -> None:
        self.assertEqual(memory(explicit=20, reserved=6, host_reserve=2, runner="", baseline="")["memory_gib"], 20)

    def test_without_a_reserve_an_explicit_memory_has_no_budget(self) -> None:
        # Larger than the host itself, and the host's memory is not even known: nothing to check it against.
        plan = memory(explicit=40, host_mib="")
        self.assertEqual((plan["memory_gib"], plan["available_gib"]), (40, None))


def lease(holder: str, renewed: str = "2026-01-01T00:00:00.000000Z", duration: int = 60, version: str = "7") -> dict[str, Any]:
    return {"rc": 0, "stdout": json.dumps({"metadata": {"name": "fleet-regrade", "namespace": "kube-system", "resourceVersion": version}, "spec": {"holderIdentity": holder, "renewTime": renewed, "leaseDurationSeconds": duration}}), "stderr": ""}


NOT_FOUND = {"rc": 1, "stdout": "", "stderr": 'Error from server (NotFound): leases.coordination.k8s.io "fleet-regrade" not found'}
# 2026-01-01T00:00:30Z as an epoch time: thirty seconds into a sixty-second Lease renewed at midnight.
DURING = 1767225630.0
AFTER = DURING + 60


class LeaseFilterTest(unittest.TestCase):
    def claim(self, read: dict[str, Any], now: float = DURING) -> dict[str, Any]:
        result: dict[str, Any] = guard.cluster_lease_claim(read, "colima-resize/node1", now, 900, "fleet-regrade", "kube-system")
        return result

    def test_no_lease_is_created(self) -> None:
        claim = self.claim(NOT_FOUND)
        self.assertEqual((claim["state"], claim["verb"]), ("absent", "create"))
        self.assertNotIn("resourceVersion", claim["manifest"]["metadata"])
        self.assertEqual(claim["manifest"]["spec"], {"holderIdentity": "colima-resize/node1", "leaseDurationSeconds": 900, "acquireTime": "2026-01-01T00:00:30.000000Z", "renewTime": "2026-01-01T00:00:30.000000Z"})
        self.assertEqual((claim["manifest"]["apiVersion"], claim["manifest"]["kind"]), ("coordination.k8s.io/v1", "Lease"))

    def test_a_free_expired_or_own_lease_is_replaced_against_the_version_read(self) -> None:
        for read, now, state in ((lease(""), DURING, "free"), (lease("node2"), AFTER, "expired"), (lease("colima-resize/node1"), DURING, "mine")):
            with self.subTest(state=state):
                claim = self.claim(read, now)
                self.assertEqual((claim["state"], claim["verb"]), (state, "replace"))
                self.assertEqual(claim["manifest"]["metadata"]["resourceVersion"], "7")
                self.assertEqual(claim["manifest"]["spec"]["holderIdentity"], "colima-resize/node1")

    def test_a_lease_another_holds_is_refused_and_names_the_holder(self) -> None:
        claim = self.claim(lease("node2"))
        self.assertEqual((claim["state"], claim["holder"], claim["verb"]), ("held", "node2", ""))

    def test_a_lease_that_cannot_be_read_says_why(self) -> None:
        claim = self.claim({"rc": 1, "stdout": "", "stderr": "The connection to the server was refused"})
        self.assertEqual(claim["state"], "unreadable")
        self.assertIn("The connection to the server was refused", claim["problem"])

    def test_the_release_clears_only_our_own_holder(self) -> None:
        release = guard.cluster_lease_release(lease("colima-resize/node1"), "colima-resize/node1")
        self.assertEqual(release["verb"], "replace")
        self.assertEqual((release["manifest"]["spec"]["holderIdentity"], release["manifest"]["metadata"]["resourceVersion"]), ("", "7"))
        self.assertEqual(guard.cluster_lease_release(lease("node2"), "colima-resize/node1")["verb"], "")
        self.assertEqual(guard.cluster_lease_release(NOT_FOUND, "colima-resize/node1")["verb"], "")

    def test_the_lease_is_the_one_fleet_regrade_takes(self) -> None:
        core = (ROLE / "files" / "regrade" / "fleet-regrade-core.sh").read_text()
        self.assertIn(f"LEASE_NAME=${{LEASE_NAME:-{DEFAULTS['github_runner_cluster_regrade_lease_name']}}}", core)
        self.assertIn(f"LEASE_NAMESPACE=${{LEASE_NAMESPACE:-{DEFAULTS['github_runner_cluster_regrade_lease_namespace']}}}", core)

    def test_the_filters_are_registered(self) -> None:
        filters = guard.FilterModule().filters()
        self.assertIs(filters["cluster_lease_claim"], guard.cluster_lease_claim)
        self.assertIs(filters["cluster_lease_release"], guard.cluster_lease_release)


# Stands in for docker and colima, one script under two names, with state in files under $STUB: vm/<profile>.json is the profile's VM (name, status, cpus, memory in bytes), mirrored to its Lima instance under $COLIMA_HOME (lima.yaml with the size, and vz.pid naming the live process $STUB_VM_PID while it runs) by every write, and while its status is not Running the Docker daemon of that profile does not answer and its containers do not run; containers/<container> holds what `docker ps` prints for a container (each host's node container is <host>-k3s, in the profile named for the host, as its node is); nodes.json and pods.json are what kubectl lists, etcd-<container> exists while that server's etcd reports ok, lease.json is the fleet-regrade Lease (no file: NotFound), runners holds how many polls still find a runner pod on the node, restarted-<profile> exists once the VM was started again after a stop, which is when its node's kubelet lease is renewed later than the stop, and started-<profile> holds when its node container started then (long ago until it does), and colima-start-fails makes a start fail. `colima list` and `colima status` hang. Every call is appended to calls.log as "<DOCKER_CONTEXT or -> <tool> <arguments>".
STUB = """#!{python}
import json, os, sys
from datetime import datetime, timezone
sys.path.insert(0, "{tests}")
import docker_context_store
stub = os.environ["STUB"]
tool = os.path.basename(sys.argv[0])
args = sys.argv[1:]
def path(*parts):
    return os.path.join(stub, *parts)
def read(*parts):
    return open(path(*parts)).read() if os.path.exists(path(*parts)) else None
def write(text, *parts):
    os.makedirs(os.path.dirname(path(*parts)), exist_ok=True)
    open(path(*parts), "w").write(text)
def die(message, code=1):
    sys.stderr.write(message + "\\n")
    sys.exit(code)
with open(path("calls.log"), "a") as log:
    log.write(os.environ.get("DOCKER_CONTEXT", "-") + " " + tool + " " + " ".join(args) + "\\n")
def vm(profile):
    return json.loads(read("vm", profile + ".json"))
def save(state):
    write(json.dumps(state), "vm", state["name"] + ".json")
    mirror(state, os.environ["COLIMA_HOME"], os.environ["STUB_VM_PID"])
{mirror}
def running(profile):
    return vm(profile)["status"] == "Running"
if tool == "colima" and args[0] in ("list", "status"):
    import time
    time.sleep(30)
    die("colima: the host agent did not answer")
if tool == "colima":
    profile = args[args.index("--profile") + 1]
    state = vm(profile)
    if args[0] == "stop":
        docker_context_store.colima("stop", "colima-" + profile)
        write(read("watchdog", "state", "stopped-until") or "none", "hold-at-stop")
        state["status"] = "Stopped"
        save(state)
    elif args[0] == "start":
        write(read("watchdog", "state", "stopped-until") or "none", "hold-at-start")
        if read("colima-start-fails") is not None:
            die("colima: the VM did not start")
        if "--activate=false" not in args:
            die("colima start without --activate=false would change the host's Docker context")
        if "--memory" in args:
            state["memory"] = int(args[args.index("--memory") + 1]) * 1024 ** 3
        if "--cpus" in args:
            state["cpus"] = int(args[args.index("--cpus") + 1])
        if "--mount" in args:
            state["mounts"] = [value for flag, value in zip(args, args[1:]) if flag == "--mount"]
        docker_context_store.colima("start", "colima-" + profile)
        state["status"] = "Running"
        save(state)
        write("", "restarted-" + profile)
        write(datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f000Z"), "started-" + profile)
    else:
        die("unexpected colima call: " + " ".join(args))
    sys.exit(0)
command = args[0]
if args[:3] == ["ps", "--filter", "label=com.docker.compose.service"]:
    # Every container of a Compose service that runs, with its service: the profile's node, and the ones in the file services-<profile>.
    profile = os.environ["DOCKER_CONTEXT"].removeprefix("colima-")
    print((profile + "-k3s k3s" if read("containers", profile + "-k3s") == "running" else "") + "\\n" + (read("services-" + profile) or ""))
    sys.exit(0)
if args[:2] == ["volume", "ls"]:
    print("disk")
    sys.exit(0)
if args[:2] == ["volume", "inspect"]:
    device = read("device-" + os.environ["DOCKER_CONTEXT"].removeprefix("colima-"))
    print("true " + device if device else "")
    sys.exit(0)
if args[:3] == ["ps", "--all", "--quiet"]:
    # The containers with bind mounts, one id for all of them: the file binds of the profile the context names.
    print("bound")
    sys.exit(0)
if command == "inspect" and args[-1] == "bound":
    print(read("binds-" + os.environ["DOCKER_CONTEXT"].removeprefix("colima-")) or "")
    sys.exit(0)
if command == "ps":
    container = args[args.index("--filter") + 1].removeprefix("name=^/").removesuffix("$")
    if not running(container.removesuffix("-k3s")):
        die("Cannot connect to the Docker daemon")
    print(read("containers", container) or "", end="")
    sys.exit(0)
if command == "inspect":
    if not running(args[-1].removesuffix("-k3s")):
        die("Cannot connect to the Docker daemon")
    print((read("started-" + args[-1].removesuffix("-k3s")) or "2000-01-01T00:00:00.000000000Z") + " 0")
    sys.exit(0)
if command != "exec":
    die("unexpected docker call: " + " ".join(args))
rest = args[1:]
interactive = rest[0] == "--interactive"
if interactive:
    rest = rest[1:]
container, kubectl = rest[0], rest[1:]
if not running(container.removesuffix("-k3s")):
    die("Cannot connect to the Docker daemon")
if (read("containers", container) or "") != "running":
    die("Error response from daemon: container " + container + " is not running")
if kubectl[0] != "kubectl":
    die("unexpected docker exec: " + " ".join(rest))
verb, words = kubectl[1], kubectl[2:]
if verb in ("cordon", "uncordon", "drain"):
    pass
elif verb in ("create", "replace"):
    if not interactive:
        die("kubectl " + verb + " -f - needs docker exec --interactive to read the manifest")
    manifest = json.loads(sys.stdin.read())
    current = read("lease.json")
    if verb == "create" and current is not None:
        die('Error from server (AlreadyExists): leases.coordination.k8s.io "fleet-regrade" already exists')
    if verb == "replace":
        if current is None:
            die("Error from server (NotFound)")
        if json.loads(current)["metadata"]["resourceVersion"] != manifest["metadata"].get("resourceVersion"):
            die("Error from server (Conflict): the object has been modified")
    version = int(json.loads(current)["metadata"]["resourceVersion"]) + 1 if current else 1
    manifest["metadata"]["resourceVersion"] = str(version)
    write(json.dumps(manifest), "lease.json")
elif verb == "get" and words[0] == "nodes":
    print(read("nodes.json"))
elif verb == "get" and words[0] == "node":
    print("True," + ("True" if container.removesuffix("-k3s") in json.loads(read("servers")) else ""), end="")
elif verb == "get" and "--raw" in words:
    etcd = read("etcd-" + container)
    if etcd is None:
        die("etcd failed: reason withheld")
    print(etcd, end="")
elif verb == "get" and words[0] == "lease" and words[1] == "fleet-regrade":
    current = read("lease.json")
    if current is None:
        die('Error from server (NotFound): leases.coordination.k8s.io "fleet-regrade" not found')
    print(current)
elif verb == "get" and words[0] == "lease":
    node = words[words.index("kube-node-lease") + 1]
    print("2999-01-01T00:00:00.000000Z" if read("restarted-" + node) is not None else "2000-01-01T00:00:00.000000Z", end="")
elif verb == "get" and words[0] == "pods" and "--selector" in words:
    left = int(read("runners") or 0)
    if left > 0:
        write(str(left - 1), "runners")
        print("pod/runner-1")
elif verb == "get" and words[0] == "pods":
    print(read("pods.json"))
else:
    die("unexpected kubectl call: " + " ".join(kubectl))
"""

# The calls that change something: a node's schedulability, the Lease, or a VM.
MUTATING = re.compile(r"\S+ (docker exec (--interactive )?\S+ kubectl (cordon|uncordon|drain|create|replace)|colima (stop|start))\b")


def node(name: str, ready: bool = True) -> dict[str, Any]:
    labels = {"node-role.kubernetes.io/control-plane": "true", "node-role.kubernetes.io/etcd": "true"} if name.startswith("server") else {}
    return {"metadata": {"name": name, "labels": labels}, "status": {"conditions": [{"type": "Ready", "status": "True" if ready else "Unknown"}]}}


def failed_task(stdout: str) -> str | None:
    """The name of the task whose header last precedes a "fatal:" line in ansible-playbook's output, or None when nothing failed."""
    task = None
    for line in stdout.splitlines():
        header = re.match(r"TASK \[(?:[^:\]]+ : )?(.*)\] \*+$", line)
        if header:
            task = header.group(1)
        elif line.startswith("fatal: "):
            return task
    return None


@unittest.skipIf(shutil.which(ANSIBLE_PLAYBOOK) is None, "ansible-playbook is not installed")
class ColimaSizeRoleTest(unittest.TestCase):
    SERVERS = ("server1", "server2", "server3")

    def setUp(self) -> None:
        self.work = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.work)
        self.stub = self.work / "stub"
        self.bin = self.work / "bin"
        self.stub.mkdir()
        self.colima_home = self.work / "colima"
        self.bin.mkdir()
        for tool in ("docker", "colima"):
            (self.bin / tool).write_text(STUB.replace("{mirror}", MIRROR).replace("{python}", sys.executable).replace("{tests}", str(Path(__file__).resolve().parent)))
            (self.bin / tool).chmod(0o755)
        # The user's Docker CLI configuration, which `colima stop` and `colima start` change as docker_context_store.py describes.
        self.docker_config = self.work / "docker-config"
        write_contexts(self.docker_config, "colima-server1", "colima-server1", "desktop-linux")
        self.write("servers", json.dumps(self.SERVERS))
        for host in (*self.SERVERS, "agent1"):
            self.vm(host)
            self.write(f"containers/{host}-k3s", "running")
        for server in self.SERVERS:
            self.write(f"etcd-{server}-k3s", "ok")
        self.nodes()
        self.write("pods.json", json.dumps({"items": []}))

    def write(self, name: str, text: str) -> None:
        path = self.stub / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def vm(self, profile: str, cpus: int = 2, memory_gib: int = 4, status: str = "Running") -> None:
        record = listing(profile, cpus, memory_gib, status).strip()
        self.write(f"vm/{profile}.json", record)
        mirror(json.loads(record), str(self.colima_home), str(os.getpid()))

    def size(self, profile: str) -> tuple[int, int, str]:
        state = json.loads((self.stub / "vm" / f"{profile}.json").read_text())
        return state["cpus"], state["memory"] // GIB, state["status"]

    def nodes(self, *not_ready: str) -> None:
        self.write("nodes.json", json.dumps({"items": [node(name, name not in not_ready) for name in (*self.SERVERS, "agent1")]}))

    def run_role(self, *extra: str, limit: str | None = None, **variables: Any) -> subprocess.CompletedProcess[str]:
        topology = {"servers": list(self.SERVERS), "hosts": {name: {"role": "server" if name in self.SERVERS else "agent", "bootstrap": name == self.SERVERS[0], "node_name": name, "native": False} for name in (*self.SERVERS, "agent1")}}
        hosts = {
            name: {
                "github_runner_cluster_effective_node_role": "server" if name in self.SERVERS else "agent",
                "github_runner_cluster_docker_role": "server" if name in self.SERVERS else "agent",
                "github_runner_cluster_effective_node_name": name,
                "github_runner_cluster_container_name": f"{name}-k3s",
                "github_runner_cluster_agent_container_name": f"{name}-k3s",
                "github_runner_cluster_docker_context": f"colima-{name}",
                "github_runner_cluster_docker_cli_environment": {"DOCKER_CONTEXT": f"colima-{name}"},
                "github_runner_cluster_effective_runtime": {"kind": "colima", "colima_profile": name},
                "github_runner_cluster_runtime_environment": {"DOCKER_CONTEXT": f"colima-{name}", "PATH": f"{self.bin}{os.pathsep}/usr/bin{os.pathsep}/bin", "COLIMA_HOME": str(self.colima_home)},
                "github_runner_cluster_runtime_colima_home": str(self.colima_home),
                "runtime_home": str(self.work),
                "github_runner_cluster_runtime_start_dir": str(self.work / "colima-start"),
                "github_runner_cluster_runtime_watchdog_dir": str(self.stub / "watchdog"),
            }
            for name in (*self.SERVERS, "agent1")
        }
        inventory = self.work / "inventory.yml"
        inventory.write_text(yaml.safe_dump({"all": {"vars": {"github_runner_cluster_topology": topology, "github_runner_cluster_native_ready_timeout": 20, "github_runner_cluster_native_runner_wait_timeout": 20}, "hosts": hosts}}))
        # As extra variables, which win over the inventory's, so a test can override what each host sets.
        extra_file = self.work / "extra.json"
        extra_file.write_text(json.dumps(variables))
        env = {
            **os.environ,
            "PATH": f"{self.bin}{os.pathsep}{os.environ['PATH']}",
            "STUB": str(self.stub),
            "COLIMA_HOME": str(self.colima_home),
            # The VM's process while a profile runs: this test's own, which lives as long as the test does.
            "STUB_VM_PID": str(os.getpid()),
            "DOCKER_CONFIG": str(self.docker_config),
            "COLIMA_BRIDGE_PID_DIR": str(self.work / "bridge-pids"),
            "ANSIBLE_COLLECTIONS_PATH": str(ROOT / "playbooks" / "collections"),
            "ANSIBLE_LOCALHOST_WARNING": "false",
            "ANSIBLE_INVENTORY_UNPARSED_WARNING": "false",
            "ANSIBLE_RETRY_FILES_ENABLED": "false",
        }
        command = [ANSIBLE_PLAYBOOK, "-i", str(inventory), str(RUN), "-e", f"@{extra_file}", *(["--limit", limit] if limit else []), *extra]
        return subprocess.run(command, capture_output=True, text=True, check=False, env=env, cwd=self.work, timeout=600)

    def calls(self) -> list[str]:
        log = self.stub / "calls.log"
        return log.read_text().splitlines() if log.exists() else []

    def mutating(self) -> list[str]:
        """The calls that changed something, without the Docker context and with the kubectl container and the colima arguments that only repeat the profile shortened."""
        return [re.sub(r"^\S+ ", "", call).replace("docker exec --interactive ", "").replace("docker exec ", "") for call in self.calls() if MUTATING.match(call)]

    def lease(self) -> dict[str, Any]:
        return json.loads((self.stub / "lease.json").read_text())

    def delete_lease(self) -> None:
        """Delete the Lease by hand, as after a run that could not give it back: a server whose VM did not start has no API to give it back through, and no later run takes it for its own."""
        (self.stub / "lease.json").unlink(missing_ok=True)

    def recap(self, result: subprocess.CompletedProcess[str], host: str) -> dict[str, int]:
        match = re.search(rf"{host}\s+: ok=(\d+)\s+changed=(\d+)\s+unreachable=(\d+)\s+failed=(\d+)", result.stdout)
        assert match is not None, result.stdout + result.stderr
        return dict(zip(("ok", "changed", "unreachable", "failed"), map(int, match.groups())))

    def test_nothing_set_reads_and_changes_nothing(self) -> None:
        result = self.run_role()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.calls(), [])

    def test_a_profile_of_the_size_set_is_left_running_and_only_read(self) -> None:
        result = self.run_role(limit="server1", github_runner_cluster_colima_memory_gib=4, github_runner_cluster_colima_cpus=2)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.mutating(), [])
        # The size is read from the instance files, so nothing is called at all.
        self.assertEqual(self.calls(), [])
        self.assertEqual(self.recap(result, "server1")["changed"], 0)

    def test_a_server_is_drained_resized_through_colima_and_uncordoned_holding_the_lease(self) -> None:
        self.write("runners", "2")
        result = self.run_role(limit="server1", github_runner_cluster_colima_memory_gib=8, github_runner_cluster_colima_cpus=4)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(
            self.mutating(),
            [
                "server1-k3s kubectl create -f -",
                "server1-k3s kubectl cordon server1",
                "server1-k3s kubectl drain server1 --ignore-daemonsets --delete-emptydir-data --timeout=20s",
                "colima stop --profile server1",
                "colima start --profile server1 --activate=false --memory 8 --cpus 4",
                "server1-k3s kubectl uncordon server1",
                "server1-k3s kubectl replace -f -",
            ],
        )
        self.assertEqual(self.size("server1"), (4, 8, "Running"))
        # The runner pods are waited for after the cordon and before the drain, until none is left.
        calls = self.calls()
        polls = [index for index, call in enumerate(calls) if "--selector actions-ephemeral-runner=True" in call]
        self.assertEqual(len(polls), 3)
        self.assertLess(next(index for index, call in enumerate(calls) if " cordon " in call), polls[0])
        self.assertLess(polls[-1], next(index for index, call in enumerate(calls) if " drain " in call))
        # The node came back Ready and an etcd voter on a heartbeat later than the stop before it was uncordoned.
        ready = next(index for index, call in enumerate(calls) if "EtcdIsVoter" in call)
        self.assertLess(next(index for index, call in enumerate(calls) if "colima start" in call), ready)
        self.assertLess(ready, next(index for index, call in enumerate(calls) if " uncordon " in call))
        # The Lease was the fleet-regrade one, given back with nobody holding it.
        self.assertEqual((self.lease()["metadata"]["name"], self.lease()["metadata"]["namespace"]), ("fleet-regrade", "kube-system"))
        self.assertEqual(self.lease()["spec"]["holderIdentity"], "")

    def test_the_users_current_docker_context_is_the_same_after_a_resize_and_after_one_whose_start_fails(self) -> None:
        # colima stop removes the profile's context, which makes `default` current, and a start with --activate=false leaves `default` current.
        for current in ("colima-server1", "desktop-linux"):
            for fails in (True, False):
                with self.subTest(current=current, start_fails=fails):
                    write_contexts(self.docker_config, current, "colima-server1", "desktop-linux")
                    self.delete_lease()
                    self.vm("server1")
                    flag = self.stub / "colima-start-fails"
                    flag.write_text("") if fails else flag.unlink(missing_ok=True)
                    result = self.run_role(limit="server1", github_runner_cluster_colima_memory_gib=8)
                    self.assertEqual(result.returncode != 0, fails, result.stdout + result.stderr)
                    self.assertEqual(read_contexts(self.docker_config), (current, ["colima-server1", "desktop-linux"]))

    def test_the_watchdog_is_told_of_the_stop_until_the_resize_is_over_also_when_the_start_fails(self) -> None:
        for fails in (True, False):
            with self.subTest(start_fails=fails):
                self.delete_lease()
                self.vm("server1")
                flag = self.stub / "colima-start-fails"
                flag.write_text("") if fails else flag.unlink(missing_ok=True)
                before = int(datetime.now(timezone.utc).timestamp())
                result = self.run_role(limit="server1", github_runner_cluster_colima_memory_gib=8)
                self.assertEqual(result.returncode != 0, fails, result.stdout + result.stderr)
                for moment in ("hold-at-stop", "hold-at-start"):
                    # Long enough for the stop and the start, each bounded by the fixture's 20 seconds.
                    self.assertGreaterEqual(int((self.stub / moment).read_text()), before + 40, moment)
                self.assertFalse((self.stub / "watchdog" / "state" / "stopped-until").exists())

    def test_the_cluster_is_checked_before_the_cordon_and_again_before_the_stop(self) -> None:
        self.run_role(limit="server1", github_runner_cluster_colima_memory_gib=8)
        calls = self.calls()
        # Each check reads the cluster through every server of the inventory; this server's own container is read first.
        reads = [index for index, call in enumerate(calls) if "exec server1-k3s kubectl get nodes" in call]
        etcd = [index for index, call in enumerate(calls) if "/readyz/etcd" in call]
        cordon = next(index for index, call in enumerate(calls) if " cordon " in call)
        stop = next(index for index, call in enumerate(calls) if "colima stop" in call)
        self.assertEqual(len(reads), 2)
        self.assertLess(reads[0], cordon)
        self.assertLess(cordon, reads[1])
        self.assertLess(reads[1], stop)
        self.assertEqual(sorted({re.search(r"exec (\S+)", calls[index]).group(1) for index in etcd}), ["server2-k3s", "server3-k3s"])

    def test_a_second_run_changes_nothing(self) -> None:
        self.run_role(limit="server1", github_runner_cluster_colima_memory_gib=8, github_runner_cluster_colima_cpus=4)
        before = len(self.mutating())
        result = self.run_role(limit="server1", github_runner_cluster_colima_memory_gib=8, github_runner_cluster_colima_cpus=4)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.mutating()[before:], [])
        self.assertEqual(self.recap(result, "server1")["changed"], 0)

    def test_a_held_lease_refuses_before_anything_changes(self) -> None:
        self.write("lease.json", json.dumps({"metadata": {"name": "fleet-regrade", "namespace": "kube-system", "resourceVersion": "3"}, "spec": {"holderIdentity": "server2", "renewTime": "2999-01-01T00:00:00.000000Z", "leaseDurationSeconds": 900}}))
        result = self.run_role(limit="server1", github_runner_cluster_colima_memory_gib=8)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("the fleet-regrade Lease is held by server2", result.stdout)
        self.assertEqual(self.mutating(), [])
        self.assertEqual(self.size("server1"), (2, 4, "Running"))
        self.assertEqual(self.lease()["spec"]["holderIdentity"], "server2")

    def test_a_lease_another_run_of_the_same_resize_holds_is_refused(self) -> None:
        # Each run holds it as its own, so a second run against this host cannot give it back while the first still has the VM down.
        holder = "colima-resize/server1/anotherrunsownsuffix"
        self.write("lease.json", json.dumps({"metadata": {"name": "fleet-regrade", "namespace": "kube-system", "resourceVersion": "3"}, "spec": {"holderIdentity": holder, "renewTime": "2999-01-01T00:00:00.000000Z", "leaseDurationSeconds": 900}}))
        result = self.run_role(limit="server1", github_runner_cluster_colima_memory_gib=8)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(f"the fleet-regrade Lease is held by {holder}", result.stdout)
        self.assertEqual(self.mutating(), [])
        self.assertEqual(self.lease()["spec"]["holderIdentity"], holder)

    def test_another_server_that_is_not_ready_refuses_before_anything_changes(self) -> None:
        self.nodes("server3")
        result = self.run_role(limit="server1", github_runner_cluster_colima_memory_gib=8)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Not resizing the Colima VM of server1", result.stdout)
        self.assertIn("server3 (not Ready)", result.stdout)
        self.assertEqual(self.mutating(), [])

    def test_another_server_whose_etcd_is_unhealthy_refuses_before_anything_changes(self) -> None:
        (self.stub / "etcd-server2-k3s").unlink()
        result = self.run_role(limit="server1", github_runner_cluster_colima_memory_gib=8)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("server2 (etcd not reported healthy)", result.stdout)
        self.assertEqual(self.mutating(), [])

    def test_another_server_whose_k3s_has_only_just_started_refuses_before_anything_changes(self) -> None:
        # Ready and a healthy etcd lag a restart, so a server that restarted a minute ago passes both. The age printed depends on how long the run takes to reach the check, so only its form is matched.
        self.write("started-server3", (datetime.now(timezone.utc) - timedelta(seconds=60)).strftime("%Y-%m-%dT%H:%M:%S.%f000Z"))
        result = self.run_role(limit="server1", github_runner_cluster_colima_memory_gib=8)
        self.assertNotEqual(result.returncode, 0)
        text = " ".join(result.stdout.split())
        self.assertIn("Not resizing the Colima VM of server1", text)
        self.assertRegex(text, r"server server3's k3s last started at \S+, \d+m\d+s before this check, within the stability window of 15m0s \(0 restarts recorded on its host\)")
        self.assertEqual(self.mutating(), [])

    def test_check_mode_reports_the_resize_and_changes_nothing(self) -> None:
        result = self.run_role("--check", limit="server1", github_runner_cluster_colima_memory_gib=8, github_runner_cluster_colima_cpus=4)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Would resize the Colima VM of server1 (memory from 4 GiB to 8 GiB, CPUs from 2 to 4)", result.stdout)
        self.assertEqual(self.mutating(), [])
        self.assertFalse((self.stub / "lease.json").exists())
        self.assertGreater(self.recap(result, "server1")["changed"], 0)

    def test_check_mode_still_refuses_what_a_real_run_would_refuse(self) -> None:
        self.nodes("server2")
        result = self.run_role("--check", limit="server1", github_runner_cluster_colima_memory_gib=8)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("server2 (not Ready)", result.stdout)

    def test_a_value_that_is_not_a_whole_number_fails_before_anything_is_read(self) -> None:
        result = self.run_role(limit="server1", github_runner_cluster_colima_memory_gib="7.5")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("github_runner_cluster_colima_memory_gib must be a positive whole number", result.stdout)
        self.assertEqual(self.calls(), [])

    def test_a_host_whose_runtime_is_not_colima_is_left_alone(self) -> None:
        # The sizes and the reserve are typically set for a whole group, which can hold Docker Desktop and Linux hosts as well.
        for variables in ({"github_runner_cluster_effective_runtime": {"kind": "docker_desktop", "colima_profile": ""}}, {"runtime_system": "Linux"}):
            with self.subTest(variables=variables):
                (self.stub / "calls.log").unlink(missing_ok=True)
                result = self.run_role(limit="server1", github_runner_cluster_colima_cpus=4, github_runner_cluster_colima_memory_reserved_gib=6, **variables)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertEqual(self.calls(), [])
                self.assertEqual(self.recap(result, "server1")["changed"], 0)
                # Said under -v, so a size set for the wrong host is visible rather than silently skipped.
                verbose = self.run_role("-v", limit="server1", github_runner_cluster_colima_cpus=4, github_runner_cluster_colima_memory_reserved_gib=6, **variables)
                self.assertIn("not a Colima profile, so its VM sizes are not applied (cpus 4, memory reserved 6 GiB)", verbose.stdout)

    def test_the_memory_derived_from_the_host_is_what_colima_starts_with(self) -> None:
        result = self.run_role(limit="agent1", runtime_memtotal_mb=HOST_MIB, github_runner_cluster_colima_memory_reserved_gib=6, github_runner_cluster_colima_memory_host_reserve_gib=2, github_runner_cluster_colima_runner_memory_limit_gib=7)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("colima start --profile agent1 --activate=false --memory 24", self.mutating())
        # The warning task runs only for a clamp; its header is printed whether or not it runs, so its message is what is looked for.
        self.assertNotIn("GiB is below the node floor of", result.stdout)

    def test_a_larger_reserve_gives_a_smaller_vm(self) -> None:
        result = self.run_role(limit="agent1", runtime_memtotal_mb=HOST_MIB, github_runner_cluster_colima_memory_reserved_gib=12, github_runner_cluster_colima_memory_host_reserve_gib=2, github_runner_cluster_colima_runner_memory_limit_gib=7)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("colima start --profile agent1 --activate=false --memory 18", self.mutating())

    def test_a_derivation_below_the_floor_starts_at_the_floor_and_warns(self) -> None:
        result = self.run_role(limit="agent1", runtime_memtotal_mb=HOST_MIB, github_runner_cluster_colima_memory_reserved_gib=24, github_runner_cluster_colima_memory_host_reserve_gib=2, github_runner_cluster_colima_runner_memory_limit_gib=7)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("colima start --profile agent1 --activate=false --memory 11", self.mutating())
        self.assertIn("6 GiB is below the node floor of 11 GiB", result.stdout)

    def test_an_explicit_memory_above_the_budget_fails_before_anything_is_read_from_the_vm(self) -> None:
        result = self.run_role(limit="agent1", runtime_memtotal_mb=HOST_MIB, github_runner_cluster_colima_memory_gib=25, github_runner_cluster_colima_memory_reserved_gib=6, github_runner_cluster_colima_memory_host_reserve_gib=2)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("is more than the 24 GiB this host can spare", result.stdout)
        self.assertEqual(self.calls(), [])

    def test_an_explicit_memory_within_the_budget_is_what_colima_starts_with(self) -> None:
        result = self.run_role(limit="agent1", runtime_memtotal_mb=HOST_MIB, github_runner_cluster_colima_memory_gib=24, github_runner_cluster_colima_memory_reserved_gib=6, github_runner_cluster_colima_memory_host_reserve_gib=2)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("colima start --profile agent1 --activate=false --memory 24", self.mutating())

    def test_an_explicit_memory_wins_over_the_reserve(self) -> None:
        result = self.run_role(limit="agent1", runtime_memtotal_mb=HOST_MIB, github_runner_cluster_colima_memory_gib=9, github_runner_cluster_colima_memory_reserved_gib=6, github_runner_cluster_colima_runner_memory_limit_gib=7)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("colima start --profile agent1 --activate=false --memory 9", self.mutating())

    def test_a_vm_beside_a_tart_runner_that_does_not_fit_fails_before_anything_changes(self) -> None:
        # A 10-CPU host whose node VM keeps the profile's 6 CPUs beside one 8-CPU Tart slot: refused, naming both, with nothing stopped or cordoned.
        self.vm("agent1", cpus=6, memory_gib=12)
        result = self.run_role(limit="agent1", runtime_memtotal_mb=HOST_MIB, runtime_vcpus=10, github_runner_macos_tart_runner_enabled=True, github_runner_macos_tart_runner_cpu=8, github_runner_cluster_colima_memory_host_reserve_gib=8)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("its 6 CPUs (as the profile has them) and the Tart runner's 8", result.stdout)
        self.assertEqual(self.mutating(), [])

    def test_a_vm_sized_to_fit_beside_a_tart_runner_is_resized_to_it(self) -> None:
        # The Tart role's own defaults stand for what the host does not set: one slot of 4 CPUs and 8 GiB.
        self.vm("agent1", cpus=6, memory_gib=12)
        result = self.run_role(limit="agent1", runtime_memtotal_mb=HOST_MIB, runtime_vcpus=10, github_runner_macos_tart_runner_enabled=True, github_runner_cluster_colima_cpus=6, github_runner_cluster_colima_memory_reserved_gib=2, github_runner_cluster_colima_memory_host_reserve_gib=8, github_runner_cluster_colima_runner_memory_limit_gib=7)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("colima start --profile agent1 --activate=false --memory 14 --cpus 6", self.mutating())

    def test_an_agent_is_drained_through_a_server_and_waits_for_ready_without_a_vote(self) -> None:
        result = self.run_role(limit="agent1", github_runner_cluster_colima_cpus=4)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(
            self.mutating(),
            [
                "server1-k3s kubectl create -f -",
                "server1-k3s kubectl cordon agent1",
                "server1-k3s kubectl drain agent1 --ignore-daemonsets --delete-emptydir-data --timeout=20s",
                "colima stop --profile agent1",
                "colima start --profile agent1 --activate=false --cpus 4",
                "server1-k3s kubectl uncordon agent1",
                "server1-k3s kubectl replace -f -",
            ],
        )
        # An agent holds no etcd member, so no server's etcd decides whether it may restart.
        self.assertEqual([call for call in self.calls() if "/readyz/etcd" in call], [])

    def test_a_node_container_that_is_not_running_is_resized_without_the_cluster(self) -> None:
        self.write("containers/server1-k3s", "exited")
        result = self.run_role(limit="server1", github_runner_cluster_colima_memory_gib=8)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.mutating(), ["colima stop --profile server1", "colima start --profile server1 --activate=false --memory 8"])
        self.assertEqual([call for call in self.calls() if " kubectl " in call], [])

    def test_several_hosts_are_resized_one_at_a_time(self) -> None:
        # Every turn after the first server's finds a server whose container started moments ago: the one an earlier turn restarted and waited for, which counts as settled.
        result = self.run_role(github_runner_cluster_colima_memory_gib=8)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        steps = [call for call in self.mutating() if re.search(r"(cordon|colima (stop|start))", call)]
        hosts = [re.search(r"(server\d|agent\d)\s*(--|$)", step).group(1) for step in steps]
        # Each host's cordon, stop, start and uncordon come together, before the next host's cordon.
        self.assertEqual(len(hosts), 16)
        for turn in range(4):
            self.assertEqual(len(set(hosts[turn * 4 : turn * 4 + 4])), 1, steps)
        self.assertEqual(len(set(hosts)), 4)
        for host in (*self.SERVERS, "agent1"):
            self.assertEqual(self.size(host), (2, 8, "Running"))

    def test_a_server_whose_start_fails_keeps_the_lease_and_says_how_to_delete_it(self) -> None:
        self.write("colima-start-fails", "")
        result = self.run_role(limit="server1", github_runner_cluster_colima_memory_gib=8)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("kubectl --namespace kube-system delete lease fleet-regrade", " ".join(result.stdout.split()))
        self.assertRegex(self.lease()["spec"]["holderIdentity"], r"^colima-resize/server1/[a-z0-9]{20}$")

    def test_a_start_that_fails_names_the_vm_and_gives_the_lease_back(self) -> None:
        self.write("colima-start-fails", "")
        result = self.run_role(limit="agent1", github_runner_cluster_colima_memory_gib=8)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("The Colima VM of agent1 was stopped to resize it", result.stdout)
        self.assertEqual(self.mutating()[-1], "server1-k3s kubectl replace -f -")
        self.assertEqual(self.lease()["spec"]["holderIdentity"], "")


    # The folders the VM shares with the host.

    def share_the_home(self, profile: str = "server1") -> None:
        record = json.loads((self.stub / "vm" / f"{profile}.json").read_text()) | {"mounts": [f"{self.work}:w"]}
        self.write(f"vm/{profile}.json", json.dumps(record))
        mirror(record, str(self.colima_home), str(os.getpid()))

    def shared(self, profile: str = "server1") -> list[str] | None:
        return json.loads((self.stub / "vm" / f"{profile}.json").read_text()).get("mounts")

    def test_a_running_vm_that_shares_the_home_is_reported_and_left_running(self) -> None:
        self.share_the_home()
        result = self.run_role(limit="server1")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("github_runner_cluster_colima_mounts_apply", result.stdout)
        self.assertEqual((self.mutating(), self.recap(result, "server1")["changed"]), ([], 0))

    def test_asked_for_the_change_goes_through_the_turn_and_a_second_run_changes_nothing(self) -> None:
        others = ["server2", "server3", "agent1"]
        for host in ("server1", *others):
            self.share_the_home(host)
        project = self.work / "project"
        project.mkdir()
        self.write("binds-server1", f"true {self.work}/.github-runner/kubeconfig\ntrue {project}/data\n")
        settings: dict[str, Any] = {"github_runner_cluster_colima_mounts_apply": True, "github_runner_cluster_colima_extra_mounts": [{"path": str(project), "writable": True}]}
        result = self.run_role(limit="server1", **settings)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.shared(), [f"{self.work}/.github-runner:w", f"{project}:w"])
        # The way back, saved before the stop: the Colima home, then the folders as colima start --mount takes them.
        self.assertEqual((self.work / "colima-start" / "previous-mounts-server1").read_text(), f"{DEFAULTS['github_runner_cluster_runtime_path']}\n{self.colima_home}\n{self.work}:w\n")
        calls = self.mutating()
        self.assertEqual(calls[:3], ["server1-k3s kubectl create -f -", "server1-k3s kubectl cordon server1", "server1-k3s kubectl drain server1 --ignore-daemonsets --delete-emptydir-data --timeout=20s"])
        self.assertIn("colima stop --profile server1", calls)
        # A run limited to one host changes no other, though the others share the home too.
        self.assertEqual([(self.shared(other), self.size(other)) for other in others], [([f"{self.work}:w"], (2, 4, "Running"))] * len(others))
        self.assertEqual([call for call in self.calls() if MUTATING.match(call) and any(other in call for other in others)], [])
        self.assertEqual(self.run_role(limit="server1", **settings).returncode, 0)
        self.assertEqual(self.mutating(), calls)

    def test_a_container_that_would_lose_its_folder_refuses_before_anything_changes(self) -> None:
        self.share_the_home()
        self.write("binds-server1", f"true {self.work}/project/data\n")
        for extra in ([], ["--check"]):
            with self.subTest(extra=extra):
                result = self.run_role(*extra, limit="server1", github_runner_cluster_colima_mounts_apply=True)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(f"{self.work}/project/data", result.stdout)
                self.assertEqual(self.mutating(), [])

    def test_a_volume_whose_device_is_a_folder_of_the_host_counts_too(self) -> None:
        self.share_the_home()
        self.write("device-server1", f"{self.work}/project/disk\n")
        result = self.run_role(limit="server1", github_runner_cluster_colima_mounts_apply=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(f"{self.work}/project/disk", result.stdout)
        self.assertEqual(self.mutating(), [])

    def test_a_file_named_as_a_folder_refuses_before_anything_changes(self) -> None:
        self.share_the_home()
        (self.work / "a-file").touch()
        result = self.run_role(limit="server1", github_runner_cluster_colima_mounts_apply=True, github_runner_cluster_colima_extra_mounts=[{"path": str(self.work / "a-file")}])
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("a-file", result.stdout)
        self.assertEqual(self.mutating(), [])

    def test_a_bind_of_the_operators_compose_file_refuses_before_anything_changes(self) -> None:
        self.share_the_home()
        override = self.work / "override.yml"
        override.write_text("services: {k3s: {volumes: ['~/project/new:/new']}}\n")
        result = self.run_role(limit="server1", github_runner_cluster_colima_mounts_apply=True, github_runner_cluster_compose_files=[str(override)])
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(f"{self.work}/project/new", result.stdout)
        self.assertEqual(self.mutating(), [])

    def test_another_node_in_the_same_vm_refuses_any_restart_of_it(self) -> None:
        # The quorum guard counts this host's node only, and stopping the VM takes every one in it.
        self.write("services-server1", "other-agent k3s-agent\nproject-db db\n")
        result = self.run_role(limit="server1", github_runner_cluster_colima_memory_gib=8)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("other-agent", result.stdout)
        self.assertNotIn("project-db", result.stdout)
        self.assertEqual(self.mutating(), [])

    def test_a_resize_carries_the_shared_folders_since_it_restarts_the_vm_anyway(self) -> None:
        self.share_the_home()
        result = self.run_role(limit="server1", github_runner_cluster_colima_memory_gib=8)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual((self.size("server1")[1], self.shared()), (8, [f"{self.work}/.github-runner:w"]))

    def test_check_mode_reports_the_folders_and_changes_nothing(self) -> None:
        self.share_the_home()
        result = self.run_role("--check", limit="server1", github_runner_cluster_colima_mounts_apply=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("shared folders from", result.stdout)
        self.assertEqual(self.mutating(), [])


class StaticTest(unittest.TestCase):
    def test_the_host_hardware_is_gathered_whenever_a_reserve_is_set_or_a_tart_runner_shares_the_host(self) -> None:
        # Whether the memory is set or derived: a set memory is checked against the budget, which needs the host's memory too, and a Tart runner's CPUs are checked against the host's. The role tests stand the facts in, so this reads the condition itself.
        tasks = yaml.safe_load((ROOT / "roles" / "github_runner_cluster" / "tasks" / "colima_size.yml").read_text())
        [gather] = [task for task in tasks if "ansible.builtin.setup" in task]
        self.assertEqual(gather["ansible.builtin.setup"]["gather_subset"], ["!all", "!min", "hardware"])
        self.assertEqual(gather["when"], ["github_runner_cluster_colima_size_applies | bool", "github_runner_cluster_colima_memory_reserved_gib | string | length > 0 or github_runner_cluster_colima_tart.present", "'memtotal_mb' not in ansible_facts or (github_runner_cluster_colima_tart.present and 'processor_vcpus' not in ansible_facts)"])

    def test_the_sizes_keep_the_profile_as_it_is_by_default(self) -> None:
        self.assertEqual((DEFAULTS["github_runner_cluster_colima_memory_gib"], DEFAULTS["github_runner_cluster_colima_cpus"]), ("", ""))
        # No reserve declared, so nothing is derived until a host says what its other workloads need.
        self.assertEqual((DEFAULTS["github_runner_cluster_colima_memory_reserved_gib"], DEFAULTS["github_runner_cluster_colima_runner_memory_limit_gib"]), ("", ""))

    def test_the_measured_reserves_are_the_defaults(self) -> None:
        # The figures each default's comment derives: macOS's own memory on a node host and the guest's baseline in a node VM.
        self.assertEqual((DEFAULTS["github_runner_cluster_colima_memory_host_reserve_gib"], DEFAULTS["github_runner_cluster_colima_guest_baseline_gib"]), (10, 3.4))

    def test_the_resize_is_included_after_the_topology_and_the_runtime_and_before_the_node_starts(self) -> None:
        tasks = yaml.safe_load((ROLE / "tasks" / "main.yml").read_text())
        order = [task.get("ansible.builtin.include_tasks") for task in tasks]
        self.assertLess(order.index("runtime.yml"), order.index("colima_size.yml"))
        self.assertLess(order.index("topology.yml"), order.index("colima_size.yml"))
        first_start = next(index for index, task in enumerate(tasks) if "block" in task)
        self.assertLess(order.index("colima_size.yml"), first_start)

    def test_no_variable_the_tasks_register_or_set_is_a_role_default(self) -> None:
        def written(tasks: list[dict[str, Any]]) -> set[str]:
            names: set[str] = set()
            for task in tasks:
                if "register" in task:
                    names.add(task["register"])
                if "ansible.builtin.set_fact" in task:
                    names.update(name for name in task["ansible.builtin.set_fact"] if name != "cacheable")
                for key in ("block", "rescue", "always"):
                    names.update(written(task.get(key, [])))
            return names

        names = set().union(*(written(yaml.safe_load((ROLE / "tasks" / name).read_text())) for name in ("colima_size.yml", "colima_size_turn.yml", "restart_guard.yml")))
        self.assertTrue(names)
        self.assertEqual(sorted(names & DEFAULTS.keys()), [])

    def test_every_new_variable_is_in_the_readme(self) -> None:
        readme = (ROLE / "README.md").read_text()
        for name in ("github_runner_cluster_colima_memory_gib", "github_runner_cluster_colima_cpus", "github_runner_cluster_colima_memory_reserved_gib", "github_runner_cluster_colima_memory_host_reserve_gib", "github_runner_cluster_colima_guest_baseline_gib", "github_runner_cluster_colima_runner_memory_limit_gib"):
            with self.subTest(name=name):
                self.assertIn(f"`{name}`", readme)


if __name__ == "__main__":
    unittest.main()
