#!/usr/bin/env python3
"""Run one disposable Tart VM, macOS or Linux, per GitHub Actions job, supervised by launchd.

Each slot repeats one cycle: register a just-in-time runner for the repository, or for the organisation when no repository is set, clone the base image to a new VM named with this supervisor's prefix, boot it headless, hand the runner configuration to the guest on standard input, wait for the runner to finish its single job, then stop and delete the VM and remove the registration. The configuration never appears in an argument list, a file or a log.

Ownership and capacity invariants:

- Only a VM whose name is the prefix, or a prefix this supervisor recorded using before, followed by 32 hexadecimal digits is ever stopped or deleted, so a hand-made VM or another tool's VM on the host is never touched.
- Each prefix is recorded beside the settings file until no VM carries it, so changing the prefix cannot strand a VM a stopped run left behind.
- A VM whose deletion failed keeps holding its slot until a later pass deletes it, so a stuck VM can never let the host exceed its slot count.
- A macOS guest's slot count is at most MAX_MACOS_VMS, the number of concurrent macOS guests Virtualization.framework allows on one host.
- A declared disk need is checked before a VM is created and again while its runner waits for a job. A VM the host no longer has room for is stopped only after GitHub has removed its registration, which GitHub refuses for a runner that has a job.
- The job timeout bounds a job, not the wait for one: at the timeout an idle runner is withdrawn the same way, and one GitHub will not remove gets one further timeout.
- A Linux guest is for untrusted code: it starts only with every range in PRIVATE_RANGES refused by Softnet, a host process the guest cannot reconfigure.

Usage: supervisor.py --config <settings.json>
"""

from __future__ import annotations

import argparse
import contextlib
import enum
import fcntl
import json
import logging
import math
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterator, TextIO

sys.path.insert(0, str(Path(__file__).resolve().parent))
from generate_app_jwt import build_jwt  # noqa: E402

LOG = logging.getLogger("tart-runner")

# Virtualization.framework runs at most two macOS guests at once on one host.
MAX_MACOS_VMS = 2
# A just-in-time registration carries exactly the labels it is given, with none added for the platform, so these are the labels a `runs-on: [self-hosted, <platform>]` job selects on. Tart runs only on Apple silicon.
PLATFORM_LABELS = {"macos": ["self-hosted", "macOS", "ARM64"], "linux": ["self-hosted", "Linux", "ARM64"]}
# The ranges through which a guest could reach its host (the gateway included), the host's LAN, a VPN or another guest.
PRIVATE_RANGES = ("10.0.0.0/8", "100.64.0.0/10", "127.0.0.0/8", "169.254.0.0/16", "172.16.0.0/12", "192.168.0.0/16")
# An installation token lasts an hour; reusing one for half that leaves a wide margin.
# How often a running job's guest is asked whether its runner is still there, and how many misses in a row end the exec: the runner replaces its own process on a self-update, so one miss proves nothing.
RUNNER_PROBE_MISSES = 3
RUNNER_PROBE_SECONDS = 60
# Seconds the guest gets to answer a probe.
GUEST_PROBE_TIMEOUT_SECONDS = 60
TOKEN_REUSE_SECONDS = 1800
# "load" admits a VM by the one-minute load average per core; "idle_cpu" by measured idle CPU and free memory, for a host whose load average counts many waiting threads while cores sit idle.
ADMISSIONS = ("load", "idle_cpu")
# The idle CPU gate reads this many consecutive intervals of this length, and every one must leave room, so one quiet moment admits nothing.
IDLE_SAMPLES = 4
IDLE_SAMPLE_SECONDS = 5
# kern.memorystatus_vm_pressure_level: 1 is normal, 2 warning, 4 critical.
NORMAL_MEMORY_PRESSURE = 1
# Seconds to wait for a stopped VM's `tart run` process to exit before killing it.
VM_EXIT_GRACE_SECONDS = 60


class Retirement(enum.Enum):
    """What became of an attempt to retire a runner that may be idle."""

    WITHDRAWN = "GitHub removed the registration, so no job can reach the runner"
    ENGAGED = "GitHub would not remove it: it has, or has had, a job"
    KEPT = "nothing was removed, and whether it has a job is not known"


@dataclass(frozen=True)
class Settings:
    """The supervisor's settings, rendered by Ansible as JSON."""

    tart_bin: str
    base_image: str
    vm_prefix: str
    slots: int
    cpu: int
    memory_mb: int
    disk_gb: int
    organization: str
    repository: str
    label: str
    extra_labels: list[str]
    runner_group_id: int
    runner_dir: str
    guest_path: str
    app_id: str
    installation_id: str
    key_path: str
    api_url: str
    job_timeout_seconds: int
    ready_attempts: int
    ready_interval_seconds: int
    retry_seconds: int
    reap_interval_seconds: int
    min_free_disk_gib: int = 0
    max_load_per_core: float = 0
    guest_os: str = "macos"
    admission: str = "load"
    softnet_block: tuple[str, ...] | list[str] = ()

    @property
    def owned_name(self) -> re.Pattern[str]:
        """Match exactly the VM names this supervisor creates."""
        return names_under([self.vm_prefix])


def names_under(prefixes: list[str]) -> re.Pattern[str]:
    """Match exactly the VM names created under any of prefixes."""
    return re.compile("(?:" + "|".join(re.escape(prefix) for prefix in prefixes) + ")[0-9a-f]{32}")


def load_settings(path: Path) -> Settings:
    """Read settings from path.

    Raise ValueError for an unknown guest_os, for a slot count below 1 or, for a macOS guest, above MAX_MACOS_VMS, for a Linux guest whose softnet_block omits any of PRIVATE_RANGES, and for negative or infinite admission limits.
    """
    settings = Settings(**json.loads(path.read_text()))
    if settings.guest_os not in PLATFORM_LABELS:
        raise ValueError(f"guest_os must be one of {sorted(PLATFORM_LABELS)}, got {settings.guest_os!r}")
    if settings.slots < 1 or (settings.guest_os == "macos" and settings.slots > MAX_MACOS_VMS):
        raise ValueError(f"slots must be at least 1, and at most {MAX_MACOS_VMS} for macOS guests, got {settings.slots}")
    open_ranges = set(PRIVATE_RANGES) - set(settings.softnet_block)
    if settings.guest_os == "linux" and open_ranges:
        raise ValueError(f"a Linux guest must have every private range blocked; open: {sorted(open_ranges)}")
    if settings.min_free_disk_gib < 0 or not math.isfinite(settings.max_load_per_core) or settings.max_load_per_core < 0:
        raise ValueError("host admission limits must be finite and nonnegative")
    if settings.admission not in ADMISSIONS:
        raise ValueError(f"admission must be one of {list(ADMISSIONS)}, got {settings.admission!r}")
    return settings


@dataclass(frozen=True)
class HostSample:
    """What the host had spare over one sampling window."""

    min_idle_percent: float
    available_bytes: int
    pressure_level: int
    swapouts: int


def parse_idle_percents(top_output: str) -> list[float]:
    """Return the idle percentage of each `CPU usage` line of `top -l`, leaving out the first, which averages since boot.

    Raise ValueError when fewer than two such lines are present.
    """
    idle = [float(value) for value in re.findall(r"^CPU usage:.*?([0-9.]+)% idle", top_output, re.MULTILINE)]
    if len(idle) < 2:
        raise ValueError("top reported no CPU usage samples")
    return idle[1:]


def parse_vm_stat(output: str) -> tuple[int, int]:
    """Return the bytes a new process could take (free, inactive and speculative pages) and the cumulative swapped-out pages.

    Raise KeyError or AttributeError when `vm_stat` printed something else.
    """
    page_size = int(re.search(r"page size of (\d+) bytes", output).group(1))  # type: ignore[union-attr]
    pages = {name: int(count) for name, count in re.findall(r'^"?([^:"\n]+)"?:\s+(\d+)\.', output, re.MULTILINE)}
    return (pages["Pages free"] + pages["Pages inactive"] + pages["Pages speculative"]) * page_size, pages["Swapouts"]


def _output(*argv: str) -> str:
    return subprocess.run(argv, check=True, capture_output=True, text=True).stdout


def sample_host() -> HostSample:
    """Measure idle CPU, available memory, memory pressure and swapping over IDLE_SAMPLES intervals on macOS."""
    _, swapouts_before = parse_vm_stat(_output("/usr/bin/vm_stat"))
    idle = parse_idle_percents(_output("/usr/bin/top", "-l", str(IDLE_SAMPLES + 1), "-n", "0", "-s", str(IDLE_SAMPLE_SECONDS)))
    available, swapouts_after = parse_vm_stat(_output("/usr/bin/vm_stat"))
    level = int(_output("/usr/sbin/sysctl", "-n", "kern.memorystatus_vm_pressure_level"))
    return HostSample(min(idle), available, level, swapouts_after - swapouts_before)


class Tart:
    """The `tart` command line, always called with an argument vector and never a shell."""

    def __init__(self, binary: str, softnet_block: tuple[str, ...] | list[str] = ()) -> None:
        self.binary = binary
        self.softnet_block = list(softnet_block)

    def _run(self, *args: str, check: bool = True, timeout: float | None = None) -> subprocess.CompletedProcess[str]:
        return subprocess.run([self.binary, *args], capture_output=True, text=True, check=check, timeout=timeout)

    def local_names(self) -> list[str]:
        """Names of every VM in the host's local storage."""
        listing = json.loads(self._run("list", "--source", "local", "--format", "json").stdout)
        return [entry["Name"] for entry in listing]

    def clone(self, source: str, name: str) -> None:
        self._run("clone", source, name)

    def configure(self, name: str, cpu: int, memory_mb: int, disk_gb: int) -> None:
        self._run("set", name, "--cpu", str(cpu), "--memory", str(memory_mb), "--disk-size", str(disk_gb))

    def start(self, name: str) -> subprocess.Popen[bytes]:
        """Boot name headless on an isolated network that also refuses every range in softnet_block; the returned process lives as long as the VM."""
        block = [f"--net-softnet-block={','.join(self.softnet_block)}"] if self.softnet_block else []
        return subprocess.Popen(
            [self.binary, "run", "--no-graphics", "--no-clipboard", "--no-audio", "--net-softnet", *block, name],
            stdout=subprocess.DEVNULL,
        )

    def wait_ready(self, name: str, attempts: int, interval: int, sleep: Callable[[float], None]) -> None:
        """Poll the guest agent until it answers, raising TimeoutError when it never does."""
        for _ in range(attempts):
            if self._run("exec", name, "/usr/bin/true", check=False).returncode == 0:
                return
            sleep(interval)
        raise TimeoutError(f"{name} did not answer the guest agent after {attempts} attempts")

    def run_runner(self, name: str, runner_dir: str, guest_path: str, jit_config: str, timeout: int, retire: Callable[[bool], Retirement]) -> int | None:
        """Run the guest's runner with jit_config on standard input and guest_path in front of its PATH, and return its exit status.

        retire is asked every RUNNER_PROBE_SECONDS, with True once timeout seconds have passed, until it answers ENGAGED. On WITHDRAWN the exec is ended and the result is None. It must answer WITHDRAWN only when the runner can no longer be given a job, and must not raise.

        Raise TimeoutExpired, having ended the exec, when a runner that answered ENGAGED is still running timeout seconds later.
        """
        script = 'read -r ACTIONS_RUNNER_INPUT_JITCONFIG; export ACTIONS_RUNNER_INPUT_JITCONFIG; export PATH="$2:$PATH"; cd "$1" && exec ./run.sh'
        process = subprocess.Popen(
            [self.binary, "exec", "-i", name, "/bin/bash", "-c", script, "runner", runner_dir, guest_path],
            stdin=subprocess.PIPE,
            text=True,
        )
        assert process.stdin is not None
        # Standard input stays open until the runner exits: `tart exec -i` answers an end-of-file on its own standard input by calling read in a tight loop for as long as the guest command runs, holding a core and driving the host's system time for the whole job.
        try:
            process.stdin.write(jit_config + "\n")
            process.stdin.flush()
            withdrawn = self._wait_for_runner(name, process, timeout, retire)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
            raise
        finally:
            process.stdin.close()
        return None if withdrawn else process.returncode

    def _wait_for_runner(self, name: str, process: subprocess.Popen[str], timeout: int, retire: Callable[[bool], Retirement]) -> bool:
        """Wait for the exec to return, and kill it once the guest repeatedly reports no runner (a restarted guest agent leaves the exec open with nothing behind it) or retire answers WITHDRAWN, which is the only case that returns True. Raise TimeoutExpired as run_runner describes."""
        missing = 0
        # Read from the clock, not counted in probes: a probe of a hung guest takes time too.
        deadline = time.monotonic() + timeout
        engaged = False
        while True:
            try:
                process.wait(timeout=RUNNER_PROBE_SECONDS)
                return False
            except subprocess.TimeoutExpired:
                pass
            # Asked before the guest is probed, so a guest that has stopped answering cannot delay it.
            expired = time.monotonic() >= deadline
            if not engaged:
                verdict = retire(expired)
                if verdict is Retirement.WITHDRAWN:
                    process.kill()
                    process.wait()
                    return True
                if verdict is Retirement.ENGAGED:
                    # The job began no later than now, so a whole timeout from here never cuts it short.
                    engaged, deadline = True, time.monotonic() + timeout
            elif expired:
                raise subprocess.TimeoutExpired(process.args, timeout)
            # Exit status 1 is pgrep finding nothing; any other failure means the guest was not asked.
            try:
                gone = self._run("exec", name, "pgrep", "-f", r"run\.sh|Runner\.", check=False, timeout=GUEST_PROBE_TIMEOUT_SECONDS).returncode == 1
            except subprocess.TimeoutExpired:
                # Caught here: run_runner answers a TimeoutExpired by ending the exec, and a probe that hangs says nothing about the job.
                gone = False
            missing = missing + 1 if gone else 0
            if missing == RUNNER_PROBE_MISSES:
                LOG.warning("%s has no runner left, ending its exec", name)
                process.kill()
                process.wait()
                return False

    def stop(self, name: str) -> None:
        self._run("stop", name, check=False)

    def delete(self, name: str) -> None:
        self._run("delete", name, check=False)


class GitHub:
    """The few GitHub REST calls the supervisor needs, authenticated as a GitHub App installation."""

    def __init__(self, settings: Settings, token_provider: Callable[[], str] | None = None) -> None:
        self.settings = settings
        self._token_provider = token_provider or self._mint_installation_token
        self._token = ""
        self._token_expires = 0.0

    def _request(self, method: str, path: str, body: dict[str, object] | None = None, bearer: str | None = None) -> dict[str, object]:
        data = json.dumps(body).encode() if body is not None else None
        request = urllib.request.Request(
            self.settings.api_url + path,
            data=data,
            method=method,
            headers={
                "Authorization": f"Bearer {bearer or self._installation_token()}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
            },
        )
        with urllib.request.urlopen(request, timeout=30) as response:
            payload = response.read()
        return json.loads(payload) if payload else {}

    def _mint_installation_token(self) -> str:
        # The one permission each scope's runner endpoints need: an App installed only to register organisation runners has no repository administration to grant.
        scope = "administration" if self.settings.repository else "organization_self_hosted_runners"
        jwt = build_jwt(self.settings.app_id, self.settings.key_path, int(time.time()))
        response = self._request(
            "POST",
            f"/app/installations/{self.settings.installation_id}/access_tokens",
            {"permissions": {scope: "write", "metadata": "read"}},
            bearer=jwt,
        )
        return str(response["token"])

    def _installation_token(self) -> str:
        if time.monotonic() >= self._token_expires:
            self._token = self._token_provider()
            self._token_expires = time.monotonic() + TOKEN_REUSE_SECONDS
        return self._token

    @property
    def _runners_path(self) -> str:
        if not self.settings.repository:
            return f"/orgs/{self.settings.organization}/actions/runners"
        return f"/repos/{self.settings.organization}/{self.settings.repository}/actions/runners"

    def generate_jit(self, name: str) -> tuple[int, str]:
        """Register a single-use runner called name and return its id and encoded configuration."""
        response = self._request(
            "POST",
            f"{self._runners_path}/generate-jitconfig",
            {"name": name, "runner_group_id": self.settings.runner_group_id, "labels": [*PLATFORM_LABELS[self.settings.guest_os], self.settings.label, *self.settings.extra_labels]},
        )
        runner = response["runner"]
        assert isinstance(runner, dict)
        return int(runner["id"]), str(response["encoded_jit_config"])

    def remove_runner(self, runner_id: int) -> None:
        """Remove a registration; one already gone (the runner finished its job) is not an error."""
        try:
            self._request("DELETE", f"{self._runners_path}/{runner_id}")
        except urllib.error.HTTPError as error:
            if error.code != 404:
                raise

    def withdraw_runner(self, runner_id: int) -> bool:
        """Remove a registration so that its runner can be given no job. Return True only when this call removed it.

        False covers a runner GitHub refuses to remove because it has a job (422) and one already gone (404), which may still be finishing its job. Raise URLError, OSError or HTTPException when the request fails otherwise.
        """
        try:
            self._request("DELETE", f"{self._runners_path}/{runner_id}")
        except urllib.error.HTTPError as error:
            if error.code in (404, 422):
                return False
            raise
        return True

    def offline_runners(self, name_pattern: re.Pattern[str]) -> list[tuple[int, str]]:
        """Id and name of every offline registration whose name matches name_pattern."""
        response = self._request("GET", f"{self._runners_path}?per_page=100")
        runners = response["runners"]
        assert isinstance(runners, list)
        return [(int(r["id"]), str(r["name"])) for r in runners if r["status"] == "offline" and name_pattern.fullmatch(str(r["name"]))]


class Supervisor:
    """Keeps up to `slots` disposable VMs cycling, one job each."""

    def __init__(self, settings: Settings, tart: Tart, github: GitHub, sleep: Callable[[float], None] = time.sleep, prefix_record: Path | None = None) -> None:
        self.prefix_record = prefix_record
        self._owned = settings.owned_name
        self.settings = settings
        self.tart = tart
        self.github = github
        self.sleep = sleep
        self.stopping = threading.Event()
        self._lock = threading.Lock()
        self._active: set[str] = set()
        self._doomed: set[str] = set()
        self._disk_claims: dict[str, TextIO] = {}

    def _reserve_disk(self, name: str) -> bool:
        """Claim name's declared disk need; refuse when free space cannot cover it and every live claim in the Tart home.

        A claim is a file its owner holds locked for as long as the VM's slot is active, so supervisors sharing a Tart home count each other's and a claim left by a dead process is discarded. A running VM's writes are already missing from free space, so its claim counts them twice and errs towards refusing.
        """
        need = self.settings.min_free_disk_gib
        if not need:
            return True
        with self._locked_claims() as claims:
            if not self._has_disk_room(claims, name, "deferring new runner"):
                return False
            claim = (claims / name).open("w")
            fcntl.flock(claim, fcntl.LOCK_EX)
            claim.write(str(need))
            claim.flush()
            self._disk_claims[name] = claim
        return True

    @contextlib.contextmanager
    def _locked_claims(self) -> Iterator[Path]:
        """Yield the Tart home's claims directory, locked against every supervisor sharing it."""
        claims = Path(os.environ.get("TART_HOME", str(Path.home() / ".tart"))) / "disk-claims"
        claims.mkdir(exist_ok=True)
        with (claims / ".lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            yield claims

    def _has_disk_room(self, claims: Path, name: str, shortfall: str) -> bool:
        """Whether free space covers name's declared need and every other live claim, logging shortfall when it does not. The caller holds the claims lock."""
        need = self.settings.min_free_disk_gib
        declared = 0
        for path in claims.iterdir():
            # name's own claim is `need` below: locking it again through a second open would count it as another's.
            if path.name in (".lock", name):
                continue
            with path.open() as claim:
                try:
                    fcntl.flock(claim, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    declared += int(claim.read())
                else:
                    path.unlink(missing_ok=True)
        free_gib = shutil.disk_usage(claims.parent).free / 2**30
        if free_gib < declared + need:
            LOG.info("%s: %.1f GiB free, %d GiB declared by running VMs and %d GiB by this one", shortfall, free_gib, declared, need)
            return False
        return True

    def _retire(self, name: str, runner_id: int, expired: bool) -> Retirement:
        """Remove name's registration when its wait for a job has expired or the host no longer has room for it.

        Never raises for a failed check or request: the caller ends the VM on any exception, and it may be running a job.
        """
        if not expired and not self.settings.min_free_disk_gib:
            return Retirement.KEPT
        try:
            if expired:
                if not self.github.withdraw_runner(runner_id):
                    return self._engaged(name)
                LOG.info("withdrew %s, still waiting for a job after %d seconds", name, self.settings.job_timeout_seconds)
                return Retirement.WITHDRAWN
            # The claim is dropped under the same lock as the check, so two idle runners short of room for one do not both withdraw.
            with self._locked_claims() as claims:
                if self._has_disk_room(claims, name, f"{name} no longer has room"):
                    return Retirement.KEPT
                if not self.github.withdraw_runner(runner_id):
                    return self._engaged(name)
                self._drop_claim(name)
        except Exception:  # noqa: BLE001 - anything escaping here ends the VM, and minting a token or asking GitHub can fail in many ways
            LOG.exception("could not retire %s; leaving its runner", name)
            return Retirement.KEPT
        LOG.info("withdrew the idle runner %s", name)
        return Retirement.WITHDRAWN

    def _engaged(self, name: str) -> Retirement:
        LOG.info("GitHub would not remove the runner of %s: it has a job or is already gone, so it is left to finish", name)
        return Retirement.ENGAGED

    def _has_host_headroom(self) -> bool:
        """Check short-term host load before starting a job."""
        if self.settings.admission == "idle_cpu":
            return self._has_idle_headroom()
        if self.settings.max_load_per_core:
            load = os.getloadavg()[0] / (os.cpu_count() or 1)
            if load > self.settings.max_load_per_core:
                LOG.info("deferring new runner: %.2f load per core, maximum %s", load, self.settings.max_load_per_core)
                return False
        return True

    def _has_idle_headroom(self) -> bool:
        """Admit when every sample left idle cores for the VM's vCPUs, its memory is available, pressure is normal and nothing was swapped out."""
        sample = sample_host()
        idle_cores = sample.min_idle_percent / 100 * (os.cpu_count() or 1)
        needed = self.settings.memory_mb * 2**20
        if idle_cores < self.settings.cpu or sample.available_bytes < needed or sample.pressure_level != NORMAL_MEMORY_PRESSURE or sample.swapouts > 0:
            LOG.info("deferring new runner: %.1f idle cores (need %d), %.1f GiB available (need %.1f), memory pressure level %d, %d pages swapped out", idle_cores, self.settings.cpu, sample.available_bytes / 2**30, needed / 2**30, sample.pressure_level, sample.swapouts)
            return False
        return True

    def _claim(self, name: str) -> bool:
        """Take a free slot only when the host has headroom."""
        with self._lock:
            if len(self._active) + len(self._doomed) >= self.settings.slots or not self._has_host_headroom() or not self._reserve_disk(name):
                return False
            self._active.add(name)
            return True

    def _release(self, name: str) -> None:
        with self._lock:
            self._active.discard(name)
            self._drop_claim(name)

    def _drop_claim(self, name: str) -> None:
        claim = self._disk_claims.pop(name, None)
        if claim is not None:
            Path(claim.name).unlink(missing_ok=True)
            claim.close()

    def _delete(self, name: str) -> None:
        """Stop then delete name, which may be running."""
        self.tart.stop(name)
        self._remove(name)

    def _remove(self, name: str) -> None:
        """Delete the stopped VM name; one that survives deletion is remembered so it keeps its slot."""
        self.tart.delete(name)
        with self._lock:
            if name in self.tart.local_names():
                self._doomed.add(name)
                LOG.error("could not delete %s; its slot stays held", name)
            else:
                self._doomed.discard(name)

    def recover(self) -> None:
        """Delete every owned VM and offline registration a previous run left behind, under this prefix or a recorded earlier one."""
        prefixes = [self.settings.vm_prefix]
        if self.prefix_record and self.prefix_record.exists():
            prefixes += [prefix for prefix in json.loads(self.prefix_record.read_text()) if prefix != self.settings.vm_prefix]
        # Recorded before anything is deleted, so a run that dies here still leaves the next one every prefix.
        self._record(prefixes)
        self._owned = names_under(prefixes)
        for name in self.tart.local_names():
            if self._owned.fullmatch(name):
                self._delete(name)
        for runner_id, name in self.github.offline_runners(self._owned):
            LOG.info("removing stale registration %s", name)
            self.github.remove_runner(runner_id)
        earlier = names_under(prefixes[1:]) if prefixes[1:] else None
        if earlier and not any(earlier.fullmatch(name) for name in self.tart.local_names()):
            self._record(prefixes[:1])

    def _record(self, prefixes: list[str]) -> None:
        if self.prefix_record:
            self.prefix_record.write_text(json.dumps(prefixes))

    def reap(self) -> None:
        """Retry deleting owned VMs no live cycle accounts for, and deregister offline owned runners no live cycle accounts for."""
        with self._lock:
            active = set(self._active)
        for name in self.tart.local_names():
            if self._owned.fullmatch(name) and name not in active:
                self._delete(name)
        for runner_id, name in self.github.offline_runners(self._owned):
            if name not in active:
                LOG.info("removing stale registration %s", name)
                self.github.remove_runner(runner_id)

    def cycle(self) -> bool:
        """Run one VM through one job. Return False when a new VM cannot be admitted, or its runner was withdrawn for want of disk."""
        name = self.settings.vm_prefix + uuid.uuid4().hex
        if not self._claim(name):
            return False
        runner_id: int | None = None
        vm: subprocess.Popen[bytes] | None = None
        short_of_disk = False

        def retire(expired: bool) -> Retirement:
            nonlocal short_of_disk, runner_id
            assert runner_id is not None
            verdict = self._retire(name, runner_id, expired)
            if verdict is Retirement.WITHDRAWN:
                short_of_disk, runner_id = not expired, None
            return verdict

        try:
            runner_id, jit_config = self.github.generate_jit(name)
            self.tart.clone(self.settings.base_image, name)
            self.tart.configure(name, self.settings.cpu, self.settings.memory_mb, self.settings.disk_gb)
            vm = self.tart.start(name)
            self.tart.wait_ready(name, self.settings.ready_attempts, self.settings.ready_interval_seconds, self.sleep)
            # Asked once more before the runner can connect, since cloning and booting use disk too.
            if retire(False) is not Retirement.WITHDRAWN:
                status = self.tart.run_runner(name, self.settings.runner_dir, self.settings.guest_path, jit_config, self.settings.job_timeout_seconds, retire)
                if status is not None:
                    LOG.info("%s finished with status %d", name, status)
        finally:
            if runner_id is not None:
                try:
                    self.github.remove_runner(runner_id)
                except Exception:  # noqa: BLE001 - the VM must still be stopped and its slot released
                    LOG.exception("could not remove the registration for %s", name)
            self.tart.stop(name)
            if vm is not None:
                try:
                    vm.wait(timeout=VM_EXIT_GRACE_SECONDS)
                except subprocess.TimeoutExpired:
                    vm.kill()
                    vm.wait()
            self._remove(name)
            self._release(name)
        return not short_of_disk

    def _slot_loop(self) -> None:
        while not self.stopping.is_set():
            try:
                busy = not self.cycle()
            except Exception:  # noqa: BLE001 - a failed cycle is logged and retried after a pause, never fatal to the slot
                LOG.exception("cycle failed")
                busy = True
            if busy:
                self.stopping.wait(self.settings.retry_seconds)

    def _reap_loop(self) -> None:
        while not self.stopping.wait(self.settings.reap_interval_seconds):
            self.reap()

    def run(self) -> None:
        """Recover, then cycle until stopped; stopping stops every active VM so its cycle can finish."""
        self.recover()
        threads = [threading.Thread(target=self._slot_loop, daemon=True) for _ in range(self.settings.slots)]
        threads.append(threading.Thread(target=self._reap_loop, daemon=True))
        for thread in threads:
            thread.start()
        self.stopping.wait()
        with self._lock:
            active = list(self._active)
        for name in active:
            self.tart.stop(name)
        for thread in threads:
            thread.join()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--config", type=Path, required=True)
    arguments = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    settings = load_settings(arguments.config)
    supervisor = Supervisor(settings, Tart(settings.tart_bin, settings.softnet_block), GitHub(settings), prefix_record=arguments.config.with_name("vm-prefixes.json"))
    for signum in (signal.SIGTERM, signal.SIGINT):
        signal.signal(signum, lambda *_: supervisor.stopping.set())
    supervisor.run()


if __name__ == "__main__":
    main()
