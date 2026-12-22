"""Tests for the kubeconfig a k3s server gives the host: that a reader of it never finds it missing or half-written while k3s restarts and rewrites its own, through node-entrypoint.sh's publisher on the k3s-kubeconfig volume and the kubeconfig-mirror service's copy to the host, the mode node-entrypoint.sh passes to k3s and gives the published copy, and the directory the cluster role creates for it."""

from __future__ import annotations

import os
import re
import shutil
import stat
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[2]
ROLE = ROOT / "roles" / "github_runner_cluster"
ENTRYPOINT = ROLE / "files" / "k3s" / "node-entrypoint.sh"


def function_source(name: str) -> str:
    """The definition of a shell function in the entrypoint, from its first line to the closing brace at the start of a line."""
    match = re.search(rf"^{name}\(\) \{{\n.*?^\}}\n", ENTRYPOINT.read_text(), re.MULTILINE | re.DOTALL)
    assert match is not None, f"{name} is not defined in node-entrypoint.sh"
    return match.group(0)


def optional_function_source(name: str) -> str:
    """The definition of a shell function in the entrypoint, or nothing when the entrypoint has none by that name."""
    match = re.search(rf"^{name}\(\) \{{\n.*?^\}}\n", ENTRYPOINT.read_text(), re.MULTILINE | re.DOTALL)
    return "" if match is None else match.group(0)


def top_level_assignments() -> str:
    """Every top-level one-line assignment of a lowercase variable to a constant in the entrypoint, the paths among them."""
    return "\n".join(re.findall(r"^[a-z_]+=[^$`(\n]*$", ENTRYPOINT.read_text(), re.MULTILINE))


def server_case() -> str:
    """The server branch of the entrypoint's closing case statement, from the line after `server)` to the line before its `;;`."""
    match = re.search(r"^  server\)\n(.*?)^    ;;\n", ENTRYPOINT.read_text(), re.MULTILINE | re.DOTALL)
    assert match is not None, "no server branch in node-entrypoint.sh"
    return match.group(1)


# Stands in for k3s server, the way it treats its admin kubeconfig on every start: after a while starting up it opens the file for writing, which truncates it, writes it some time later (a CPU-starved host stretches both gaps, the live failure), and only after that does the API answer. The file is --write-kubeconfig's, as in k3s. It then keeps running, as k3s does, until the test has watched long enough.
FAKE_K3S = """#!/bin/sh
out=""
for arg in "$@"; do
  case "$arg" in --write-kubeconfig=*) out="${arg#--write-kubeconfig=}" ;; esac
done
sleep 0.3
: > "$out"
sleep 0.5
printf 'apiVersion: v1\nclusters: []\nusers: [after-restart]\n# complete\n' > "$out"
touch "$STUB/api-ready"
sleep 5
"""

# Stands in for kubectl's `get --raw /readyz`: it answers only once the fake k3s's API answers, and only through a kubeconfig that is whole, as a truncated one cannot name the server or credentials.
FAKE_KUBECTL = """#!/bin/sh
[ "$1" = --kubeconfig ] || exit 2
[ -f "$STUB/api-ready" ] || exit 1
tail -n 1 "$2" | grep -qx '# complete' || exit 1
echo ok
"""

BEFORE_RESTART = "apiVersion: v1\nclusters: []\nusers: [before-restart]\n# complete\n"


class KubeconfigRestartTest(unittest.TestCase):
    """The ARC host's playbook reads the kubeconfig the server's container writes into the host's kubeconfig directory, and k3s restarts often on a starved host: a read in that window failed the run with "Invalid kube-config file. No configuration found"."""

    def setUp(self) -> None:
        self.work = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.work)
        self.stub = self.work / "stub"
        self.stub.mkdir()
        bin_dir = self.work / "bin"
        bin_dir.mkdir()
        for name, source in (("k3s", FAKE_K3S), ("kubectl", FAKE_KUBECTL)):
            (bin_dir / name).write_text(source)
            (bin_dir / name).chmod(0o755)
        self.path = f"{bin_dir}{os.pathsep}{os.environ['PATH']}"
        self.published = self.work / "var" / "lib" / "github-runner-kubeconfig" / "kubeconfig.yaml"
        self.published.parent.mkdir(parents=True)
        # A server that has run before: its kubeconfig is there, whole, when its container restarts.
        self.published.write_text(BEFORE_RESTART)
        self.published.chmod(0o644)

    def restart_script(self) -> str:
        """The server's start as the entrypoint runs it, from the mesh onwards, with the container's absolute paths moved under the test's directory and the mesh's own steps stubbed."""
        script = "\n".join(
            [
                "set -u",
                top_level_assignments(),
                'vpn_auth="name=tailscale,joinKey=example"',
                'mesh_ip="100.64.0.1"',
                'api_port_flags=""',
                'etcd_timing_flags=""',
                'kube_reserved_flags=""',
                'join_url=""',
                # Not a self-hosted bootstrap server, so the case starts k3s itself rather than through supervise_self_hosted.
                'self_hosted_health_url=""',
                'node_taint_flags=""',
                'node_label_flags=""',
                "join_mesh() { :; }",
                "join_host_of() { :; }",
                "wait_for_mesh_host() { :; }",
                "install_tailscale_up_wait() { :; }",
                # The cgroup move needs a cgroup v2 root (test_cluster_k3s_cpu.py tests it).
                "enter_k3s_cgroup() { :; }",
                'set_regrade_flags() { regrade_flags=""; }',
                function_source("mesh_server_args"),
                optional_function_source("publish_kubeconfig"),
                optional_function_source("start_kubeconfig_publisher"),
                server_case(),
            ]
        )
        for container_path in ("/var/lib/github-runner-kubeconfig/", "/var/lib/rancher/", "/usr/local/lib/github-runner-node/"):
            script = script.replace(container_path, f"{self.work}{container_path}")
        return script.replace("/bin/k3s ", "k3s ")

    def test_a_reader_during_a_restart_always_finds_a_whole_kubeconfig_and_then_the_new_one(self) -> None:
        clean = {key: value for key, value in os.environ.items() if not key.startswith("K3S_")}
        settings = {"STUB": str(self.stub), "PATH": self.path}
        (self.work / "var" / "lib" / "rancher" / "k3s").mkdir(parents=True)
        bad_reads: list[str] = []
        stop = threading.Event()

        def read_like_the_playbook() -> None:
            while not stop.is_set():
                try:
                    text = self.published.read_text()
                except FileNotFoundError:
                    bad_reads.append("missing")
                    continue
                if not text.endswith("# complete\n"):
                    bad_reads.append(f"partial: {text!r}")

        reader = threading.Thread(target=read_like_the_playbook)
        reader.start()
        try:
            # start_new_session, so the publisher the entrypoint leaves running behind k3s is stopped with it.
            # Standard error to a file, not a pipe: the publisher holds it open after k3s exits, so a pipe would never reach its end.
            with (self.work / "stderr").open("w") as errors, subprocess.Popen(["/bin/sh", "-c", self.restart_script()], env=clean | settings, start_new_session=True, stderr=errors) as process:
                try:
                    process.wait(timeout=60)
                finally:
                    # The publisher outlives k3s's exit here, as nothing stops the container around it.
                    try:
                        os.killpg(process.pid, 15)
                    except ProcessLookupError:
                        pass
        finally:
            stop.set()
            reader.join()
        self.assertEqual(process.returncode, 0, (self.work / "stderr").read_text())
        self.assertEqual(sorted(set(bad_reads)), [], f"{len(bad_reads)} reads found no whole kubeconfig")
        self.assertIn("after-restart", self.published.read_text(), "the kubeconfig k3s wrote at this start was never published")
        mode = stat.S_IMODE(self.published.stat().st_mode)
        self.assertEqual(mode, 0o644, oct(mode))

    def test_both_ways_a_server_starts_publish_and_neither_removes_the_published_kubeconfig(self) -> None:
        source = ENTRYPOINT.read_text()
        self.assertNotRegex(source, r"rm [^\n]*\$published_kubeconfig")
        for function in ("supervise_self_hosted", None):
            body = function_source(function) if function else server_case()
            with self.subTest(start=function or "server case"):
                self.assertIn("start_kubeconfig_publisher", body)
                self.assertRegex(body, r"/bin/k3s server [^\n]*--write-kubeconfig=\"\$private_kubeconfig\"")
        # The publisher starts once, before the supervisor's loop starts k3s, not once per start.
        loop = function_source("supervise_self_hosted").split("while :; do", 1)
        self.assertIn("start_kubeconfig_publisher", loop[0])
        self.assertNotIn("start_kubeconfig_publisher", loop[1])


def kubeconfig_modes(builder: str) -> list[str]:
    """Return every --write-kubeconfig-mode value in the k3s server arguments the builder sets."""
    script = "\n".join(
        [
            "set -u",
            'vpn_auth="name=tailscale,joinKey=example"',
            'mesh_ip="100.64.0.1"',
            'regrade_flags=""',
            'api_port_flags=""',
            'etcd_timing_flags=""',
            'kube_reserved_flags=""',
            # The bootstrap server's: no join URL.
            'join_url=""',
            function_source(builder),
            builder,
            'printf "%s\\n" "$server_args"',
        ]
    )
    clean = {key: value for key, value in os.environ.items() if not key.startswith("K3S_")}
    result = subprocess.run(["/bin/sh", "-c", script], capture_output=True, text=True, check=True, env=clean)
    return [arg.removeprefix("--write-kubeconfig-mode=") for arg in result.stdout.split() if arg.startswith("--write-kubeconfig-mode=")]


class KubeconfigModeTest(unittest.TestCase):
    def test_every_server_writes_a_kubeconfig_the_host_user_can_read_and_only_its_owner_can_change(self) -> None:
        for builder in ("mesh_server_args", "direct_server_args"):
            with self.subTest(builder=builder):
                modes = kubeconfig_modes(builder)
                self.assertEqual(len(modes), 1, modes)
                # k3s parses the value as octal and passes it to chmod, so it must be permission bits alone.
                mode = int(modes[0], 8)
                self.assertEqual(mode & ~0o777, 0, f"{modes[0]} sets more than permission bits")
                # Where Docker runs the container as root the file is root's, and the role reads it as the connecting user through the bits for others.
                self.assertTrue(mode & stat.S_IRUSR and mode & stat.S_IROTH, f"{modes[0]} is not readable by its owner and by others")
                self.assertEqual(mode & (stat.S_IWGRP | stat.S_IWOTH | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH), 0, f"{modes[0]} lets someone other than its owner write it, or someone execute it")


def mirror_script(work: Path) -> str:
    """The kubeconfig-mirror service's loop, as Compose runs it (each $$ a $), with its two mounts moved under the test's directory."""
    service = yaml.safe_load((ROLE / "files" / "docker-compose.yml").read_text())["services"]["kubeconfig-mirror"]
    assert service["entrypoint"] == ["/bin/sh", "-c"], service["entrypoint"]
    script: str = service["command"][0].replace("$$", "$")
    return script.replace("/published/", f"{work}/published/").replace("/output/", f"{work}/output/")


class KubeconfigMirrorTest(unittest.TestCase):
    """The host reads the mirror's copy, which must be as whole at every moment as the published file it copies."""

    def test_the_mirror_mounts_only_the_published_volume_and_the_host_s_kubeconfig_directory(self) -> None:
        service = yaml.safe_load((ROLE / "files" / "docker-compose.yml").read_text())["services"]["kubeconfig-mirror"]
        self.assertEqual(service["volumes"], ["k3s-kubeconfig:/published:ro", "./kubeconfig:/output"])
        self.assertEqual(service["profiles"], ["server"])
        self.assertEqual(service["network_mode"], "none")

    def test_a_reader_of_the_host_s_copy_always_finds_a_whole_kubeconfig_and_then_the_new_one(self) -> None:
        work = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, work)
        (work / "published").mkdir()
        (work / "output").mkdir()
        host_copy = work / "output" / "kubeconfig.yaml"
        host_copy.write_text(BEFORE_RESTART)
        bad_reads: list[str] = []
        stop = threading.Event()

        def read_like_the_playbook() -> None:
            while not stop.is_set():
                try:
                    text = host_copy.read_text()
                except FileNotFoundError:
                    bad_reads.append("missing")
                    continue
                if not text.endswith("# complete\n"):
                    bad_reads.append(f"partial: {text!r}")

        reader = threading.Thread(target=read_like_the_playbook)
        reader.start()
        with subprocess.Popen(["/bin/sh", "-c", mirror_script(work)], start_new_session=True) as process:
            try:
                for generation in range(3):
                    # As publish_kubeconfig publishes: staged beside the file, then renamed over it.
                    staged = work / "published" / ".kubeconfig.yaml.staged"
                    staged.write_text(f"apiVersion: v1\nusers: [generation-{generation}]\n# complete\n")
                    staged.chmod(0o644)
                    staged.rename(work / "published" / "kubeconfig.yaml")
                    # The mirror passes every 2 seconds, so 5 seconds see at least two passes.
                    for _ in range(50):
                        if f"generation-{generation}" in host_copy.read_text():
                            break
                        time.sleep(0.1)
            finally:
                os.killpg(process.pid, 15)
                stop.set()
                reader.join()
        self.assertEqual(sorted(set(bad_reads)), [], f"{len(bad_reads)} reads found no whole kubeconfig")
        self.assertIn("generation-2", host_copy.read_text(), "the last published kubeconfig never reached the host")
        self.assertEqual(stat.S_IMODE(host_copy.stat().st_mode), 0o644)
        self.assertEqual(sorted(path.name for path in (work / "output").iterdir()), ["kubeconfig.yaml"], "the mirror left a staged file behind")


class KubeconfigDirectoryTest(unittest.TestCase):
    def test_only_the_connecting_user_can_enter_the_kubeconfig_directory(self) -> None:
        tasks: list[dict[str, Any]] = yaml.safe_load((ROLE / "tasks" / "main.yml").read_text())
        task = next(task for task in tasks if task.get("name") == "Create this host's Compose project directory")
        modes = {item["path"]: item["mode"] for item in task["loop"]}
        self.assertEqual(task["ansible.builtin.file"]["path"], "{{ github_runner_cluster_dir }}/{{ item.path }}")
        self.assertEqual(task["ansible.builtin.file"]["mode"], "{{ item.mode }}")
        self.assertEqual(modes["kubeconfig"], "0700")


if __name__ == "__main__":
    unittest.main()
