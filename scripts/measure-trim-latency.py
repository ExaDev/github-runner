#!/usr/bin/env python3
"""Compare what returning freed blocks to the host costs etcd on a Colima voter, under the scheduled trim, the ext4 discard mount option, and both.

    measure-trim-latency.py [--context CONTEXT] [--apply] [--rounds N] [--window SECONDS] [--output FILE]

Run it on the Mac that hosts the voter, one voter at a time, with the cluster healthy. Without --apply it only reads: it prints the state it found, the plan and the commands that put that state back. With --apply it changes two things in the VM, both undone at the end, on an error and on a signal: whether the trim timer (--unit) runs, and whether the data disk's file system is mounted with discard (a remount, which a VM restart forgets). Only a kill -9 or a lost connection to the Docker daemon can leave them changed, which is what the printed commands are for.

A window with neither, "off", comes before and after every option's window, so each option is judged against its own neighbours and not against another hour's load; the pods' load is whatever the node has, and the bytes written are printed beside each figure so that unequal windows show. Before each window the timer runs alone for --settle seconds, long enough for one trim in the voter's own slot, so every window starts from a trimmed disk and none lets the file grow for longer than itself.

Each window is read in slices. From etcd's own metrics come the WAL fsync and backend commit histograms, as what each gained in the slice; from the VM's /proc/diskstats what was written and discarded on the data disk; from the host the blocks its file holds. A tail is linear within its bucket, as Prometheus's histogram_quantile gives it. The worst slice is printed beside the window's own tail, since a trim fills a small part of a window. etcd's FAQ asks for a WAL fsync 99th percentile under 10 ms and a backend commit one under 25 ms.

It stops, and puts the state back, when a slice's tail passes --abort-ms, when etcd has no leader or changes it, or when the host has less than --minimum-free-gib free.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import signal
import subprocess
import time
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Sequence, TextIO, Tuple

WAL = "etcd_disk_wal_fsync_duration_seconds"
COMMIT = "etcd_disk_backend_commit_duration_seconds"
METRICS_URL = "http://127.0.0.1:2381/metrics"
COMMAND_TIMEOUT_SECONDS = 120
SIGNALS = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)
SECTOR = 512
GIB = 1024**3
KIB = 1024
SEPARATOR = "--- diskstats ---"
Buckets = Dict[float, float]


@dataclass(frozen=True)
class Option:
    name: str
    timer: bool
    discard: bool


OFF = Option("off", timer=False, discard=False)
OPTIONS = (Option("timer", timer=True, discard=False), Option("discard", timer=False, discard=True), Option("both", timer=True, discard=True))


@dataclass(frozen=True)
class Reading:
    """The counters at one moment, every one of them cumulative."""

    wal: Buckets
    commit: Buckets
    has_leader: bool
    leader_changes: int
    written_bytes: int
    discards: int
    discarded_bytes: int
    discard_ms: int


@dataclass
class Window:
    option: str
    first: Reading
    last: Reading
    file_growth_bytes: int
    wal_worst: float = 0.0
    commit_worst: float = 0.0


def histogram(page: str, family: str) -> Buckets:
    """The cumulative buckets of a histogram without labels of its own, by upper bound."""
    buckets = {float(bound.replace("+Inf", "inf")): float(count) for bound, count in re.findall(rf'^{family}_bucket{{le="([^"]+)"}} (\S+)$', page, re.MULTILINE)}
    if float("inf") not in buckets:
        raise SystemExit(f"etcd's metrics hold no {family} histogram; is this node a voter?")
    return buckets


def gauge(page: str, name: str) -> float:
    match = re.search(rf"^{name} (\S+)$", page, re.MULTILINE)
    if match is None:
        raise SystemExit(f"etcd's metrics hold no {name}; is this node a voter?")
    return float(match.group(1))


def gained(before: Buckets, after: Buckets) -> Buckets:
    return {bound: count - before.get(bound, 0.0) for bound, count in after.items()}


def quantile_ms(buckets: Buckets, quantile: float) -> float:
    """The quantile of cumulative buckets in milliseconds, linear within its bucket; the last finite bound when it falls beyond that, and 0 with nothing observed."""
    bounds = sorted(buckets)
    rank = quantile * buckets[bounds[-1]]
    if rank == 0:
        return 0.0
    lower, below = 0.0, 0.0
    for bound in bounds:
        if buckets[bound] >= rank:
            if bound == float("inf"):
                return lower * 1000
            return (lower + (bound - lower) * (rank - below) / (buckets[bound] - below)) * 1000
        lower, below = bound, buckets[bound]
    raise AssertionError("the last bucket holds every observation")


def reading(text: str, device: str) -> Reading:
    """Parse one reading: etcd's metrics page, the separator, and /proc/diskstats (Documentation/admin-guide/iostats.rst in Linux)."""
    page, _, stats = text.partition(SEPARATOR)
    rows = [row for row in (line.split() for line in stats.splitlines()) if len(row) >= 18 and row[2] == device]
    if len(rows) != 1:
        raise SystemExit(f"/proc/diskstats in the VM does not describe {device} with its discards.")
    row = rows[0]
    return Reading(
        wal=histogram(page, WAL),
        commit=histogram(page, COMMIT),
        has_leader=gauge(page, "etcd_server_has_leader") == 1,
        leader_changes=int(gauge(page, "etcd_server_leader_changes_seen_total")),
        written_bytes=int(row[9]) * SECTOR,
        discards=int(row[14]),
        discarded_bytes=int(row[16]) * SECTOR,
        discard_ms=int(row[17]),
    )


def plan(rounds: int) -> List[Option]:
    """Off before and after every option, the options in another order each round so that none always follows the same one."""
    windows = [OFF]
    for number in range(rounds):
        turn = number % len(OPTIONS)
        for option in OPTIONS[turn:] + OPTIONS[:turn]:
            windows += [option, OFF]
    return windows


Run = Callable[[Sequence[str]], str]


def run_command(argv: Sequence[str]) -> str:
    try:
        # In a session of its own, so that a Ctrl-C at the terminal stops this script and not the command putting the state back.
        done = subprocess.run(list(argv), check=False, capture_output=True, text=True, timeout=COMMAND_TIMEOUT_SECONDS, start_new_session=True)
    except FileNotFoundError:
        raise SystemExit(f"{argv[0]} is not on PATH.") from None
    except subprocess.TimeoutExpired:
        raise SystemExit(f"{' '.join(argv)} did not answer in {COMMAND_TIMEOUT_SECONDS} s.") from None
    if done.returncode != 0:
        raise SystemExit(f"{' '.join(argv)} failed ({done.returncode}): {done.stderr.strip()}")
    return done.stdout


@dataclass
class Voter:
    """The node's VM, reached through its Docker daemon as the github_runner_cluster role reaches it."""

    docker: List[str]
    image: str
    container: str
    unit: str
    datadisk: str
    run: Run = run_command
    device: str = field(init=False)
    mount: str = field(init=False)

    def __post_init__(self) -> None:
        if not os.path.isfile(self.datadisk):
            raise SystemExit(f"There is no data disk at {self.datadisk}; name this host's with --datadisk (under _lima/_disks in the profile's Colima home).")
        root = self.run([*self.docker, "info", "--format", "{{.DockerRootDir}}"]).strip()
        self.device = self.guest("df", "--output=source", root).split()[-1]
        # The disk is also bind-mounted in parts, Docker's own data among them; the mount to change is the one of its root.
        mounts = [line.split() for line in self.guest("findmnt", "-rno", "TARGET,FSROOT", "--source", self.device).splitlines()]
        whole = [target for target, part in mounts if part == "/"]
        if not whole:
            raise SystemExit(f"{self.device} is not mounted whole anywhere in the VM.")
        self.mount = whole[0]

    def guest_command(self, *command: str) -> List[str]:
        return [*self.docker, "run", "--rm", "--privileged", "--pid=host", self.image, "nsenter", "-t", "1", "-m", "-u", "-n", "-i", "--", *command]

    def guest(self, *command: str) -> str:
        return self.run(self.guest_command(*command))

    def discard(self) -> bool:
        return "discard" in self.guest("findmnt", "-rno", "OPTIONS", "--mountpoint", self.mount).strip().split(",")

    def timer(self) -> bool:
        return "ActiveState=active" in self.guest("systemctl", "show", "--property=ActiveState", f"{self.unit}.timer").split()

    def commands(self, option: Option) -> List[List[str]]:
        return [
            self.guest_command("mount", "-o", "remount,discard" if option.discard else "remount,nodiscard", self.mount),
            self.guest_command("systemctl", "start" if option.timer else "stop", f"{self.unit}.timer"),
        ]

    def apply(self, option: Option) -> None:
        for command in self.commands(option):
            self.run(command)
        if (self.timer(), self.discard()) != (option.timer, option.discard):
            raise SystemExit(f"The VM did not take the state for {option.name}.")

    def restore(self, initial: Option) -> None:
        """Put the state found back, each part whatever became of the other, with signals ignored meanwhile."""
        for number in SIGNALS:
            signal.signal(number, signal.SIG_IGN)
        problems = []
        for command in self.commands(initial):
            try:
                self.run(command)
            except SystemExit as error:
                problems.append(str(error))
        if problems:
            raise SystemExit("The state found is NOT back; run the commands printed at the start. " + " ".join(problems))
        print("The state found is back.", flush=True)

    def read(self) -> Reading:
        # One container in the node container's network, where etcd's metrics listener is; /proc/diskstats is the VM's in any container.
        script = f"wget -qO- {METRICS_URL} && echo '{SEPARATOR}' && cat /proc/diskstats"
        return reading(self.run([*self.docker, "run", "--rm", "--network", f"container:{self.container}", self.image, "sh", "-c", script]), os.path.basename(self.device))

    def file_bytes(self) -> int:
        return int(self.run(["du", "-k", self.datadisk]).split()[0]) * KIB

    def host_free_bytes(self) -> int:
        return shutil.disk_usage(os.path.dirname(self.datadisk)).free


def check(voter: Voter, before: Reading, now: Reading, abort_ms: float, minimum_free_gib: float) -> Tuple[float, float]:
    """The slice's two tails, or an exit when the voter or its host should not go on."""
    tails = quantile_ms(gained(before.wal, now.wal), 0.99), quantile_ms(gained(before.commit, now.commit), 0.99)
    if max(tails) > abort_ms:
        raise SystemExit(f"Stopping: a slice's 99th percentile reached {max(tails):.0f} ms, above --abort-ms {abort_ms:.0f}.")
    if not now.has_leader or now.leader_changes != before.leader_changes:
        raise SystemExit("Stopping: etcd lost or changed its leader.")
    if voter.host_free_bytes() < minimum_free_gib * GIB:
        raise SystemExit(f"Stopping: the host has less than {minimum_free_gib:g} GiB free.")
    return tails


def measure(voter: Voter, option: Option, arguments: argparse.Namespace, sleep: Callable[[float], None]) -> Window:
    held = voter.file_bytes()
    first = last = voter.read()
    window = Window(option.name, first, last, 0)
    for _ in range(max(1, round(arguments.window / arguments.slice))):
        sleep(arguments.slice)
        now = voter.read()
        wal, commit = check(voter, last, now, arguments.abort_ms, arguments.minimum_free_gib)
        window.wal_worst, window.commit_worst = max(window.wal_worst, wal), max(window.commit_worst, commit)
        window.last = last = now
    window.file_growth_bytes = voter.file_bytes() - held
    return window


HEADINGS = ("option", "wal p50", "wal p99", "wal worst", "commit p50", "commit p99", "commit worst", "written GiB", "discards", "discarded GiB", "ms each", "file +GiB")


def row(window: Window) -> Dict[str, object]:
    wal, commit = gained(window.first.wal, window.last.wal), gained(window.first.commit, window.last.commit)
    discards = window.last.discards - window.first.discards
    return {
        "option": window.option,
        "wal_p50_ms": round(quantile_ms(wal, 0.5), 2),
        "wal_p99_ms": round(quantile_ms(wal, 0.99), 2),
        "wal_worst_slice_p99_ms": round(window.wal_worst, 2),
        "commit_p50_ms": round(quantile_ms(commit, 0.5), 2),
        "commit_p99_ms": round(quantile_ms(commit, 0.99), 2),
        "commit_worst_slice_p99_ms": round(window.commit_worst, 2),
        "written_gib": round((window.last.written_bytes - window.first.written_bytes) / GIB, 2),
        "discards": discards,
        "discarded_gib": round((window.last.discarded_bytes - window.first.discarded_bytes) / GIB, 2),
        "discard_mean_ms": round((window.last.discard_ms - window.first.discard_ms) / discards, 2) if discards else 0,
        "file_growth_gib": round(window.file_growth_bytes / GIB, 2),
    }


def summary(rows: Sequence[Dict[str, object]]) -> List[str]:
    """For each option's window, its two tails as a multiple of the mean of the off windows either side."""
    lines = []
    for index in range(1, len(rows) - 1, 2):
        parts = []
        for name, key in (("WAL fsync", "wal_p99_ms"), ("backend commit", "commit_p99_ms")):
            before, during, after = (float(str(rows[at][key])) for at in (index - 1, index, index + 1))
            around = (before + after) / 2
            parts.append(f"{name} p99 {before:g} before, {during:g} during, {after:g} after ms" + (f" ({during / around:.2f} times)" if around else ""))
        lines.append(f"{rows[index]['option']}: " + "; ".join(parts))
    return lines


def show(cells: Sequence[object]) -> str:
    return " ".join(str(cell).rjust(max(len(heading), 7)) for cell, heading in zip(cells, HEADINGS))


def interrupted(number: int, _: object) -> None:
    raise SystemExit(f"Stopping on signal {number}.")


def measure_all(voter: Voter, arguments: argparse.Namespace, output: Optional[TextIO], sleep: Callable[[float], None] = time.sleep) -> List[Dict[str, object]]:
    """Run the plan, then put back what was there before it, whatever ended it."""
    initial = Option("the state found", timer=voter.timer(), discard=voter.discard())
    windows = plan(arguments.rounds)
    print(f"{voter.device} at {voter.mount}: timer {'running' if initial.timer else 'stopped'}, {'discard' if initial.discard else 'no discard'}.")
    minutes = len(windows) * (arguments.window + arguments.settle) / 60
    print(f"Windows of {arguments.window:g} s, each after {arguments.settle:g} s to settle, about {minutes:.0f} minutes in all: {', '.join(option.name for option in windows)}.")
    print("To put the state found back by hand:")
    for command in voter.commands(initial):
        print("  " + " ".join(command), flush=True)
    if not arguments.apply:
        print("Nothing was changed. Run again with --apply to measure.")
        return []
    settled = Option("settling", timer=True, discard=False)
    rows: List[Dict[str, object]] = []
    try:
        print("Times are in ms; worst is the highest p99 of any slice; file is the data disk's file on this host.")
        print(show(HEADINGS), flush=True)
        for option in windows:
            voter.apply(settled)
            sleep(arguments.settle)
            voter.apply(option)
            result = row(measure(voter, option, arguments, sleep))
            rows.append(result)
            print(show(list(result.values())), flush=True)
            if output is not None:
                output.write(json.dumps(result) + "\n")
                output.flush()
    finally:
        voter.restore(initial)
    for line in summary(rows):
        print(line)
    return rows


def parse(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n", 1)[0])
    parser.add_argument("--apply", action="store_true", help="measure, changing the timer and the mount option; without it nothing is changed")
    parser.add_argument("--context", default="", help="the Docker context of the node's Colima profile (default: the current one)")
    parser.add_argument("--container", default="github-runner-k3s", help="the k3s server's container (default: %(default)s)")
    parser.add_argument("--unit", default="github-runner-trim", help="the trim's systemd unit in the VM (default: %(default)s)")
    parser.add_argument("--image", default="busybox:1.37", help="an image with nsenter and wget (default: %(default)s, the role's own)")
    parser.add_argument("--datadisk", default=os.path.expanduser("~/.colima/_lima/_disks/colima/datadisk"), help="the data disk's file on this host (default: %(default)s)")
    parser.add_argument("--rounds", type=int, default=1, help="how many times each option is measured (default: %(default)s)")
    parser.add_argument("--window", type=float, default=600, help="the seconds each window lasts (default: %(default)s, two trims at the role's interval)")
    parser.add_argument("--settle", type=float, default=400, help="the seconds the timer runs alone before each window, more than one trim interval and one slot (default: %(default)s)")
    parser.add_argument("--slice", type=float, default=15, help="the seconds between two readings (default: %(default)s)")
    parser.add_argument("--abort-ms", type=float, default=250, help="stop when a slice's 99th percentile passes this (default: %(default)s)")
    parser.add_argument("--minimum-free-gib", type=float, default=10, help="stop when the host has less free (default: %(default)s)")
    parser.add_argument("--output", help="append each window to this file as a line of JSON")
    arguments = parser.parse_args(argv)
    if arguments.rounds < 1:
        parser.error("--rounds must be at least 1")
    return arguments


def main() -> None:
    arguments = parse()
    for number in SIGNALS:
        signal.signal(number, interrupted)
    docker = ["docker", *(["--context", arguments.context] if arguments.context else [])]
    voter = Voter(docker, arguments.image, arguments.container, arguments.unit, arguments.datadisk)
    if arguments.output:
        with open(arguments.output, "a", encoding="utf-8") as output:
            measure_all(voter, arguments, output)
    else:
        measure_all(voter, arguments, None)


if __name__ == "__main__":
    main()
