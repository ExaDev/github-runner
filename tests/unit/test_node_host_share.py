"""Tests that a k3s node's containers depend on no file shared from a macOS host into its container VM.

Colima (and Docker Desktop) share the Mac's home directory into the Linux VM the Docker daemon runs in over virtiofs, and the Compose project directory (github_runner_cluster_dir, ~/.github-runner by default) is under it. When that share hangs, every process that walks a path through it waits in the kernel for an answer that never comes, in uninterruptible sleep: a k3s server whose container bind-mounted its entrypoint, its role directory and its kubeconfig directory from there had its k3s exit and its container stay "running" for over an hour, held by the processes stuck in the share, and its etcd member was lost to the cluster for as long. So no bind mount into the k3s server or agent service may come from the host's home or the project directory, and nothing that runs in either container (the entrypoint, the role's and its services' docker exec commands, the Headscale static pod's host paths) may name a path under one.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path, PurePosixPath
from typing import Any

import jinja2

from cluster_stand_ins import has_compose

ROOT = Path(__file__).resolve().parents[2]
ROLE = ROOT / "roles" / "github_runner_cluster"
FILES = ROLE / "files"
TEMPLATES = ROLE / "templates"

# A macOS host's home and the project directory under it, as the role lays them out on a Colima host.
HOME = PurePosixPath("/Users/runner")
PROJECT_DIR = HOME / ".github-runner"
NODE_SERVICES = ("k3s", "k3s-agent")

# The bind mounts into a node service that may come from the host's home or project directory, by service and target, each with the reason it cannot hang the node. Empty: none may.
ALLOWED_HOST_BINDS: dict[tuple[str, str], str] = {}

# Every Compose file the role merges into the node services, the static ones from files/ and the rendered ones from templates/.
STATIC_OVERRIDES = sorted(path.name for path in FILES.glob("docker-compose.*.yml"))
MESH_OVERRIDE = TEMPLATES / "headscale" / "compose-in-cluster.yml.j2"
# The variables the Headscale override is rendered with: every optional part on (Litestream, embedded DERP), its files where the role puts them by default, under the bootstrap server's project directory. The operator's own Litestream mounts are left at their default, none.
MESH_VARIABLES: dict[str, Any] = {
    "github_runner_cluster_headscale_listen_port": 8080,
    "github_runner_cluster_headscale_derp": "embedded",
    "github_runner_cluster_headscale_host_dir": str(PROJECT_DIR / "headscale"),
    "github_runner_cluster_headscale_litestream": True,
    "github_runner_cluster_headscale_litestream_mounts": [],
}

# The files that say what runs in or against a node container and the paths it reads there: the entrypoint, the scripts that docker exec into it, the role's task files and playbooks, and the templates below, the Headscale static pod's among them, whose host paths are the k3s container's own paths.
SCANNED = [
    FILES / "k3s" / "node-entrypoint.sh",
    *sorted((FILES / "role").glob("*.sh")),
    *sorted((FILES / "regrade").glob("*.sh")),
    # Of the templates, those of the settings that run against a node container and of the Headscale static pod and the Litestream files it runs with inside the k3s container; the hosted Headscale server's Compose file is another project's containers.
    TEMPLATES / "regrade.env.j2",
    TEMPLATES / "role-actuator.env.j2",
    TEMPLATES / "headscale" / "static-pod.yaml.j2",
    *sorted((TEMPLATES / "headscale" / "litestream").glob("*.j2")),
    *sorted((ROLE / "tasks").rglob("*.yml")),
    *sorted((ROOT / "playbooks").glob("*.yml")),
]
ABSOLUTE_PATH = re.compile(r"(?<![\w.$}{-])(/[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*)")


def render_mesh_override(directory: Path) -> Path:
    """Render the Headscale Compose override into directory, as the role writes it on the bootstrap server."""
    environment = jinja2.Environment(undefined=jinja2.StrictUndefined, keep_trailing_newline=True)
    # Ansible's bool filter, for the values the variables above give it.
    environment.filters["bool"] = bool
    rendered = directory / "docker-compose.mesh.yml"
    rendered.write_text(environment.from_string(MESH_OVERRIDE.read_text()).render(**MESH_VARIABLES))
    return rendered


def render_node_services() -> dict[str, Any]:
    """The node services as Docker Compose renders them for a macOS host with every override merged, through docker compose config, which needs no daemon."""
    clean = {key: value for key, value in os.environ.items() if not key.startswith(("DOCKER_", "COMPOSE_", "K3S_", "TAILSCALE_"))}
    env = clean | {
        "K3S_TOKEN": "t",
        "K3S_TLS_SAN_LIST": "n",
        "K3S_VERSION": "v1.34.1-k3s1",
        "TAILSCALE_VERSION": "v1.102.4",
        "K3S_LOG_MAX_SIZE": "100m",
        "K3S_LOG_MAX_FILE": "3",
        "K3S_API_PORT": "6443",
        "K3S_ETCD_LAN_ADDRESS": "192.0.2.1",
    }
    with tempfile.TemporaryDirectory() as directory:
        files = [str(FILES / "docker-compose.yml"), *(str(FILES / name) for name in STATIC_OVERRIDES), str(render_mesh_override(Path(directory)))]
        args = ["docker", "compose", "--project-directory", str(PROJECT_DIR), "--project-name", "example"]
        for file in files:
            args += ["-f", file]
        args += ["--profile", "server", "--profile", "agent", "config", "--format", "json"]
        result = subprocess.run(args, capture_output=True, text=True, check=False, env=env)
    if result.returncode != 0:
        raise AssertionError(f"docker compose config failed: {result.stderr}")
    services: dict[str, Any] = json.loads(result.stdout)["services"]
    return {name: services[name] for name in NODE_SERVICES}


def host_binds(services: dict[str, Any]) -> list[tuple[str, str, str]]:
    """Every bind mount of the node services whose source is under the host's home, as (service, source, target)."""
    found = []
    for name, service in services.items():
        for volume in service.get("volumes", []):
            if volume["type"] == "bind" and PurePosixPath(volume["source"]).is_relative_to(HOME):
                found.append((name, volume["source"], volume["target"]))
    return found


def under(path: str, mount: str) -> bool:
    """Whether path is mount or inside it, by whole path components."""
    return PurePosixPath(path).is_relative_to(PurePosixPath(mount))


@unittest.skipUnless(has_compose(), "needs the Docker Compose CLI, which renders the configuration without a daemon")
class NodeHostShareTest(unittest.TestCase):
    """The node services' mounts, and what runs in their containers, as Compose renders them for a macOS host."""

    services: dict[str, Any]

    @classmethod
    def setUpClass(cls) -> None:
        cls.services = render_node_services()

    def test_no_node_service_bind_mounts_a_path_from_the_host_s_home(self) -> None:
        unexplained = [f"{service}: {source} -> {target}" for service, source, target in host_binds(self.services) if (service, target) not in ALLOWED_HOST_BINDS]
        self.assertEqual(unexplained, [], "these bind mounts come from the share of the host's home into its container VM, so a hang in that share hangs whatever reads them in the node's container")

    def test_every_allowed_bind_still_exists_and_says_why(self) -> None:
        present = {(service, target) for service, _, target in host_binds(self.services)}
        for key, reason in ALLOWED_HOST_BINDS.items():
            self.assertIn(key, present, f"{key} is allowed but no longer mounted; remove it from the allow-list")
            self.assertTrue(reason.strip(), f"{key} is allowed without a reason")

    def test_no_node_service_environment_names_a_path_under_a_host_bind(self) -> None:
        targets = [target for _, _, target in host_binds(self.services)]
        found = []
        for name, service in self.services.items():
            for key, value in (service.get("environment") or {}).items():
                found += [f"{name}: {key}={value}" for target in targets if value and ABSOLUTE_PATH.fullmatch(value) and under(value, target)]
        self.assertEqual(found, [])

    def test_nothing_run_in_a_node_container_names_a_path_under_a_host_bind(self) -> None:
        targets = sorted({target for _, _, target in host_binds(self.services)})
        found = []
        for path in SCANNED:
            for number, line in enumerate(path.read_text().splitlines(), start=1):
                for match in ABSOLUTE_PATH.finditer(line):
                    found += [f"{path.relative_to(ROOT)}:{number}: {match.group(1)} (under {target})" for target in targets if under(match.group(1), target)]
        self.assertEqual(found, [], "a process in the node's container that reads these walks the host share")

    def test_kubectl_in_a_node_container_reads_only_its_own_kubeconfig_or_one_on_standard_input(self) -> None:
        # The kubectl in a node container reads /etc/rancher/k3s/k3s.yaml, which k3s links to the admin kubeconfig on its data volume, unless it is told another file; the only other one any caller passes is the actuator's, on standard input.
        allowed = {"/dev/stdin", "/etc/rancher/k3s/k3s.yaml", '"$KUBECONFIG_PATH"', "$KUBECONFIG_PATH"}
        found = []
        for path in SCANNED:
            text = path.read_text()
            for match in re.finditer(r"docker[^\n]*\bexec\b[^\n]*\bkubectl\b[^\n]*--kubeconfig[ =](\S+)", text):
                if match.group(1) not in allowed:
                    found.append(f"{path.relative_to(ROOT)}: {match.group(0)}")
        self.assertEqual(found, [])


if __name__ == "__main__":
    unittest.main()
