#!/usr/bin/env python3
"""Stop launchd-run Tart runner supervisors, but only while none of their VMs has a job.

Stopping a supervisor stops and deletes its VMs, so it must not be stopped while a guest runs a job. For every label: the supervisor is frozen (SIGSTOP), so it cannot start another runner; in each VM it has started a runner in (a `tart exec -i` child), the runner's listener is frozen, so it can take no further job. A VM is idle only when its listener is running, no job's worker process exists and the listener's log records no job request: the listener logs a job it has taken before it starts the worker. Only when every VM of every label is idle are the agents booted out. Otherwise everything is thawed and nothing is stopped. An answer that cannot be read, and a runner not yet listening, count as a job.

This works against a supervisor already running, whatever its version, and needs no GitHub credentials.

Exit status: 0 when every label is no longer loaded, BUSY when a VM has or may have a job (nothing stopped), 1 on any other failure.
"""

from __future__ import annotations

import argparse
import os
import re
import signal
import subprocess
import sys
import time

BUSY = 75
# Seconds a guest gets to answer before it counts as having a job.
GUEST_TIMEOUT_SECONDS = 60
# The bracketed patterns match the runner's processes and never the shell that carries them. The runner directory is the first argument. `pgrep` and `grep` exit 1, and only 1, when nothing matches.
FREEZE_AND_ASK = """
pkill -STOP -f 'run[.]sh|run-helper[.]sh|Runner[.]Listener'
pgrep -f 'Runner[.]Listener' >/dev/null || { echo starting; exit 0; }
pgrep -f 'Runner[.]Worker' >/dev/null; [ $? -eq 1 ] || { echo working; exit 0; }
grep -qE 'Job request .* received' "$1"/_diag/Runner_*.log; [ $? -eq 1 ] || { echo taken; exit 0; }
echo idle
"""
THAW = "pkill -CONT -f 'run[.]sh|run-helper[.]sh|Runner[.]Listener'; true"
IDLE = "idle"


def loaded(uid: int, label: str) -> tuple[bool, int | None]:
    """Whether label is loaded in the user's session, and the pid of its process when one runs."""
    result = subprocess.run(["launchctl", "print", f"gui/{uid}/{label}"], capture_output=True, text=True)
    if result.returncode != 0:
        return False, None
    match = re.search(r"^\s*pid = (\d+)$", result.stdout, re.MULTILINE)
    return True, int(match.group(1)) if match else None


def vms_with_a_runner(supervisor_pid: int) -> list[str]:
    """Names of the VMs the supervisor has a `tart exec -i` child running a runner in."""
    listing = subprocess.run(["ps", "-A", "-ww", "-o", "pid=,ppid=,command="], capture_output=True, text=True, check=True).stdout
    names = []
    for line in listing.splitlines():
        fields = line.split(None, 2)
        if len(fields) == 3 and int(fields[1]) == supervisor_pid:
            match = re.search(r"\sexec -i (\S+)", fields[2])
            if match:
                names.append(match.group(1))
    return names


def guest(tart_bin: str, name: str, script: str, *arguments: str) -> str:
    """The output of script in the guest, or an empty string when it could not be run."""
    try:
        result = subprocess.run([tart_bin, "exec", name, "/bin/sh", "-c", script, "sh", *arguments], capture_output=True, text=True, timeout=GUEST_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        return ""
    return result.stdout.strip() if result.returncode == 0 else ""


def signal_all(pids: list[int], number: signal.Signals) -> None:
    for pid in pids:
        try:
            os.kill(pid, number)
        except ProcessLookupError:
            pass


def stop(uid: int, labels: list[str], tart_bin: str, runner_dir: str, timeout: int) -> int:
    """Boot every label out, or none of them when a VM may have a job."""
    agents = {label: state for label in labels if (state := loaded(uid, label))[0]}
    pids = [pid for _, pid in agents.values() if pid is not None]
    # The VMs whose listener is frozen, by supervisor pid, until that supervisor has been booted out.
    frozen: dict[int, list[str]] = {}
    try:
        signal_all(pids, signal.SIGSTOP)
        busy = []
        for pid in pids:
            for name in vms_with_a_runner(pid):
                frozen.setdefault(pid, []).append(name)
                if guest(tart_bin, name, FREEZE_AND_ASK, runner_dir) != IDLE:
                    busy.append(name)
        if busy:
            print(f"not stopping: a job is running, or could not be ruled out, in {', '.join(busy)}")
            return BUSY
        for label, (_, pid) in agents.items():
            bootout = subprocess.Popen(["launchctl", "bootout", f"gui/{uid}/{label}"])
            # The supervisor takes launchd's SIGTERM only once it runs again.
            time.sleep(1)
            if pid is not None:
                signal_all([pid], signal.SIGCONT)
                frozen.pop(pid, None)
            bootout.wait()
    finally:
        for names in frozen.values():
            for name in names:
                guest(tart_bin, name, THAW)
        signal_all(pids, signal.SIGCONT)
    deadline = time.monotonic() + timeout
    for label in agents:
        while loaded(uid, label)[0]:
            if time.monotonic() > deadline:
                print(f"{label} is still loaded after {timeout} seconds")
                return 1
            time.sleep(1)
        print(f"stopped {label}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Stop idle Tart runner supervisors.")
    parser.add_argument("--uid", type=int, required=True)
    parser.add_argument("--tart-bin", required=True)
    parser.add_argument("--tart-home", required=True)
    parser.add_argument("--runner-dir", required=True, help="where the runner is installed in a guest")
    parser.add_argument("--timeout", type=int, required=True, help="seconds to wait for a booted-out agent to be gone")
    parser.add_argument("labels", nargs="+")
    arguments = parser.parse_args()
    os.environ["TART_HOME"] = arguments.tart_home
    # A cancelled play or a dropped connection must still thaw what was frozen, and these signals end Python without running `finally`.
    for number in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(number, lambda received, _: sys.exit(128 + received))
    return stop(arguments.uid, arguments.labels, arguments.tart_bin, arguments.runner_dir, arguments.timeout)


if __name__ == "__main__":
    sys.exit(main())
