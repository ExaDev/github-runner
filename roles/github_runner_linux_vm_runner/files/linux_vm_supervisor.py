#!/usr/bin/env python3
"""Run one disposable QEMU virtual machine per queued GitHub Actions job on a Linux host, supervised by systemd.

A virtual machine is started only while a job that asks for this runner's label is queued. Each cycle registers a just-in-time runner, creates a copy-on-write disk from the template, writes the runner configuration to the guest's seed disk, boots the guest in its own transient systemd unit, waits for that unit to end (the guest powers itself off after its single job) and deletes the disk and the registration.

Isolation: the unit, and not the guest, carries the network filter. QEMU's user-mode network makes every guest connection a socket of the QEMU process, so the unit's IPAddressDeny applies whatever address, route or privilege the guest gives itself. The unit runs as an unprivileged user.

The GitHub calls, the slot accounting and the recovery of what a stopped run left behind are the Tart supervisor's, imported from supervisor.py, which the role installs beside this file.

Usage: linux_vm_supervisor.py --config <settings.json>
"""

from __future__ import annotations

import argparse
import json
import logging
import shutil
import signal
import subprocess
import sys
import urllib.error
import uuid
from dataclasses import dataclass, fields
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import supervisor as base  # noqa: E402

LOG = logging.getLogger("linux-vm-runner")

SEED = """#cloud-config
ssh_pwauth: false
disable_root: true
write_files:
  - path: /run/runner-jit
    permissions: '0600'
    content: {jit}
runcmd:
  - [/usr/local/sbin/run-one-job, /run/runner-jit]
"""
# Memory for QEMU itself beside the guest's own.
QEMU_OVERHEAD_MB = 1024
LIST_SETTINGS = ("machine_args", "denied_networks", "platform_labels")


@dataclass(frozen=True)
class Settings(base.Settings):
    """The Tart supervisor's settings and what a QEMU guest needs beside them, rendered by Ansible as JSON."""

    qemu_bin: str = ""
    machine_args: tuple[str, ...] = ()
    state_dir: str = ""
    vm_user: str = ""
    denied_networks: tuple[str, ...] = ()
    platform_labels: tuple[str, ...] = ()


def load_settings(path: Path) -> Settings:
    """Read settings from path. Raises ValueError, naming the setting, for a file that is not usable: an unknown setting, no slot, an App key that is not there, or no network filter for the guests."""
    values = json.loads(path.read_text())
    unknown = sorted(set(values) - {field.name for field in fields(Settings)})
    if unknown:
        raise ValueError(f"unknown settings: {', '.join(unknown)}")
    settings = Settings(**{key: tuple(value) if key in LIST_SETTINGS else value for key, value in values.items()})
    if settings.slots < 1:
        raise ValueError(f"slots must be at least 1, got {settings.slots}")
    if not settings.denied_networks:
        raise ValueError("denied_networks must not be empty: it is what keeps a job off the host's networks")
    if not Path(settings.key_path).is_file():
        raise ValueError(f"key_path: there is no GitHub App key at {settings.key_path or '(empty)'}")
    return settings


class Qemu:
    """The guests of one host: a directory for each under state_dir/vms, and a transient systemd unit of the same name while it runs."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.vms = Path(settings.state_dir) / "vms"

    def _run(self, *argv: str, check: bool = True) -> subprocess.CompletedProcess[str]:
        return subprocess.run(argv, capture_output=True, text=True, check=check)

    def local_names(self) -> list[str]:
        """Names of every guest with a directory."""
        return sorted(entry.name for entry in self.vms.iterdir() if entry.is_dir()) if self.vms.is_dir() else []

    def create(self, name: str, jit_config: str) -> None:
        """Create name's copy-on-write disk and the seed disk that carries its runner configuration."""
        directory = self.vms / name
        directory.mkdir(parents=True, mode=0o700)
        disk, user_data, meta_data = directory / "disk.qcow2", directory / "user-data", directory / "meta-data"
        self._run("qemu-img", "create", "-q", "-f", "qcow2", "-F", "qcow2", "-b", self.settings.base_image, str(disk), f"{self.settings.disk_gb}G")
        user_data.touch(mode=0o600)
        user_data.write_text(SEED.format(jit=jit_config))
        meta_data.write_text(f"instance-id: {name}\n")
        network = Path(self.settings.state_dir) / "network-config"
        self._run("cloud-localds", "-N", str(network), str(directory / "seed.iso"), str(user_data), str(meta_data))
        user_data.unlink()
        self._run("chown", "-R", f"{self.settings.vm_user}:", str(directory))

    def command(self, name: str) -> list[str]:
        """The command that runs name to completion in its own unit. The runner configuration is on the seed disk and never in an argument."""
        settings, directory = self.settings, self.vms / name
        properties = {
            "SupplementaryGroups": "kvm",
            "Nice": "19",
            "IOSchedulingClass": "idle",
            "CPUWeight": "idle",
            "CPUQuota": f"{settings.cpu * 100}%",
            "MemoryMax": f"{settings.memory_mb + QEMU_OVERHEAD_MB}M",
            "RuntimeMaxSec": str(settings.job_timeout_seconds),
            "NoNewPrivileges": "yes",
            "PrivateTmp": "yes",
            "ProtectSystem": "strict",
            "ProtectHome": "yes",
            "ReadWritePaths": str(directory),
            "IPAddressDeny": " ".join(settings.denied_networks),
        }
        unit = ["systemd-run", "--wait", "--collect", "--quiet", f"--unit={name}", f"--uid={settings.vm_user}"]
        for key, value in properties.items():
            unit += ["-p", f"{key}={value}"]
        guest = [settings.qemu_bin, *settings.machine_args, "-smp", str(settings.cpu), "-m", str(settings.memory_mb)]
        guest += ["-display", "none", "-no-reboot", "-serial", f"file:{directory / 'console.log'}"]
        guest += ["-sandbox", "on,spawn=deny,elevateprivileges=deny,obsolete=deny"]
        guest += ["-drive", f"file={directory / 'disk.qcow2'},if=virtio,cache=unsafe"]
        guest += ["-drive", f"file={directory / 'seed.iso'},if=virtio,format=raw,readonly=on"]
        guest += ["-nic", "user,model=virtio-net-pci,ipv6=off"]
        return [*unit, *guest]

    def run(self, name: str) -> int:
        """Boot name and wait for its unit to end; systemd stops it at the job timeout."""
        return subprocess.run(self.command(name), stdin=subprocess.DEVNULL).returncode

    def stop(self, name: str) -> None:
        self._run("systemctl", "stop", f"{name}.service", check=False)

    def delete(self, name: str) -> None:
        shutil.rmtree(self.vms / name, ignore_errors=True)


class GitHub(base.GitHub):
    """The Tart supervisor's GitHub calls, and whether a job is waiting for this runner."""

    settings: Settings
    # Reading the queue needs this beside the permission that registers a runner.
    extra_permissions = {"actions": "read"}

    @property
    def platform_labels(self) -> list[str]:
        return list(self.settings.platform_labels)

    def job_is_queued(self) -> bool:
        """Whether a queued job of the repository asks for this runner's label."""
        runs_path = f"/repos/{self.settings.organization}/{self.settings.repository}/actions/runs"
        runs = self._request("GET", f"{runs_path}?status=queued&per_page=100")["workflow_runs"]
        assert isinstance(runs, list)
        for run in runs:
            jobs = self._request("GET", f"{runs_path}/{int(run['id'])}/jobs?per_page=100")["jobs"]
            assert isinstance(jobs, list)
            if any(job["status"] == "queued" and self.settings.label in job["labels"] for job in jobs):
                return True
        return False


class Supervisor(base.Supervisor):
    """Runs up to `slots` guests, one job each, and none while no job is waiting."""

    def __init__(self, settings: Settings, qemu: Qemu, github: GitHub, prefix_record: Path | None = None) -> None:
        super().__init__(settings, qemu, github, prefix_record=prefix_record)
        self.qemu = qemu
        self.queue = github

    def cycle(self) -> bool:
        """Run one guest through one job. Return False when no job is waiting or the host has no room."""
        if not self.queue.job_is_queued():
            return False
        name = self.settings.vm_prefix + uuid.uuid4().hex
        if not self._claim(name):
            return False
        runner_id: int | None = None
        try:
            runner_id, jit_config = self.github.generate_jit(name)
            self.qemu.create(name, jit_config)
            LOG.info("%s ended with status %d", name, self.qemu.run(name))
        finally:
            if runner_id is not None:
                try:
                    self.github.remove_runner(runner_id)
                except urllib.error.URLError:
                    LOG.exception("could not remove the registration for %s", name)
            self._delete(name)
            self._release(name)
        return True


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--config", type=Path, required=True, metavar="FILE", help="the settings file the Ansible role writes (supervisor.json)")
    arguments = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        settings = load_settings(arguments.config)
    except (OSError, TypeError, ValueError) as error:
        parser.error(f"cannot use {arguments.config}: {error}")
    supervisor = Supervisor(settings, Qemu(settings), GitHub(settings), prefix_record=arguments.config.with_name("vm-prefixes.json"))
    for signum in (signal.SIGTERM, signal.SIGINT):
        signal.signal(signum, lambda *_: supervisor.stopping.set())
    try:
        supervisor.run()
    except urllib.error.URLError as error:
        # The unit is restarted by systemd, so an outage at start ends here and is tried again.
        sys.exit(f"cannot reach GitHub as App {settings.app_id}, installation {settings.installation_id}: {error}")


if __name__ == "__main__":
    main()
