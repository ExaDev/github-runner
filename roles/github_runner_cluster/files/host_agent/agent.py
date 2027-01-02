#!/usr/bin/env python3
"""The host agent: reads this host's published desired state (docs/host-agent.md), runs the role's per-host part against this host in check mode, and records what would change in status.json beside itself and in an annotation on this host's Node. Where this host's install and its published state both set github_runner_cluster_host_agent_apply, it then applies that part, under the fleet-regrade Lease and between health checks; otherwise it applies nothing.

Run as root by launchd or systemd, since its credential is readable by root alone; everything it runs, it runs as the user the role runs as. Before anything else it refuses to run unless its interpreter and its directory, and every directory they are reached through, are root's alone to change; `check-trust` makes the same check for the role before it installs the unit. Python's standard library only.
"""

from __future__ import annotations

import argparse
import ast
import base64
import datetime
import email.utils
import fcntl
import hashlib
import http.client
import importlib.util
import io
import json
import os
import pwd
import re
import secrets
import select
import shutil
import signal
import socket
import ssl
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
import types
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 1
GROUP = "github_runner_cluster"
KUBELET_KUBECONFIG = "/var/lib/rancher/k3s/agent/kubelet.kubeconfig"
RUN_TIMEOUT_SECONDS = 900
REQUEST_TIMEOUT_SECONDS = 30
# The kernel's own bound on the links followed to resolve one path.
MAX_LINKS = 40
MAX_PROBLEMS = 20
# The Lease outlasts the longest apply and the health checks either side of it.
LEASE_SECONDS = 2 * RUN_TIMEOUT_SECONDS
APPLY_SETTING = "github_runner_cluster_host_agent_apply"
RESTART_SETTING = "github_runner_cluster_host_agent_restart"
# Set on this host's Node around a recreate, so that no other host recreates its own while one is under way or has failed.
RESTART_ANNOTATION = "github-runner.exadev.com/host-agent-restart"
# Written before this agent cordons its node, so that it only ever lifts a cordon of its own.
CORDON_MARKER = "cordoned"
# What the marker says: the node is only cordoned; files k3s's container reads are being written; the container is being replaced.
CORDONED, WRITTEN, TOUCHED = "cordoned", "written", "touched"
# The state a recreate in progress brings the node to, kept so that a container the agent was killed over can be started with no API to read the state from.
APPLYING_STATE = "applying.json"
POLL_SECONDS = 15
UPDATE_SETTING = "github_runner_cluster_host_agent_update"
# Where a release is downloaded from. The repository is fixed here, in the installed agent: the cluster names a version, never a source.
RELEASE_URL = "https://github.com/ExaDev/github-runner/releases/download/v{version}/exadev-github_runner-{version}.tar.gz"
# The attestation that the release workflow built it, as a Sigstore bundle, is the asset of the same name with this after it. gh reads a bundle only from a name that ends in .json.
BUNDLE_SUFFIX = ".sigstore.json"
# What has to have built a release for root to run it here: this repository's release workflow, run for the branch this major version is released from. The branch is fixed too, since an update never crosses a major version.
RELEASE_REPOSITORY = "ExaDev/github-runner"
RELEASE_WORKFLOW = "ExaDev/github-runner/.github/workflows/release.yml"
RELEASE_REF = "refs/heads/main"
# gh fetches Sigstore's trusted roots before it verifies, and tries each fetch again.
VERIFY_TIMEOUT_SECONDS = 120
RELEASE_VERSION = re.compile(r"(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)")
# Raised when a release's agent needs something of configuration.json that an older install did not write, so that such a release waits for site.yml.
CONFIGURATION_PROTOCOL = 3
# Every setting of configuration.json this agent cannot run without, as a tuple of literals, since an installed agent reads it from a release's agent before it installs that (refuse_unconfigured). One it can do without is read with get.
CONFIGURATION_KEYS = (
    "annotation",
    "ansible_playbook",
    "api_urls",
    "collection_version",
    "collections_path",
    "docker_environment",
    "gh",
    "home",
    "host",
    "installed_variables",
    "kubectl",
    "lease_name",
    "lease_namespace",
    "namespace",
    "native",
    "node_containers",
    "node_name",
    "path",
    "playbook",
    "project_dir",
    "ready_seconds",
    "runner_wait_seconds",
    "secret",
    "stability_window_seconds",
    "user",
)
# Which settings the role's per-host part takes from the published state, and which stay as the run of site.yml that installed the agent was given them, as a path inside the collection.
SETTINGS_FILE = "roles/github_runner_cluster/files/host_agent_settings.json"
# What a published setting of each shape may be, the whole of it: enough for what it is, and nothing that could name another thing to download or run, or end the line or string a file holds it in.
SETTING_SHAPES = {
    # Every word Ansible reads as one.
    "boolean": re.compile(r"(?i:true|false|yes|no|on|off|y|n|t|f|1|0)"),
    "number": re.compile(r"[0-9]+(\.[0-9]+)?"),
    "quantity": re.compile(r"[0-9]+(\.[0-9]+)?([A-Za-z]{1,3}|%)?"),
    # These three may have space around them, a final line break included, since the role strips them before it judges them.
    "k3s_version": re.compile(r" *v[0-9]+\.[0-9]+\.[0-9]+-k3s[0-9]+\s*"),
    "tailscale_version": re.compile(r" *v[0-9]+\.[0-9]+\.[0-9]+\s*"),
    "address": re.compile(r" *[0-9A-Fa-f:.]+\s*"),
    "node_name": re.compile(r"[a-z0-9]([-a-z0-9.]*[a-z0-9])?"),
    "network_mode": re.compile(r"bridge|host"),
    "step_up": re.compile(r"automatic|manual"),
    "taints": re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]*(=[A-Za-z0-9._-]*)?:(NoSchedule|PreferNoSchedule|NoExecute)"),
}
# The rest of the state is node names, addresses and URLs, which the role writes into files that Compose, a shell or systemd reads.
PLAIN_TEXT = re.compile(r"[A-Za-z0-9 _.,:/@+%~=\[\]-]*")
# A name on a server's certificate, which may also be a wildcard.
CERTIFICATE_NAME = re.compile(r"(\*\.)?" + PLAIN_TEXT.pattern)
# What this agent and the role's per-host part read of another member. How the controller reaches it (its Docker context, its paths) is no concern of this host's.
PEER_FIELDS = ("host", "node_name", "address", "role", "eligible", "native", "etcd_lan_address")
CONTROL_CHARACTER = re.compile(r"[\x00-\x1f\x7f]")
# Far above what the collection's archive holds; a bound on what root will read into memory and write.
MAX_RELEASE_BYTES = 50 * 1024 * 1024
# The task files whose changes an apply makes: files a node's container reads when it is next started or recreated, so writing them restarts nothing.
APPLIED_FILES = frozenset({"project_files.yml", "node_files.yml", "env_file.yml", "node_password.yml"})
# A native node's: the files its k3s unit reads, and the binary.
NATIVE_APPLIED_FILES = frozenset({"config.yml", "k3s_binary.yml", "cgroup_writable_config.yml"})
# The keys of the host's Secret its .env needs; every other one is dropped unread.
ENV_SECRETS = {"k3s-token": "github_runner_cluster_k3s_token", "mesh-join-key": "github_runner_cluster_host_mesh_join_key"}
ETCD_LABEL = "node-role.kubernetes.io/etcd"
# The Node condition k3s sets True on a member that votes; a learner has the label without it.
VOTER_CONDITION = "EtcdIsVoter"
REMOVE_ANNOTATION = "etcd.k3s.cattle.io/remove"
REMOVED_ANNOTATION = "etcd.k3s.cattle.io/removed-node-name"
# The role controller's side of a voter swap (scripts/fleet-role-swap.jq): who holds the Lease for it, what names it on the Lease, and what its steps leave on the Nodes.
SWAP_HOLDER = "fleet-role"
SWAP_ID_ANNOTATION = "github-runner.exadev.com/swap-id"
SWAP_ANNOTATIONS = tuple(f"github-runner.exadev.com/{name}" for name in ("role-swap", "role-step", "snapshot-request", "role-member-gone"))
DESIRED_ROLE_LABEL = "github-runner.exadev.com/desired-role"
LEVEL_LABEL = "github-runner.exadev.com/regrade-level"
# When this agent last brought a voter back, for which the role controller holds its own decisions (scripts/fleet-role.jq).
RESTARTED_ANNOTATION = "github-runner.exadev.com/host-agent-restarted"
# The role actuator's lock on this host, in its STATE_DIR (files/role/fleet-role-actuator-docker.sh).
SWITCH_LOCK = "fleet-role.lock"
# The parts of the role each service of a Docker node is started from; the actuator runs Compose with both.
COMPOSE_READS = frozenset({"project_files.yml", "env_file.yml"})
# Written before an apply and removed after a successful one, so that a failed or killed apply of a desired state is never repeated.
FAILURE_MARKER = "apply-failed.json"
Send = Callable[[str, str, str, str, bytes | None], tuple[Any, ...]]
# How long an apply waits for the cluster to read healthy again, and how often it looks, so that one unanswered read does not mark it failed.
HEALTH_SETTLE_ATTEMPTS = 10
HEALTH_SETTLE_INTERVAL_SECONDS = 30
# The parts of the role (tasks/main.yml) this agent does not evaluate, so that "nothing would change" is never read as "converged".
NOT_EVALUATED_FILES = {
    "native/main.yml": "native nodes",
    "host_prerequisites.yml": "host prerequisites",
    "runtime.yml": "the container runtime's start at boot",
    "topology.yml": "the topology, which the controller works out",
    "role_lease_guard.yml": "the role controller's swap lease, read from the servers",
    "versions.yml": "the group's versions, checked by the controller",
    "running_version.yml": "the running k3s version",
    "etcd_timing.yml": "the group's etcd timing, checked by the controller",
    "network_policy.yml": "the group's NetworkPolicy setting, checked by the controller",
    "voters.yml": "the role controller's settings, checked by the controller",
    "link.yml": "the link's medium, which .env keeps from the last run of site.yml",
    "regrade.yml": "the regrading settings",
    "k3s_token.yml": "the k3s token's presence check",
    "kubelet_settings.yml": "the check of the inventory's kubelet figures",
    "host_network.yml": "a move to the other network, gated on every host of a run",
    "etcd_lan.yml": "the etcd LAN move, which reads and rolls back through peers",
    "colima_size.yml": "a resize of the Colima VM, drained through another server",
    "colima_storage.yml": "a Colima node's storage bound, which .env keeps from the last run of site.yml",
    "compose_files.yml": "the Compose file names",
    "instance_check.yml": "clashes with other Compose projects",
    "fleet_role_move.yml": "the move of the role directory into its volume",
    "docker_role_record.yml": "the recorded role",
    "mesh/main.yml": "the mesh and its join key",
    "start_servers.yml": "the server's containers, started one server at a time",
    "start_agent.yml": "the agent's container",
    "regrade_service.yml": "the regrade service's container, and its removal",
    "role_actuator.yml": "the role actuator's credential and join URLs",
    "host_agent.yml": "this agent's own install",
    "host_agent_stop.yml": "stopping this agent for the length of a run",
    "host_share_retire.yml": "files earlier releases left in the project directory",
    "end_checks.yml": "the end checks",
    "wait_for_api.yml": "the cluster's API",
    "record_deployed_state.yml": "the deployed version annotation",
    "wait_for_nodes.yml": "node readiness",
    "cluster_dns.yml": "cluster DNS",
    "cgroup_writable.yml": "the writable-cgroup RuntimeClass and Node label",
}
NOT_EVALUATED = list(NOT_EVALUATED_FILES.values())


class Terminated(BaseException):
    """The agent was told to stop, as a run of site.yml does before it writes what an apply writes."""


class TerminatedReplacing(Terminated):
    """Told to stop once the node's container was being replaced: the Lease is left to expire, since a member may be away."""


class NoAnswer(OSError):
    """A request through the node's container that got no whole answer. Its message holds nothing that was sent or read."""


class AgentError(Exception):
    """A failure the report states. Its message never holds a value read from a Secret."""


class _Trust:
    """Collects what an unprivileged user could change on the way to a path. Directories already judged are not judged again."""

    def __init__(self, owner: int, lstat: Callable[[str], os.stat_result]) -> None:
        self.owner = owner
        self.lstat = lstat
        self.problems: dict[str, None] = {}
        self.judged: dict[str, os.stat_result] = {}
        self.walked: set[str] = set()

    def _status(self, path: str) -> os.stat_result:
        status = self.judged.get(path)
        if status is None:
            status = self.judged[path] = self.lstat(path)
            if status.st_uid != self.owner:
                self.problems[f"{path} is owned by uid {status.st_uid}, not {self.owner}"] = None
            # A link's own mode grants nothing; who can replace it is its directory's to say.
            if not stat.S_ISLNK(status.st_mode) and status.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
                self.problems[f"{path} is writable by its group or by others"] = None
        return status

    def resolve(self, path: str, required: bool) -> str | None:
        """Judge every component of path, following each link through every component of its target, and return what it resolves to; None when it resolves to nothing. A missing component is a problem only when required: where every directory above it is root's alone, only root can create it."""
        parts = [part for part in os.path.abspath(path).split(os.sep) if part]
        current, links = os.sep, 0
        self._status(current)
        while parts:
            part = parts.pop(0)
            if part == ".":
                continue
            if part == "..":
                current = os.path.dirname(current)
                continue
            candidate = os.path.join(current, part)
            try:
                status = self._status(candidate)
            except FileNotFoundError:
                if required:
                    self.problems[f"{candidate} is missing"] = None
                return None
            except OSError as error:
                self.problems[f"{candidate} cannot be read ({type(error).__name__})"] = None
                return None
            if not stat.S_ISLNK(status.st_mode):
                current = candidate
                continue
            links += 1
            if links > MAX_LINKS:
                self.problems[f"{path} has too many links to follow"] = None
                return None
            target = os.readlink(candidate)
            if os.path.isabs(target):
                current = os.sep
            parts = [step for step in target.split(os.sep) if step] + parts
        return current

    def walk(self, root: str) -> None:
        """Judge everything under root, including what its links lead to."""
        pending = [(root, True)]
        while pending:
            path, required = pending.pop()
            resolved = self.resolve(path, required)
            if resolved is None or resolved in self.walked or not stat.S_ISDIR(self.judged.get(resolved, self.lstat(resolved)).st_mode):
                continue
            self.walked.add(resolved)
            try:
                with os.scandir(resolved) as entries:
                    pending.extend((entry.path, False) for entry in entries)
            except OSError as error:
                self.problems[f"{resolved} cannot be listed ({type(error).__name__})"] = None


def untrusted(trees: Sequence[str] = (), paths: Sequence[str] = (), owner: int = 0, lstat: Callable[[str], os.stat_result] = os.lstat) -> list[str]:
    """Return why someone other than owner could change what is at paths, or anything under trees: an entry or an ancestor, following links, that owner does not own or that its group or others may write, or that is missing. Empty when nothing can."""
    trust = _Trust(owner, lstat)
    for path in paths:
        trust.resolve(path, required=True)
    for tree in trees:
        trust.walk(tree)
    return list(trust.problems)


def refuse_untrusted(trees: Sequence[str], paths: Sequence[str]) -> None:
    """Exit with status 1, naming what is wrong, unless only root can change trees and paths."""
    problems = untrusted(trees=trees, paths=paths)
    if problems:
        more = f" (and {len(problems) - MAX_PROBLEMS} more)" if len(problems) > MAX_PROBLEMS else ""
        sys.exit(f"Refusing to run: what root would run can be changed by another user. {'; '.join(problems[:MAX_PROBLEMS])}{more}.")


def check_trust(arguments: Sequence[str]) -> int:
    """The role's provisioning check: status 1 unless only root can change every --tree and --path."""
    parser = argparse.ArgumentParser(prog="agent.py check-trust")
    parser.add_argument("--tree", action="append", default=[])
    parser.add_argument("--path", action="append", default=[])
    options = parser.parse_args(arguments)
    refuse_untrusted(options.tree, options.path)
    return 0


def hand_over(directory: Path, files: Sequence[Path], uid: int, gid: int) -> None:
    """Give files and then their directory to uid. The directory goes last: once it is theirs they could swap a file for a link, and root would give them what it leads to."""
    for path in (*files, directory):
        os.chown(path, uid, gid, follow_symlinks=False)


def read_records(path: Path) -> list[dict[str, Any]]:
    """Return the callback's records, which the role's user wrote, never following a link they could have put in their place."""
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except FileNotFoundError:
        return []
    with os.fdopen(descriptor) as handle:
        records: list[dict[str, Any]] = json.load(handle)
    return records


def read_credential(path: Path, owner: int = 0) -> dict[str, str]:
    """Return the token and CA from path, refusing a file another user than owner holds or anyone else can read."""
    status = path.stat()
    if status.st_uid != owner:
        raise AgentError(f"{path} is not owned by uid {owner}")
    if status.st_mode & 0o077:
        raise AgentError(f"{path} is readable by others; it must be mode 0600")
    credential = json.loads(path.read_text())
    return {"token": str(credential["token"]), "ca": str(credential["ca"])}


def https_send(method: str, url: str, token: str, ca: str, body: bytes | None = None) -> tuple[int, bytes, str]:
    """Return the status, body and Date header of a request of url with the bearer token, trusting only ca (base64 PEM). A status that reports an error is returned, not raised; OSError means no answer."""
    context = ssl.create_default_context(cadata=base64.b64decode(ca).decode())
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json", **({"Content-Type": "application/json"} if body is not None else {})}
    request = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, context=context, timeout=REQUEST_TIMEOUT_SECONDS) as response:
            return response.status, response.read(), response.headers.get("Date", "")
    except urllib.error.HTTPError as error:
        return error.code, error.read(), error.headers.get("Date", "")


class _Tunnel(http.client.HTTPSConnection):
    """An HTTPS connection carried by the standard streams of a command. TLS ends here, so the command sees neither the token nor the answer."""

    def __init__(self, host: str, port: int, ca: str, command: Sequence[str], environment: Mapping[str, str], identity: Mapping[str, Any]) -> None:
        self.context = ssl.create_default_context(cadata=base64.b64decode(ca).decode())
        super().__init__(host, port, context=self.context, timeout=REQUEST_TIMEOUT_SECONDS)
        self.command, self.environment, self.identity = command, environment, dict(identity)
        self.process: subprocess.Popen[bytes] | None = None

    def connect(self) -> None:
        ours, theirs = socket.socketpair()
        ours.settimeout(REQUEST_TIMEOUT_SECONDS)
        with theirs:
            self.process = subprocess.Popen(self.command, stdin=theirs.fileno(), stdout=theirs.fileno(), stderr=subprocess.DEVNULL, env=self.environment, cwd="/", **self.identity)
        self.sock = self.context.wrap_socket(ours, server_hostname=self.host)

    def finish(self) -> None:
        """Close the connection and end the command. Not part of close, which http.client calls as soon as it has the headers of an answer that ends the connection, with the body still to come."""
        self.close()
        if self.process is not None:
            self.process.kill()
            self.process.wait()


class Route:
    """Sends requests as https_send does and, to a server that does not answer directly, through the node's container: a Docker host need not be on the mesh, since Tailscale runs in that container. A server once reached so is not tried directly again."""

    def __init__(self, configuration: Mapping[str, Any], direct: Send = https_send, tunnel: Callable[..., tuple[Any, ...]] | None = None, find: Callable[[], str] | None = None) -> None:
        self.configuration, self.direct = configuration, direct
        self.tunnel = tunnel or self._through
        self.find = find or (lambda: node_container(configuration))
        self.tunnelled: set[str] = set()

    def __call__(self, method: str, url: str, token: str, ca: str, body: bytes | None = None) -> tuple[Any, ...]:
        server = urllib.parse.urlsplit(url).netloc
        if server not in self.tunnelled:
            try:
                return self.direct(method, url, token, ca, body)
            except OSError:
                if not self.configuration["node_containers"]:
                    raise
        container = self.find()
        if not container:
            raise NoAnswer("no direct connection, and no node container to go through")
        answer = self.tunnel(container, method, url, token, ca, body)
        self.tunnelled.add(server)
        return answer

    def _through(self, container: str, method: str, url: str, token: str, ca: str, body: bytes | None = None) -> tuple[int, bytes, str]:
        parts = urllib.parse.urlsplit(url)
        host, port = parts.hostname or "", parts.port or 443
        command = ["docker", "exec", "--interactive", container, "tailscale", "nc", host, str(port)]
        connection = _Tunnel(host, port, ca, command, _environment(self.configuration), _as_user(self.configuration))
        try:
            connection.request(method, parts.path, body=body, headers={"Authorization": f"Bearer {token}", "Accept": "application/json", "Connection": "close", **({"Content-Type": "application/json"} if body is not None else {})})
            response = connection.getresponse()
            return response.status, response.read(), response.headers.get("Date", "")
        except http.client.HTTPException as error:
            raise NoAnswer(f"through {container}: {type(error).__name__}") from error
        finally:
            connection.finish()


def https_get(url: str, token: str, ca: str, send: Send = https_send) -> bytes:
    """Return the body of a GET of url, as send makes it; OSError when it did not answer 200."""
    status, body = send("GET", url, token, ca, None)[:2]
    if status != 200:
        raise OSError(f"HTTP {status}")
    return bytes(body)


def read_state(configuration: Mapping[str, Any], credential: Mapping[str, str], fetch: Callable[[str, str, str], bytes] = https_get) -> tuple[dict[str, Any], dict[str, str]]:
    """Return state.json and the ENV_SECRETS from this host's own Secret, through the first API that answers. The Secret's other keys are dropped unread."""
    failures = []
    for base in configuration["api_urls"]:
        url = f"{base}/api/v1/namespaces/{configuration['namespace']}/secrets/{configuration['secret']}"
        try:
            body = fetch(url, credential["token"], credential["ca"])
        except (OSError, ssl.SSLError) as error:
            failures.append(f"{base}: {type(error).__name__}")
            continue
        data = json.loads(body)["data"]
        document: dict[str, Any] = json.loads(base64.b64decode(data["state.json"]))
        if document.get("schema_version") != SCHEMA_VERSION:
            raise AgentError("the published state has a schema this agent does not read")
        if document.get("host") != configuration["host"] or document.get("node_name") != configuration["node_name"]:
            raise AgentError("the published state is for another host")
        return document, {key: base64.b64decode(data[key]).decode() for key in ENV_SECRETS if key in data}
    raise AgentError(f"no API answered for this host's Secret ({'; '.join(failures)})")


def _shaped(value: Any, shape: str) -> bool:
    """Whether value is one a published setting of shape may have; an empty string leaves the setting unset, and so does null where the setting is a boolean."""
    if value == "" or (value is None and shape == "boolean"):
        return True
    if shape == "taints":
        return isinstance(value, list) and all(isinstance(item, str) and SETTING_SHAPES[shape].fullmatch(item) for item in value)
    return isinstance(value, (str, int, float)) and SETTING_SHAPES[shape].fullmatch(str(value)) is not None


def _texts(value: Any) -> Iterator[str]:
    """Every string in value, keys included."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, Mapping):
        for key, item in value.items():
            yield key
            yield from _texts(item)
    elif isinstance(value, list):
        for item in value:
            yield from _texts(item)


def _written(document: Mapping[str, Any]) -> dict[str, Any]:
    """Return the parts of document, other than its variables, whose text the role may write into a file and that is plain text. Inventory names are left out: a member may have any, and the role only looks members up by them."""
    cluster = dict(document["cluster"])
    cluster.pop("bootstrap", None)
    if "headscale" in cluster:
        cluster["headscale"] = cluster["headscale"]["url"]
    node = {key: value for key, value in document["node"].items() if key != "tls_sans"}
    return {**{key: value for key, value in document.items() if key not in ("variables", "host")}, "node": node, "cluster": cluster, "peers": [{key: value for key, value in peer.items() if key != "host"} for peer in document["peers"]]}


def accept_settings(document: Mapping[str, Any], configuration: Mapping[str, Any], secrets: Mapping[str, str] | None = None) -> dict[str, Any]:
    """Return document with only the variables the role may be run with, and only what it reads of other members, so that whoever can write the published state cannot choose what root downloads or runs here.

    A setting SETTINGS_FILE calls published is taken when it has its shape. Any other value of it, and every setting the file calls installed (a download address, a checksum, an image, a path, a unit or a container), is taken only as the run of site.yml that installed the agent was given it. A variable the file does not name is left out: the role's per-host part reads none, and it could be one of Ansible's own or a fact the role works out. Whether the node is native is the install's to say too. run_play makes this check again, so that no run of the role goes round it.

    :raises AgentError: naming the settings, never a value, when one differs from the install's or the state holds text that has no place in it.
    """
    settings = json.loads((Path(configuration["collections_path"]) / "ansible_collections" / "exadev" / "github_runner" / SETTINGS_FILE).read_text())
    published, installed = document["variables"], configuration["installed_variables"]
    missing = object()
    refused = [name for name in settings["installed"] if published.get(name, missing) != installed.get(name, missing)]
    refused += [name for name, shape in settings["published"].items() if name in published and not _shaped(published[name], shape) and published[name] != installed.get(name, missing)]
    if document["node"]["native"] is not configuration["native"]:
        refused.append("github_runner_cluster_node_mode")
    if refused:
        raise AgentError(f"only a run of site.yml on this host changes these settings, which the published state has otherwise: {', '.join(sorted(set(refused)))}")
    document = {**document, "peers": [{key: peer[key] for key in PEER_FIELDS if key in peer} for peer in document["peers"]]}
    plain = all(PLAIN_TEXT.fullmatch(text) for text in _texts(_written(document)))
    if not plain or not all(CERTIFICATE_NAME.fullmatch(text) for text in _texts(document["node"]["tls_sans"])):
        raise AgentError("the published state holds characters no name, address or URL in it has")
    unreadable = [key for key, value in (secrets or {}).items() if CONTROL_CHARACTER.search(value.removesuffix("\n"))]
    if unreadable:
        raise AgentError(f"the published state holds more than one line in {', '.join(unreadable)}")
    return {**document, "variables": {name: value for name, value in published.items() if name in settings["published"] or name in settings["installed"]}}


def _unsafe(value: Any) -> Any:
    """Mark every string so that Ansible takes it literally: the controller has already evaluated each setting."""
    if isinstance(value, str):
        return {"__ansible_unsafe": value}
    if isinstance(value, list):
        return [_unsafe(item) for item in value]
    if isinstance(value, dict):
        return {key: _unsafe(item) for key, item in value.items()}
    return value


# The parts of tasks/native/main.yml the agent does not evaluate, so that "nothing would change" is never read as "converged".
NATIVE_NOT_EVALUATED_FILES = {
    "topology.yml": "the topology, which the controller works out",
    "role_lease_guard.yml": "the role controller's swap lease, read from the servers",
    "etcd_timing.yml": "the group's etcd timing, checked by the controller",
    "network_policy.yml": "the group's NetworkPolicy setting, checked by the controller",
    "voters.yml": "the role controller's settings, checked by the controller",
    "versions.yml": "the group's versions, checked by the controller",
    "api_port.yml": "the group's API port, checked by the controller",
    "mesh/main.yml": "the mesh and its join key",
    "native/version_check.yml": "the k3s version against what the cluster runs",
    "native/role.yml": "the choice of a server's role, which reads other servers",
    "regrade.yml": "the regrading settings",
    "native/tailscale.yml": "the Tailscale package and login",
    "host_prerequisites.yml": "host prerequisites",
    "native/binfmt.yml": "the binfmt_misc handlers",
    "native/service.yml": "the units' state and restarts",
    "native/cgroup_writable_node.yml": "the writable-cgroup RuntimeClass and Node label",
    "native/regrade_service.yml": "the fleet-regrade unit",
    "role_actuator.yml": "the role actuator's watcher",
    "host_agent.yml": "this agent's own install",
    "host_agent_stop.yml": "stopping this agent for the length of a run",
}


def inventory(document: Mapping[str, Any]) -> dict[str, Any]:
    """Return an inventory holding this host alone, so that no task can be delegated to another one. Modules run with the interpreter running the play, the agent's own, never one discovered on the PATH."""
    variables = {**_unsafe(document["variables"]), "ansible_connection": "local", "ansible_python_interpreter": "{{ ansible_playbook_python }}"}
    if document["node"]["native"]:
        # The agent already is root, which a native node's files need; sudo would only add a way to fail.
        variables["ansible_become"] = False
    return {GROUP: {"hosts": {document["host"]: variables}}}


def extra_variables(document: Mapping[str, Any], apply: bool = False, secrets: Mapping[str, str] | None = None, restart: bool = False, part: str = "") -> dict[str, Any]:
    applying = {"github_runner_cluster_host_agent_applying": True} if apply else {}
    given = {ENV_SECRETS[key]: _unsafe(value) for key, value in (secrets or {}).items()}
    restarting = {"github_runner_cluster_host_agent_restarting": True} if restart else {}
    chosen = {"github_runner_cluster_host_agent_part": part or ("host_part_native.yml" if document["node"]["native"] else "host_part.yml")}
    return {"github_runner_cluster_host_state": _unsafe(dict(document)), **applying, **restarting, **chosen, **given}


def ansible_command(configuration: Mapping[str, Any], hosts: Path, extra: Path, apply: bool = False) -> list[str]:
    """Return the only command the agent runs the role with. --check is part of it unless apply, which only run_play's caller decides."""
    return [str(configuration["ansible_playbook"]), *([] if apply else ["--check"]), "--inventory", str(hosts), str(configuration["playbook"]), "--extra-vars", f"@{extra}"]


def _as_user(configuration: Mapping[str, Any]) -> dict[str, Any]:
    """Return the arguments that make subprocess run as the role's user: none when already that user."""
    user = pwd.getpwnam(configuration["user"])
    if user.pw_uid == os.geteuid():
        return {}
    # macOS lists more groups for a user than setgroups takes, and subprocess refuses the lot; the primary group comes first.
    groups = os.getgrouplist(user.pw_name, user.pw_gid)[: os.sysconf("SC_NGROUPS_MAX")]
    return {"user": user.pw_uid, "group": user.pw_gid, "extra_groups": groups}


def _environment(configuration: Mapping[str, Any]) -> dict[str, str]:
    return {
        "HOME": configuration["home"],
        "USER": configuration["user"],
        "LOGNAME": configuration["user"],
        "PATH": configuration["path"],
        # Ansible refuses a locale the host has not generated. A Linux server need not have any language's, and C.UTF-8 is built into glibc.
        "LANG": "en_US.UTF-8" if sys.platform == "darwin" else "C.UTF-8",
        **configuration["docker_environment"],
    }


def summarise(document: Mapping[str, Any], records: Sequence[Mapping[str, Any]], returncode: int) -> dict[str, Any]:
    """Return the report for a run from the callback's records, which hold task names and outcomes, never results."""
    own = {None, "", "localhost", document["host"]}
    failed = [f"delegated to another host: {record['task']}" for record in records if record["delegate_to"] not in own]
    failed += [record["task"] for record in records if record["failed"]]
    if returncode != 0 and not failed:
        failed = ["the evaluation did not complete"]
    would_change = [record["task"] for record in records if record["changed"]]
    result = "failed" if failed else "would_change" if would_change else "no_change_in_evaluated_parts"
    return _report(document, result, would_change=list(dict.fromkeys(would_change)), failed=list(dict.fromkeys(failed)))


def _report(document: Mapping[str, Any], result: str, would_change: Sequence[str] = (), failed: Sequence[str] = ()) -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "checked_at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
        "collection_version": document.get("collection_version"),
        "result": result,
        "would_change": list(would_change),
        "failed": list(failed),
        "not_evaluated": list(NATIVE_NOT_EVALUATED_FILES.values()) if document.get("node", {}).get("native") else NOT_EVALUATED,
    }


def run_play(document: Mapping[str, Any], configuration: Mapping[str, Any], check: bool, extra_environment: Mapping[str, str] | None = None, secrets: Mapping[str, str] | None = None, restart: bool = False, part: str = "") -> tuple[list[dict[str, Any]], int]:
    """Run the per-host part for the published state, in check mode unless check is False, and return the callback's records and the exit status.

    :raises AgentError: when document is not one accept_settings takes; nothing has run.
    :raises subprocess.TimeoutExpired: after killing the run's whole process group, so that nothing of it goes on writing.
    """
    document = accept_settings(document, configuration, secrets)
    work = Path(tempfile.mkdtemp(prefix="github-runner-host-agent-"))
    try:
        hosts, extra, records = work / "inventory.json", work / "extra.json", work / "records.json"
        hosts.write_text(json.dumps(inventory(document)))
        extra.touch(mode=0o600)
        extra.write_text(json.dumps(extra_variables(document, apply=not check, secrets=secrets, restart=restart, part=part)))
        identity = _as_user(configuration)
        if identity:
            hand_over(work, [hosts, extra], identity["user"], identity["group"])
        environment = {
            **_environment(configuration),
            "ANSIBLE_COLLECTIONS_PATH": configuration["collections_path"],
            "ANSIBLE_CALLBACK_PLUGINS": str(Path(__file__).resolve().parent / "callback_plugins"),
            "ANSIBLE_CALLBACKS_ENABLED": "host_agent_report",
            "ANSIBLE_LOCAL_TEMP": str(work / "ansible"),
            "HOST_AGENT_RECORDS": str(records),
            **(extra_environment or {}),
        }
        # The output is discarded: it can quote values, and the callback records all the report needs.
        process = subprocess.Popen(ansible_command(configuration, hosts, extra, apply=not check), env=environment, cwd=work, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True, **identity)
        try:
            returncode = process.wait(timeout=RUN_TIMEOUT_SECONDS)
        finally:
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait()
        return read_records(records), returncode
    finally:
        shutil.rmtree(work, ignore_errors=True)


def check(document: Mapping[str, Any], configuration: Mapping[str, Any], extra_environment: Mapping[str, str] | None = None, secrets: Mapping[str, str] | None = None) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Run the per-host part in check mode for the published state, and return the report and the callback's records."""
    if document["node"]["native"] and document["node"]["inventory_role"] != "agent":
        return _report(document, "unsupported"), []
    if document["collection_version"] != configuration["collection_version"]:
        return _report(document, "version_mismatch"), []
    records, returncode = run_play(document, configuration, check=True, extra_environment=extra_environment, secrets=secrets)
    return summarise(document, records, returncode), records


def evaluate(document: Mapping[str, Any], configuration: Mapping[str, Any], extra_environment: Mapping[str, str] | None = None) -> dict[str, Any]:
    """Return check's report alone."""
    return check(document, configuration, extra_environment)[0]


def apply_enabled(configuration: Mapping[str, Any], document: Mapping[str, Any]) -> bool:
    """Whether to apply: both the install on this host and its published state set it, each as a boolean, so either alone turns it off."""
    return configuration.get("apply") is True and document.get("variables", {}).get(APPLY_SETTING) is True


def apply_blockers(document: Mapping[str, Any], records: Sequence[Mapping[str, Any]]) -> list[str]:
    """Return why this host must be left to a run of site.yml, one sentence each: it needs a step that reads or acts through other hosts, or one an apply does not make."""
    variables, node = document["variables"], document["node"]
    changed = {record["file"] for record in records if record["changed"]}
    blockers = []
    if node["native"]:
        # A native worker's files are its own: what moves etcd or a Docker host's network is not its concern.
        if node["inventory_role"] != "agent":
            blockers.append("a native server is switched and restarted only by a run of site.yml")
        if "headscale" in document:
            blockers.append("this host runs the Headscale server or standby, which the mesh step sets up across hosts")
        if "host_part_native.yml" in changed:
            blockers.append("the writable-cgroup runtime is removed only by a run of site.yml, which takes the Node's label off first")
        return blockers
    if "headscale" in document:
        blockers.append("this host runs the Headscale server or standby, which the mesh step sets up across hosts")
    if variables.get("github_runner_cluster_etcd_lan_address") or any(peer.get("etcd_lan_address") for peer in document["peers"]):
        blockers.append("etcd uses LAN addresses, which are moved and rolled back through peers")
    if "host_network_check.yml" in changed:
        blockers.append("the node would move to the other network, which is judged from every host")
    if "colima_size_check.yml" in changed:
        blockers.append("the Colima VM would be resized, which drains through another server")
    if str(variables.get("github_runner_cluster_colima_memory_reserved_gib") or "") and not variables.get("github_runner_cluster_colima_memory_gib"):
        blockers.append("the Colima VM's memory is derived from what the host's other workloads need, which the published state does not name")
    if "regrade_files.yml" in changed:
        blockers.append("the regrade service's files would change, and only a run of site.yml restarts the service to read them")
    if "host_part.yml" in changed:
        blockers.append("the role directory has still to be moved into its volume")
    if "role_actuator_files.yml" in changed:
        blockers.append("the role actuator's files would change, and only a run of site.yml restarts it to read them")
    return blockers


def controlled(document: Mapping[str, Any]) -> bool:
    """Whether the role controller may switch this Docker host, so that its role actuator runs there and starts k3s from the same files."""
    node = document["node"]
    return bool(document["cluster"].get("role_controller")) and not node["native"] and (node["eligible"] or node["inventory_role"] == "server")


def _labels(node: Mapping[str, Any]) -> Mapping[str, Any]:
    return node["metadata"].get("labels") or {}


def _annotations(node: Mapping[str, Any]) -> Mapping[str, Any]:
    return node["metadata"].get("annotations") or {}


def swap_marks(nodes: Sequence[Mapping[str, Any]]) -> list[str]:
    """Return why a voter swap, or the removal of an etcd member, is or may be under way, from what its steps leave on the Nodes."""
    return [f"a voter swap or member removal is under way on {node['metadata']['name']}" for node in nodes if any(_annotations(node).get(key) for key in (*SWAP_ANNOTATIONS, REMOVE_ANNOTATION))]


def role_refusals(document: Mapping[str, Any], nodes: Sequence[Mapping[str, Any]], recorded: Mapping[str, str], running: str) -> list[str]:
    """Return why the role this host runs is not settled, one sentence each. recorded is what SwitchLock read on the host, running the role of the container that runs. The role file decides for an eligible host, and the inventory for any other."""
    role = recorded["role"] if document["node"]["eligible"] else document["node"]["inventory_role"]
    if role not in ("server", "agent"):
        return ["this host's role file names no role"]
    reasons = []
    if running != role:
        reasons.append(f"this host is to run as {role}, but its {running} container runs")
    own = next((node for node in nodes if node["metadata"]["name"] == document["node_name"]), None)
    labels = {} if own is None else _labels(own)
    if (labels.get(ETCD_LABEL) == "true") != (role == "server"):
        reasons.append(f"this host is to run as {role}, which its Node's etcd label does not agree with")
    if labels.get(DESIRED_ROLE_LABEL, role) != role:
        reasons.append(f"this host is to run as {role}, but its Node asks for {labels[DESIRED_ROLE_LABEL]}")
    if recorded["tombstone"] != "no":
        reasons.append("this host's etcd member was removed, and its demotion is not finished")
    if role == "server" and recorded["datastore"] != "yes":
        reasons.append("this server has no datastore, so k3s would not start as the member it is")
    if role == "agent" and recorded["datastore"] != "no":
        reasons.append("this agent still holds a server's datastore, so its demotion is not finished")
    return reasons


def voter_refusals(document: Mapping[str, Any], nodes: Sequence[Mapping[str, Any]], member: Mapping[str, Any]) -> list[str]:
    """Return why taking this voter away could cost etcd its quorum, one sentence each: a member that does not vote, too few voters, one below full level, or a membership that this member's own etcd (member, as NodeShell.etcd reads it) sees differently."""
    reasons, voters = [], []
    for node in nodes:
        name = node["metadata"]["name"]
        if _labels(node).get(ETCD_LABEL) != "true":
            continue
        conditions = node.get("status", {}).get("conditions") or []
        if _annotations(node).get(REMOVED_ANNOTATION) or not any(c.get("type") == VOTER_CONDITION and c.get("status") == "True" for c in conditions):
            reasons.append(f"{name} is an etcd member that does not vote")
            continue
        voters.append(name)
        if _labels(node).get(LEVEL_LABEL):
            reasons.append(f"voter {name} is at regrade level {_labels(node)[LEVEL_LABEL]}")
    if document["cluster"].get("role_controller"):
        target = str(document["cluster"].get("voters"))
        if target != str(len(voters)):
            reasons.append(f"there are {len(voters)} voters, not the target {target}")
    # A majority of two is both, so taking either away stops etcd. A single server has no quorum to keep.
    if len(voters) == 2:
        reasons.append("there are two voters, which are both needed for quorum")
    if not member["has_leader"]:
        reasons.append("this server's etcd has no leader")
    if member["is_learner"]:
        reasons.append("this server's etcd is a learner")
    if member["known_members"] != len(voters):
        reasons.append(f"etcd lists {member['known_members']} members, not the {len(voters)} voters")
    if member["active_peers"] != len(voters) - 1:
        reasons.append(f"this server's etcd is connected to {member['active_peers']} of the {len(voters) - 1} other voters")
    return reasons


def _guard(configuration: Mapping[str, Any], name: str = "cluster_guard") -> Any:
    """Return a filter module of the installed collection, whose Lease protocol and version rules the role follows. The agent's Python has no Ansible, of which they need only an exception class."""
    path = Path(configuration["collections_path"]) / "ansible_collections" / "exadev" / "github_runner" / "plugins" / "filter" / f"{name}.py"
    # Asked once: find_spec refuses the stand-in an earlier call has put in place.
    if "ansible" not in sys.modules and importlib.util.find_spec("ansible") is None:
        errors = types.ModuleType("ansible.errors")
        errors.AnsibleFilterError = ValueError  # type: ignore[attr-defined]
        sys.modules.setdefault("ansible", types.ModuleType("ansible"))
        sys.modules.setdefault("ansible.errors", errors)
    spec = importlib.util.spec_from_file_location(f"host_agent_{name}", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Cluster:
    """What an apply needs of the cluster, with this host's ServiceAccount token: the fleet-regrade Lease, the Node list and each voter's etcd check."""

    def __init__(self, document: Mapping[str, Any], configuration: Mapping[str, Any], credential: Mapping[str, str], send: Send = https_send) -> None:
        self.document, self.configuration, self.credential, self.send = document, configuration, credential, send
        self.unanswered = self.unread = ""

    def _request(self, method: str, path: str, body: Mapping[str, Any] | None = None) -> tuple[int, bytes]:
        """Return the answer of the first API that gives one; status 0 when none does, with why in self.unanswered."""
        failures = []
        for base in self.configuration["api_urls"]:
            try:
                status, answer = self.send(method, base + path, self.credential["token"], self.credential["ca"], None if body is None else json.dumps(body).encode())[:2]
                return status, answer
            except OSError as error:
                failures.append(f"{base}: {type(error).__name__}{f' ({error})' if isinstance(error, NoAnswer) else ''}")
        self.unanswered = "; ".join(failures)
        return 0, b""

    def _unread(self, status: int) -> str:
        return f"the cluster's nodes could not be read ({f'HTTP {status}' if status else self.unanswered})"

    def _lease_path(self, name: str = "") -> str:
        namespace = self.configuration["lease_namespace"]
        return f"/apis/coordination.k8s.io/v1/namespaces/{namespace}/leases" + (f"/{name}" if name else "")

    def _lease_read(self) -> dict[str, Any]:
        """Return the Lease as a command result, the shape cluster_guard's filters read."""
        status, body = self._request("GET", self._lease_path(self.configuration["lease_name"]))
        if status == 200:
            return {"rc": 0, "stdout": body.decode()}
        return {"rc": 1, "stderr": "Error from server (NotFound)" if status == 404 else f"the API server answered HTTP {status}" if status else "no API answered"}

    def _lease_write(self, verb: str, manifest: Mapping[str, Any]) -> bool:
        """Write the Lease; False when the API refused, as it does when the Lease changed since it was read."""
        path = self._lease_path() if verb == "create" else self._lease_path(self.configuration["lease_name"])
        status, _ = self._request("POST" if verb == "create" else "PUT", path, manifest)
        return status in (200, 201)

    def _held_by(self, read: Mapping[str, Any]) -> tuple[str, bool]:
        """Return who last held the Lease read, and whether it is a voter swap's."""
        lease = json.loads(read["stdout"]) if read["rc"] == 0 else {}
        holder = str((lease.get("spec") or {}).get("holderIdentity") or "")
        annotations = (lease.get("metadata") or {}).get("annotations") or {}
        return holder, holder == SWAP_HOLDER or bool(annotations.get(SWAP_ID_ANNOTATION))

    def abandoned(self, prefix: str) -> str:
        """Return the holder of a Lease an earlier run of this host's agent left, whose holders begin with prefix, or ""."""
        holder, _ = self._held_by(self._lease_read())
        return holder if holder.startswith(prefix) else ""

    def claim(self, holder: str, seconds: int = LEASE_SECONDS) -> str:
        """Take the Lease as holder, and return "" when taken, else why not. One the role controller took for a voter swap is never taken, even expired: it runs out while the controller is down, with the swap still to be finished."""
        now = datetime.datetime.now(datetime.timezone.utc).timestamp()
        read = self._lease_read()
        if self._held_by(read)[1]:
            return f"the {self.configuration['lease_name']} Lease is a voter swap's"
        claim = _guard(self.configuration).cluster_lease_claim(read, holder, now, seconds, self.configuration["lease_name"], self.configuration["lease_namespace"])
        if claim["state"] == "held":
            return f"the {self.configuration['lease_name']} Lease is held by {claim['holder']}"
        if not claim["verb"]:
            return f"the {self.configuration['lease_name']} Lease cannot be read ({claim['problem']})"
        # A write whose answer was lost may still have been made.
        if not self._lease_write(claim["verb"], claim["manifest"]) and self._held_by(self._lease_read())[0] != holder:
            return f"the {self.configuration['lease_name']} Lease could not be taken"
        return ""

    def release(self, holder: str) -> None:
        """Give the Lease back if holder still has it. One that cannot be written is left to expire."""
        released = _guard(self.configuration).cluster_lease_release(self._lease_read(), holder)
        if released["verb"]:
            self._lease_write(released["verb"], released["manifest"])

    def _etcd_healthy(self, address: str) -> bool:
        url = f"https://{address}:{self.document['cluster']['api_port']}/readyz/etcd"
        try:
            status, body = self.send("GET", url, self.credential["token"], self.credential["ca"], None)[:2]
        except OSError:
            return False
        return bool(status == 200 and body.strip() == b"ok")

    def unhealthy(self) -> list[str]:
        """Return why the cluster is not fit for a step, one sentence each, and nothing when it is: this host's Node and every voter's are Ready, every voter's etcd answers, and no voter swap is under way. Voters are the Nodes labelled so now; where no role controller moves votes, the inventory's servers count too. Whatever cannot be read is a reason."""
        status, body = self._request("GET", "/api/v1/nodes")
        if status != 200:
            return [self._unread(status)]
        nodes = {item["metadata"]["name"]: item for item in json.loads(body)["items"]}
        document, cluster = self.document, self.document["cluster"]
        voters = {name for name, item in nodes.items() if (item["metadata"].get("labels") or {}).get(ETCD_LABEL) == "true"}
        if cluster["datastore"] == "etcd" and not voters:
            return ["no node is labelled as an etcd voter"]
        if cluster["datastore"] != "etcd" or not cluster.get("role_controller"):
            voters |= {server["node_name"] for server in cluster["servers"]}
        ready = {name for name, item in nodes.items() if any(c.get("type") == "Ready" and c.get("status") == "True" for c in item.get("status", {}).get("conditions") or [])}
        reasons = swap_marks(list(nodes.values()))
        reasons += [f"node {name} is not Ready" for name in sorted((voters | {document["node_name"]}) - ready)]
        addresses = {peer["node_name"]: peer["address"] for peer in document["peers"]}
        addresses[document["node_name"]] = document["node"]["address"]
        for name in sorted(voters):
            if name not in addresses:
                reasons.append(f"the published state gives no address for the voter {name}")
            elif not self._etcd_healthy("127.0.0.1" if name == document["node_name"] else addresses[name]):
                reasons.append(f"etcd on {name} is not healthy")
        return reasons


    def nodes(self) -> list[dict[str, Any]] | None:
        """Return the cluster's Nodes, or None, with why in self.unread."""
        status, body = self._request("GET", "/api/v1/nodes")
        self.unread = "" if status == 200 else self._unread(status)
        return json.loads(body)["items"] if status == 200 else None

    def unsettled(self, window: int) -> list[str]:
        """Return why another voter's k3s has not run long enough to lose this one's vote, one sentence each. k3s is one process, so its API server's own start is k3s's; the age is told from the same answer's Date, so no two clocks are compared. Whatever cannot be read is a reason."""
        nodes = self.nodes()
        if nodes is None:
            return [self.unread]
        addresses = {peer["node_name"]: peer["address"] for peer in self.document["peers"]}
        reasons = []
        for node in nodes:
            name = node["metadata"]["name"]
            if name == self.document["node_name"] or (node["metadata"].get("labels") or {}).get(ETCD_LABEL) != "true":
                continue
            url = f"https://{addresses.get(name, '')}:{self.document['cluster']['api_port']}/metrics"
            try:
                status, body, date = self.send("GET", url, self.credential["token"], self.credential["ca"], None)
                started = next(float(line.split()[1]) for line in body.decode().splitlines() if line.startswith("process_start_time_seconds "))
                age = email.utils.parsedate_to_datetime(date).timestamp() - started
            except (OSError, ValueError, TypeError, StopIteration):
                reasons.append(f"when k3s last started on {name} cannot be read")
                continue
            if status != 200 or age < window:
                reasons.append(f"k3s on {name} has run for less than {window} seconds")
        return reasons


class NodeShell:
    """What a restart does to this host's own node, through the node's container with its own kubelet credential, which the API lets change its own Node only."""

    def __init__(self, configuration: Mapping[str, Any], container: str) -> None:
        self.configuration, self.container = configuration, container

    def _docker(self, *arguments: str) -> str:
        done = subprocess.run(["docker", *arguments], env=_environment(self.configuration), cwd="/", stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=REQUEST_TIMEOUT_SECONDS * 2, check=False, **_as_user(self.configuration))
        if done.returncode != 0:
            # kubectl's last line names what the API refused; it holds no credential and no Secret.
            raise OSError(f"docker {arguments[0]} failed: {(done.stderr.strip().splitlines() or ['no message'])[-1][:300]}")
        return str(done.stdout).strip()

    def _kubectl(self, *arguments: str) -> str:
        return self._docker("exec", self.container, "kubectl", f"--kubeconfig={KUBELET_KUBECONFIG}", *arguments)

    def cordon(self, on: bool) -> None:
        self._kubectl("cordon" if on else "uncordon", self.configuration["node_name"])

    def refresh(self) -> None:
        """Look again for the node's container, which a switch of the host's role changes."""
        self.container = running_container(self.configuration)

    def role(self) -> str:
        """Return the role whose container this is: node_containers names the server's, then the agent's."""
        return "server" if self.container == self.configuration["node_containers"][0] else "agent"

    def etcd(self) -> dict[str, Any]:
        """Return what this server's own etcd says of itself and its peers, as the role controller's probe reads it (etcd_reading in scripts/fleet-role-stats.jq): a member without a Node is counted among known_members."""
        text = self._docker("exec", self.container, "wget", "-q", "-T", str(REQUEST_TIMEOUT_SECONDS), "-O", "-", "http://127.0.0.1:2381/metrics")
        series = [(found.group(1), dict(re.findall(r'(\w+)="([^"]*)"', found.group(2) or "")), float(found.group(3))) for found in re.finditer(r"^(etcd_\w+)(\{[^}]*\})? (\S+)$", text, re.MULTILINE)]
        gauges = {name: value for name, labels, value in series if not labels}
        identity = next((labels["server_id"] for name, labels, _ in series if name == "etcd_server_id"), "")
        if not identity or not {"etcd_server_has_leader", "etcd_server_is_learner"} <= gauges.keys():
            raise OSError("etcd's metrics do not say what this member is")
        known = {labels["Remote"] for name, labels, value in series if name == "etcd_network_known_peers" and value == 1}
        active = {labels["Remote"] for name, labels, value in series if name == "etcd_network_active_peers" and value >= 1}
        return {"id": identity, "has_leader": gauges["etcd_server_has_leader"] == 1, "is_learner": gauges["etcd_server_is_learner"] == 1, "known_members": len(known), "active_peers": len(known & active)}

    def runner_pods(self) -> int:
        """Return how many ARC runner pods on this node have not finished."""
        listed = json.loads(self._kubectl("get", "pods", "--all-namespaces", "--selector", "actions-ephemeral-runner=True", "--field-selector", f"spec.nodeName={self.configuration['node_name']}", "--output", "json"))
        return sum(pod["status"].get("phase") not in ("Succeeded", "Failed") for pod in listed["items"])

    def heartbeat(self) -> str:
        return self._kubectl("get", "lease", "--namespace", "kube-node-lease", self.configuration["node_name"], "--output", "jsonpath={.spec.renewTime}")

    def started(self) -> str:
        return self._docker("inspect", "--format", "{{.State.StartedAt}}", self.container)

    def mark(self, value: str) -> None:
        """Set RESTART_ANNOTATION on this node, or remove it for an empty value."""
        self._kubectl("annotate", "node", self.configuration["node_name"], f"{RESTART_ANNOTATION}={value}" if value else f"{RESTART_ANNOTATION}-", "--overwrite")

    def restarted(self, at: str) -> None:
        """Record on this node when its server was brought back, an RFC 3339 time."""
        self._kubectl("annotate", "node", self.configuration["node_name"], f"{RESTARTED_ANNOTATION}={at}", "--overwrite")


def node_container(configuration: Mapping[str, Any]) -> str:
    """Return the node container that runs or that Docker is restarting, which follows the role the host records rather than the inventory's; "" when there is none."""
    for container in configuration["node_containers"]:
        if NodeShell(configuration, container)._docker("ps", "--quiet", "--filter", f"name=^/{container}$"):
            return str(container)
    return ""


def running_container(configuration: Mapping[str, Any]) -> str:
    """Return node_container's answer, which must name one."""
    container = node_container(configuration)
    if not container:
        raise AgentError("no node container runs on this host")
    return container


class SwitchLock:
    """The role actuator's own lock on this host, held inside the actuator's container by a command that ends when this agent does, so that the two never work on the host's containers at once. Finishing a demotion is the one step the actuator takes without the fleet-regrade Lease."""

    # Run under flock with the role directory and the server's data directory: says what the host records, then holds the lock until its standard input closes.
    READ = 'printf "role=%s\\n" "$(cat "$1/role" 2>/dev/null)"; if [ -d "$2/server/db" ]; then echo datastore=yes; else echo datastore=no; fi; if [ -e "$2/server/db/etcd/tombstone" ]; then echo tombstone=yes; else echo tombstone=no; fi; echo held; exec cat >/dev/null'

    def __init__(self, configuration: Mapping[str, Any]) -> None:
        self.configuration = configuration
        self.process: subprocess.Popen[bytes] | None = None

    def take(self) -> dict[str, str]:
        """Take the lock without waiting, and return the role file's `role` ("" for none), and whether the server has a `datastore` and k3s's `tombstone` ("yes" or "no").

        :raises OSError: when the actuator holds the lock or cannot be reached.
        """
        settings = dict(re.findall(r'^(\w+)="?([^"\n]*)"?$', (Path(self.configuration["project_dir"]) / "role" / "fleet-role-actuator.env").read_text(), re.MULTILINE))
        try:
            command = ["docker", "exec", "--interactive", f"{settings['COMPOSE_PROJECT']}-role-actuator-1", "flock", "--nonblock", f"{settings['STATE_DIR']}/{SWITCH_LOCK}", "sh", "-c", self.READ, "sh", settings["ROLE_DIR"], settings["K3S_DATA_DIR"]]
        except KeyError as error:
            raise OSError("the role actuator's settings are incomplete") from error
        self.process = subprocess.Popen(command, env=_environment(self.configuration), cwd="/", stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=True, **_as_user(self.configuration))
        assert self.process.stdout is not None
        said, deadline = b"", time.monotonic() + REQUEST_TIMEOUT_SECONDS
        while not said.endswith(b"held\n"):
            readable = select.select([self.process.stdout], [], [], max(0, deadline - time.monotonic()))[0]
            read = os.read(self.process.stdout.fileno(), 4096) if readable else b""
            if not read:
                self.release()
                raise OSError("the role actuator is switching this host, or its container does not run")
            said += read
        return dict(line.split("=", 1) for line in said.decode().splitlines()[:-1])

    def release(self) -> None:
        process, self.process = self.process, None
        if process is None:
            return
        for stream in (process.stdin, process.stdout):
            if stream is not None:
                stream.close()
        try:
            process.wait(timeout=REQUEST_TIMEOUT_SECONDS)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


def update_enabled(configuration: Mapping[str, Any], document: Mapping[str, Any]) -> bool:
    """Whether to take up a new release: both the install and the published state set it, each as a boolean."""
    return configuration.get("update") is True and document.get("variables", {}).get(UPDATE_SETTING) is True


def download(url: str) -> bytes:
    """Return the body of url over HTTPS, verified against the system's certificate authorities, refusing a redirect away from HTTPS and anything larger than MAX_RELEASE_BYTES."""
    with urllib.request.urlopen(url, context=ssl.create_default_context(), timeout=REQUEST_TIMEOUT_SECONDS) as response:
        if not response.geturl().startswith("https://"):
            raise AgentError("the release download left HTTPS")
        body: bytes = response.read(MAX_RELEASE_BYTES + 1)
    if len(body) > MAX_RELEASE_BYTES:
        raise AgentError("the release is larger than the agent accepts")
    return body


def verify_release(archive: bytes, bundle: bytes, gh: str) -> None:
    """Return only when bundle attests that the release workflow built archive, for the branch releases of this major version come from, on a runner of GitHub's.

    gh is run with no login and a home of its own, which is gone afterwards: a bundle given as a file needs none, and nothing a user configured has a say.

    :raises AgentError: it does not, or gh could not fetch the trusted roots to tell.
    """
    with tempfile.TemporaryDirectory() as scratch:
        archive_file, bundle_file = Path(scratch) / "release.tar.gz", Path(scratch) / f"release.tar.gz{BUNDLE_SUFFIX}"
        archive_file.write_bytes(archive)
        bundle_file.write_bytes(bundle)
        command = [gh, "attestation", "verify", str(archive_file), "--bundle", str(bundle_file), "--repo", RELEASE_REPOSITORY, "--signer-workflow", RELEASE_WORKFLOW, "--source-ref", RELEASE_REF, "--deny-self-hosted-runners"]
        environment = {"HOME": scratch, "PATH": "/usr/bin:/bin", "GH_NO_UPDATE_NOTIFIER": "1", "GH_TELEMETRY": "false"}
        verified = subprocess.run(command, env=environment, cwd=scratch, stdin=subprocess.DEVNULL, capture_output=True, timeout=VERIFY_TIMEOUT_SECONDS, check=False).returncode == 0
    if not verified:
        raise AgentError(f"the release could not be verified as built by {RELEASE_WORKFLOW} for {RELEASE_REF}")


def unpack(archive: bytes, destination: Path) -> None:
    """Unpack a collection archive into destination, which must not exist: regular files and directories only, each inside destination, writable by their owner alone."""
    destination.mkdir(mode=0o755)
    total = 0
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as tar:
        for member in tar:
            parts = Path(member.name).parts
            if Path(member.name).is_absolute() or ".." in parts or not (member.isfile() or member.isdir()):
                raise AgentError("the release holds a link, a device or a path outside itself")
            total += member.size
            if total > MAX_RELEASE_BYTES:
                raise AgentError("the release is larger than the agent accepts")
            target = destination.joinpath(*parts)
            if member.isdir():
                target.mkdir(mode=0o755, parents=True, exist_ok=True)
                continue
            target.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
            source = tar.extractfile(member)
            assert source is not None
            target.write_bytes(source.read())
            target.chmod(0o755 if member.mode & 0o100 else 0o644)
    for directory in (destination, *destination.rglob("*")):
        if directory.is_dir():
            directory.chmod(0o755)


def refuse_unconfigured(text: str, configuration: Mapping[str, Any]) -> None:
    """Return only when this install's configuration has every setting the agent whose source is text says it needs, by its CONFIGURATION_KEYS. Nothing of text is run.

    :raises AgentError: it lacks one, which a run of site.yml with that release writes, or text does not say.
    """
    named = [node.value for node in ast.parse(text).body if isinstance(node, ast.Assign) and [getattr(target, "id", "") for target in node.targets] == ["CONFIGURATION_KEYS"]]
    if len(named) != 1:
        raise AgentError("the release's agent does not say which settings it needs")
    lacking = sorted(set(ast.literal_eval(named[0])) - set(configuration))
    if lacking:
        raise AgentError(f"the release's agent needs settings only site.yml writes, which this install lacks: {', '.join(lacking)}")


def _replace(path: Path, content: bytes) -> None:
    staged = path.with_name(f".{path.name}.new")
    staged.write_bytes(content)
    staged.chmod(0o644)
    staged.replace(path)


def update(configuration: Mapping[str, Any], version: str, directory: Path, fetch: Callable[[str], bytes] = download, trusted: Callable[[Path], list[str]] | None = None) -> None:
    """Replace this install's copy of the role, its agent and configuration with release version's.

    The release comes from the repository's GitHub release over HTTPS, never from the cluster, which only names the version; an older one than the installed is refused, so the cluster cannot put back a release with a known fault, and so is another major version, whose breaking changes a run of site.yml takes up. Nothing of the download is read before its attestation is verified. Everything is unpacked and checked beside the current install, which stays whole until the last file is moved into place.

    :raises AgentError: why the release was not taken up; nothing of the current install has changed.
    """
    current = str(configuration["collection_version"])
    wanted, installed = RELEASE_VERSION.fullmatch(version), RELEASE_VERSION.fullmatch(current)
    if wanted is None or installed is None:
        raise AgentError("the published or installed version is not a release's")
    if [int(part) for part in wanted.groups()] <= [int(part) for part in installed.groups()]:
        raise AgentError(f"release {version} is not newer than the installed {current}; only site.yml goes back")
    if wanted.group(1) != installed.group(1):
        raise AgentError(f"release {version} is another major version than the installed {current}; only site.yml crosses one")
    judge = trusted or (lambda path: untrusted(trees=[str(path)]))
    if judge(Path(configuration["gh"])):
        raise AgentError("the gh that verifies releases could be changed by another user")
    releases = directory / "releases"
    releases.mkdir(mode=0o755, exist_ok=True)
    staged, final = releases / f".{version}", releases / version
    for stale in (staged, final):
        shutil.rmtree(stale, ignore_errors=True)
    try:
        collection = staged / "ansible_collections" / "exadev" / "github_runner"
        collection.parent.mkdir(mode=0o755, parents=True)
        for parent in (staged, staged / "ansible_collections", collection.parent):
            parent.chmod(0o755)
        url = RELEASE_URL.format(version=version)
        archive = fetch(url)
        try:
            bundle = fetch(url + BUNDLE_SUFFIX)
        except urllib.error.HTTPError as error:
            if error.code != http.client.NOT_FOUND:
                raise
            raise AgentError(f"release {version} has no attestation") from error
        verify_release(archive, bundle, configuration["gh"])
        unpack(archive, collection)
        manifest = json.loads((collection / "MANIFEST.json").read_text())["collection_info"]
        role = collection / "roles" / "github_runner_cluster"
        agent_file = role / "files" / "host_agent" / "agent.py"
        if manifest["version"] != version or not agent_file.is_file():
            raise AgentError("the download is not that release of the collection")
        text = agent_file.read_text()
        protocol = re.search(r"^CONFIGURATION_PROTOCOL = (\d+)$", text, re.MULTILINE)
        if protocol is None or int(protocol.group(1)) != CONFIGURATION_PROTOCOL:
            raise AgentError("the release's agent needs a configuration only site.yml writes")
        refuse_unconfigured(text, configuration)
        # It has to start on this host's interpreter before it takes this one's place.
        if subprocess.run([sys.executable, "-I", str(agent_file), "check-trust", "--path", "/"], capture_output=True, timeout=REQUEST_TIMEOUT_SECONDS, check=False).returncode != 0:
            raise AgentError("the release's agent does not start on this host")
        if judge(staged):
            raise AgentError("the unpacked release could be changed by another user")
        staged.rename(final)
    except (OSError, SyntaxError, tarfile.TarError, ValueError, KeyError, subprocess.TimeoutExpired) as error:
        raise AgentError(f"the release could not be taken up ({type(error).__name__})") from error
    finally:
        shutil.rmtree(staged, ignore_errors=True)
    collections = final
    source = collections / "ansible_collections" / "exadev" / "github_runner"
    host_agent = source / "roles" / "github_runner_cluster" / "files" / "host_agent"
    (directory / "callback_plugins").mkdir(mode=0o755, exist_ok=True)
    for plugin in (host_agent / "callback_plugins").glob("*.py"):
        _replace(directory / "callback_plugins" / plugin.name, plugin.read_bytes())
    _replace(directory / "agent.py", (host_agent / "agent.py").read_bytes())
    changed = {**configuration, "collection_version": version, "collections_path": str(collections), "playbook": str(source / "playbooks" / "host_agent.yml")}
    _replace(directory / "configuration.json", (json.dumps(changed, indent=2) + "\n").encode())
    for old in releases.iterdir():
        if old != final:
            shutil.rmtree(old, ignore_errors=True)


def restart_enabled(configuration: Mapping[str, Any], document: Mapping[str, Any]) -> bool:
    """Whether to recreate the node's container too: apply_enabled, and both the install and the published state set the restart setting."""
    return apply_enabled(configuration, document) and configuration.get("restart") is True and document["variables"].get(RESTART_SETTING) is True


def restart_pending(records: Sequence[Mapping[str, Any]]) -> bool:
    return any(record["changed"] and record["file"] == "restart_pending.yml" for record in records)


def _wanted_version(document: Mapping[str, Any], configuration: Mapping[str, Any]) -> str:
    """Return the k3s version a recreate or restart would bring the node to: a Docker node's from the .env that names it, and that of a node whose files are written only with its restart (a native one, or one the role controller may switch) from its own setting or the installed role's default."""
    if not document["node"]["native"] and not controlled(document):
        env = Path(configuration["project_dir"]) / ".env"
        return next((line.split("=", 1)[1] for line in env.read_text().splitlines() if line.startswith("K3S_VERSION=")), "")
    own = document["variables"].get("github_runner_cluster_k3s_version")
    if own:
        return str(own)
    defaults = Path(configuration["collections_path"]) / "ansible_collections" / "exadev" / "github_runner" / "roles" / "github_runner_cluster" / "defaults" / "main.yml"
    found = re.search(r'^github_runner_cluster_k3s_tested_version: "([^"]+)"$', defaults.read_text(), re.MULTILINE)
    return found.group(1) if found else ""


def restart_refusals(document: Mapping[str, Any], configuration: Mapping[str, Any], cluster: Cluster, directory: Path, shell: NodeShell, recorded: Mapping[str, str] | None = None) -> list[str]:
    """Return why this node's container must not be recreated now, one sentence each; whatever cannot be read is a reason. recorded is what SwitchLock read, on a host the role controller may switch."""
    nodes = cluster.nodes()
    if nodes is None:
        return [cluster.unread]
    name = document["node_name"]
    own = next((node for node in nodes if node["metadata"]["name"] == name), None)
    if own is None:
        return ["this host's node is not in the cluster's node list"]
    reasons = swap_marks(nodes)
    if recorded is not None:
        reasons += role_refusals(document, nodes, recorded, shell.role())
    if own.get("spec", {}).get("unschedulable") and not (directory / CORDON_MARKER).exists():
        reasons.append("the node was cordoned by someone else")
    for node in nodes:
        mark = (node["metadata"].get("annotations") or {}).get(RESTART_ANNOTATION, "")
        if mark and node["metadata"]["name"] != name:
            reasons.append(f"a recreate of {node['metadata']['name']} is under way or failed ({mark.split(':')[0]})")
    wanted = _wanted_version(document, configuration)
    listed = "".join(f"\n{node['metadata']['name']} {node['status']['nodeInfo']['kubeletVersion']} {'true' if (node['metadata'].get('labels') or {}).get('node-role.kubernetes.io/control-plane') == 'true' else ''}" for node in nodes)
    running = own["status"]["nodeInfo"]["kubeletVersion"]
    server = (own["metadata"].get("labels") or {}).get("node-role.kubernetes.io/control-plane") == "true"
    reasons += _guard(configuration, "cluster_versions").cluster_k3s_version_change_blockers(wanted, name, f"k3s version {running}", [{"item": "api", "rc": 0, "stdout": "running" + listed}], "server" if server else "agent")
    if (own["metadata"].get("labels") or {}).get(ETCD_LABEL) == "true":
        reasons += cluster.unsettled(int(configuration["stability_window_seconds"]))
        try:
            reasons += voter_refusals(document, nodes, shell.etcd())
        except (OSError, subprocess.TimeoutExpired):
            reasons.append("this server's own etcd cannot be read")
    return reasons


def _until(ready: Callable[[], bool], seconds: int, wait: Callable[[float], None], clock: Callable[[], float] = time.monotonic) -> bool:
    """Look every POLL_SECONDS until ready, for no longer than seconds, however long a look takes: the Lease held meanwhile runs out."""
    deadline = clock() + seconds
    for _ in range(seconds // POLL_SECONDS + 1):
        try:
            if ready():
                return True
        except (OSError, subprocess.TimeoutExpired):
            pass
        if clock() >= deadline:
            break
        wait(POLL_SECONDS)
    return False


def recreate(configuration: Mapping[str, Any], cluster: Cluster, shell: NodeShell, directory: Path, digest: str, start: Callable[[], tuple[list[dict[str, Any]], int]], wait: Callable[[float], None], recheck: Callable[[], list[str]], stage: Callable[[], tuple[list[dict[str, Any]], int]] | None = None, fetch: Callable[[], list[str]] | None = None, back: Callable[[], list[str]] | None = None, document: Mapping[str, Any] | None = None) -> tuple[str, list[str], bool]:
    """Recreate this node's container: cordon, wait for its runner pods, mark, write (stage) and fetch what it needs, look again at everything that allowed it, start, wait until it is back and back() gives no reason. Return the outcome's state, its reasons and whether the node was touched, from which point the Lease must not be given back on failure. document is kept while the container is replaced, for resume."""
    marker = directory / CORDON_MARKER
    marker.write_text(CORDONED)
    marked = False
    try:
        shell.cordon(True)
        if not _until(lambda: shell.runner_pods() == 0, int(configuration["runner_wait_seconds"]), wait):
            return "waiting", ["runner pods are still running on this node"], False
        # The wait can be long: take the Lease again and look again at everything that allowed this.
        refusals = recheck() or cluster.unhealthy()
        if refusals:
            return "waiting", refusals, False
        if stage is not None or fetch is not None:
            shell.mark(f"applying:{digest[:12]}")
            marked = True
        if stage is not None:
            # From here a failure may leave some files written and others not, so the node stays marked and out of a swap's way.
            marker.write_text(WRITTEN)
            records, returncode = stage()
            failed = [record["task"] for record in records if record["failed"]]
            if returncode != 0 or failed:
                return "failed", [f"failed: {name}" for name in failed] or ["the files were not all written"], True
            marker.write_text(CORDONED)
        if marked:
            # Fetching can take as long as a registry does, so everything is read once more right before the container goes.
            refusals = (fetch() if fetch is not None else []) or recheck() or cluster.unhealthy()
            if refusals:
                return "waiting", refusals, False
        if document is not None:
            (directory / APPLYING_STATE).write_text(json.dumps(document))
        before = shell.started()[:19]
        marker.write_text(TOUCHED)
        if not marked:
            shell.mark(f"applying:{digest[:12]}")
        records, returncode = start()
        failed = [record["task"] for record in records if record["failed"]]
        if returncode != 0 or failed:
            return "failed", [f"failed: {name}" for name in failed] or ["the recreate did not complete"], True
        started = ""

        def returned() -> bool:
            nonlocal started
            started = shell.started()[:19]
            return shell.heartbeat()[:19] > started and not cluster.unhealthy() and not (back() if back is not None else [])

        if not _until(returned, int(configuration["ready_seconds"]), wait):
            return "failed", ["the node did not come back healthy"], True
        replaced = started != before
        if replaced and back is not None:
            shell.restarted(datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
        shell.mark("")
        shell.cordon(False)
        marker.unlink()
        (directory / APPLYING_STATE).unlink(missing_ok=True)
        return "restarted" if replaced or stage is None else "applied", [], True
    finally:
        # Before the container is touched, any way out but a half-written set of files leaves the node schedulable again.
        if marker.exists() and marker.read_text() == CORDONED:
            if marked:
                shell.mark("")
            shell.cordon(False)
            marker.unlink()
            (directory / APPLYING_STATE).unlink(missing_ok=True)


def _touched(directory: Path) -> bool:
    """Whether this agent's cordon covers a container it went on to replace, or files it had begun to write."""
    marker = directory / CORDON_MARKER
    return marker.exists() and marker.read_text() in (WRITTEN, TOUCHED)


def resume(configuration: Mapping[str, Any], directory: Path, switch: SwitchLock) -> None:
    """Start the node's container where an agent killed while Compose replaced it left none: Docker's restart policy starts only a container that ran. Starting a member that is away takes none from etcd, so this needs no Lease and no API, as a reboot of the host needs none; the role file names the service, and an etcd member removed meanwhile idles on k3s's tombstone. The node keeps its cordon and mark."""
    marker, kept = directory / CORDON_MARKER, directory / APPLYING_STATE
    if not (marker.exists() and marker.read_text() == TOUCHED and kept.exists()) or node_container(configuration):
        return
    document = json.loads(kept.read_text())
    if document["collection_version"] != configuration["collection_version"]:
        return
    if controlled(document):
        try:
            switch.take()
        except OSError:
            return
    try:
        run_play(document, configuration, check=False, restart=True, part="host_restart.yml")
    finally:
        switch.release()


class NativeShell(NodeShell):
    """NodeShell for a native node, whose k3s runs on the host: its own kubectl with the kubelet's kubeconfig, as root."""

    def __init__(self, configuration: Mapping[str, Any]) -> None:
        super().__init__(configuration, "")
        self._since = ""

    def refresh(self) -> None:
        """A native node has no container to look for."""

    def _kubectl(self, *arguments: str) -> str:
        done = subprocess.run([*self.configuration["kubectl"], *arguments], env=_environment(self.configuration), cwd="/", stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=REQUEST_TIMEOUT_SECONDS * 2, check=False)
        if done.returncode != 0:
            raise OSError(f"kubectl failed: {(done.stderr.strip().splitlines() or ['no message'])[-1][:300]}")
        return done.stdout.strip()

    def mark(self, value: str) -> None:
        if value.startswith("applying"):
            # The host's own clock, which the kubelet's heartbeat is stamped with, read before the run that restarts k3s.
            self._since = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
        super().mark(value)

    def started(self) -> str:
        return self._since


def _holder(node_name: str) -> str:
    return f"host-agent/{node_name}/"


def tidy(directory: Path, shell: NodeShell, cluster: Cluster) -> None:
    """Lift a cordon and mark this agent left. One whose container was never touched is lifted at once, and the apply it interrupted is tried again; one that was touched stays while its failed apply does, until a run of site.yml has converged the host. Only while the Lease is held and no voter swap is under way, since a swap cordons nodes too; the Lease an earlier run of this host's agent left is that run's no longer."""
    marker = directory / CORDON_MARKER
    if not marker.exists() or (_touched(directory) and (directory / FAILURE_MARKER).exists()):
        return
    prefix = _holder(cluster.document["node_name"])
    holder = cluster.abandoned(prefix) or prefix + secrets.token_hex(10)
    if cluster.claim(holder):
        return
    try:
        nodes = cluster.nodes()
        if nodes is None or swap_marks(nodes):
            return
        shell.mark("")
        shell.cordon(False)
        if not _touched(directory):
            (directory / FAILURE_MARKER).unlink(missing_ok=True)
        marker.unlink()
        (directory / APPLYING_STATE).unlink(missing_ok=True)
    finally:
        cluster.release(holder)


def _outcome(state: str, reasons: Sequence[str] = ()) -> dict[str, Any]:
    return {"state": state, "reasons": list(reasons)}


def apply(document: Mapping[str, Any], report: Mapping[str, Any], records: Sequence[Mapping[str, Any]], directory: Path, cluster: Cluster, run: Callable[[Mapping[str, Any]], tuple[list[dict[str, Any]], int]], wait: Callable[[float], None] = time.sleep, env_secrets: Mapping[str, str] | None = None, restart: tuple[Mapping[str, Any], NodeShell, Callable[[], tuple[list[dict[str, Any]], int]]] | None = None, prepare: Callable[[], list[str]] | None = None, stage: Callable[[], tuple[list[dict[str, Any]], int]] | None = None, switch: SwitchLock | None = None) -> dict[str, Any]:
    """Apply the per-host part that report and records, a check run's, say would change, and return the outcome.

    One host applies at a time: the fleet-regrade Lease is held for the run, and the cluster must be healthy before and after. A refusal or an unhealthy cluster before the apply writes nothing and is tried again at the next run. Once the apply starts, a failure leaves the Lease to expire and FAILURE_MARKER in directory, and that desired state is not applied again. An agent told to stop gives the Lease back, since the run stopping it needs it, and keeps the marker.

    A native node's k3s takes up its files at any restart, so nothing is written until the node is cordoned and empty of runner pods: start writes and restarts together, after prepare has fetched what needs the network. Without the restart setting nothing is written. The same holds for what Compose reads on a host the role controller may switch, whose role actuator would start k3s from it: stage writes it there, and switch is held from the Lease's claim until the Lease is given back. prepare fetches a Docker node's images, after they are named and before the container is replaced.
    """
    if report["result"] not in ("would_change", "no_change_in_evaluated_parts"):
        return _outcome("refused", [f"the check run's result is {report['result']}"])
    native = document["node"]["native"]
    pending = restart is not None and restart_pending(records)
    if not any(record["changed"] for record in records):
        return _outcome("nothing_to_apply")
    blockers = apply_blockers(document, records)
    if blockers:
        return _outcome("refused", blockers)
    if not pending and not any(record["changed"] and record["file"] in (NATIVE_APPLIED_FILES if native else APPLIED_FILES) for record in records):
        return _outcome("nothing_to_apply")
    if native and restart is None:
        return _outcome("refused", [f"a native node's files are written only with its restart: set {RESTART_SETTING}"])
    deferred = native or (switch is not None and (pending or any(record["changed"] and record["file"] in COMPOSE_READS for record in records)))
    if deferred and restart is None:
        return _outcome("refused", [f"the role actuator runs Compose with these files, so they are written only with the node's restart: set {RESTART_SETTING}"])
    marker = directory / FAILURE_MARKER
    digest = hashlib.sha256(json.dumps([document, env_secrets or {}], sort_keys=True).encode()).hexdigest()
    if marker.exists() and json.loads(marker.read_text())["digest"] == digest:
        return _outcome("held_after_failure", ["an apply of this desired state failed; it is not tried again until the state changes or site.yml is run"])
    holder = _holder(document["node_name"]) + secrets.token_hex(10)
    seconds = LEASE_SECONDS
    if restart is not None:
        # What a recreate adds before the Lease is taken again: the fetch of a native node's binary and the wait for runner pods.
        seconds += RUN_TIMEOUT_SECONDS + int(restart[0]["runner_wait_seconds"])
    recorded = None
    try:
        refusal = cluster.claim(holder, seconds)
        if refusal:
            return _outcome("waiting", [refusal])
        if switch is not None:
            try:
                recorded = switch.take()
            except OSError as error:
                cluster.release(holder)
                return _outcome("waiting", [str(error)])
        return _apply_held(document, records, directory, cluster, run, wait, digest, holder, seconds, restart, prepare, stage if deferred and not native else None, deferred, recorded)
    except TerminatedReplacing:
        raise
    except Terminated:
        # Wherever it was told to stop, no container has gone, and the run stopping it needs the Lease.
        cluster.release(holder)
        raise
    finally:
        if switch is not None:
            switch.release()


def _apply_held(document: Mapping[str, Any], records: Sequence[Mapping[str, Any]], directory: Path, cluster: Cluster, run: Callable[[Mapping[str, Any]], tuple[list[dict[str, Any]], int]], wait: Callable[[float], None], digest: str, holder: str, seconds: int, restart: tuple[Mapping[str, Any], NodeShell, Callable[[], tuple[list[dict[str, Any]], int]]] | None, prepare: Callable[[], list[str]] | None, stage: Callable[[], tuple[list[dict[str, Any]], int]] | None, deferred: bool, recorded: Mapping[str, str] | None) -> dict[str, Any]:
    """The part of apply made while the Lease, and the role actuator's lock where there is one, are held. The Lease is given back here, or left to expire."""
    native, marker = document["node"]["native"], directory / FAILURE_MARKER
    started = False
    try:
        unhealthy = cluster.unhealthy()
        if unhealthy:
            return _outcome("waiting", unhealthy)
        marker.write_text(json.dumps({"digest": digest}))
        started = True
    finally:
        if not started:
            cluster.release(holder)
    try:
        applied, returncode = ([], 0) if deferred else run(document)
        outcome = summarise(document, applied, returncode)
        reasons = [f"failed: {name}" for name in outcome["failed"]]
        if not reasons and not deferred:
            reasons = cluster.unhealthy()
            for _ in range(HEALTH_SETTLE_ATTEMPTS):
                if not reasons:
                    break
                wait(HEALTH_SETTLE_INTERVAL_SECONDS)
                reasons = cluster.unhealthy()
    except (OSError, ValueError, KeyError, subprocess.TimeoutExpired) as error:
        reasons = [f"the apply did not complete ({type(error).__name__})"]
    if reasons:
        return _outcome("failed", reasons)
    state = "applied"
    if restart is not None and (deferred or restart_pending(applied)):
        configuration, shell, start = restart
        member: dict[str, Any] = {}
        try:
            # A switch of the host's role may have ended since the container was looked for.
            shell.refresh()
            refusals = restart_refusals(document, configuration, cluster, directory, shell, recorded)
            if not refusals:
                # Which checks a recreate must pass afterwards rests on this, so a list that cannot be read refuses.
                nodes = cluster.nodes()
                if nodes is None:
                    refusals = [cluster.unread]
                elif any(node["metadata"]["name"] == document["node_name"] and _labels(node).get(ETCD_LABEL) == "true" for node in nodes):
                    member = shell.etcd()
            # A native node's binary is fetched before the cordon; which images a Docker node needs, its files say once they are written.
            if native and not refusals and prepare is not None:
                refusals = prepare()
        except (AgentError, OSError, subprocess.TimeoutExpired) as error:
            refusals = [f"this node could not be read ({type(error).__name__})"]
        if refusals:
            state, reasons, touched = "waiting", refusals, False
        else:
            try:
                def recheck(cluster: Cluster = cluster) -> list[str]:
                    # Long enough for the two runs that follow, or for the one that replaces the container and the wait for it, and no longer: the role controller can swap out a voter that does not come back only once this has run out.
                    refusal = cluster.claim(holder, LEASE_SECONDS + int(configuration["ready_seconds"]))
                    return [refusal] if refusal else restart_refusals(document, configuration, cluster, directory, shell, recorded)

                def back(cluster: Cluster = cluster) -> list[str]:
                    now, nodes = shell.etcd(), cluster.nodes()
                    if nodes is None:
                        return [cluster.unread]
                    return voter_refusals(document, nodes, now) + ([] if now["id"] == member["id"] else ["this server came back as another etcd member"])

                state, reasons, touched = recreate(configuration, cluster, shell, directory, digest, start, wait, recheck, stage=stage, fetch=None if native else prepare, back=back if member else None, document=None if native else document)
            except (OSError, ValueError, KeyError, subprocess.TimeoutExpired) as error:
                state, reasons, touched = "failed", [f"the recreate did not complete ({type(error).__name__})"], _touched(directory)
            except Terminated as stopped:
                if (directory / CORDON_MARKER).exists() and (directory / CORDON_MARKER).read_text() == TOUCHED:
                    raise TerminatedReplacing from stopped
                raise
        if state == "failed":
            if touched:
                try:
                    shell.mark(f"failed:{digest[:12]}")
                except (OSError, subprocess.TimeoutExpired):
                    # The container that did not come back is the way to the Node; the applying mark stands and stops other hosts.
                    pass
            return _outcome("failed", reasons)
    marker.unlink()
    cluster.release(holder)
    return _outcome(state, reasons)


def annotate_command(configuration: Mapping[str, Any], container: str, report: Mapping[str, Any]) -> list[str]:
    """Return the command that records the report's outcome on this host's Node, with the node's own kubelet credential, which the API lets change its own Node only."""
    summary = {key: report[key] for key in ("result", "checked_at", "collection_version")}
    summary["would_change"], summary["failed"] = len(report["would_change"]), len(report["failed"])
    if "apply" in report:
        summary["apply"] = report["apply"]["state"]
    kubectl = configuration["kubectl"] if configuration.get("native") else ["docker", "exec", container, "kubectl", f"--kubeconfig={KUBELET_KUBECONFIG}"]
    return [*kubectl, "annotate", "node", configuration["node_name"], f"{configuration['annotation']}={json.dumps(summary, sort_keys=True)}", "--overwrite"]


def annotate(configuration: Mapping[str, Any], report: Mapping[str, Any]) -> bool:
    """Annotate through whichever of the node's containers runs, or a native node's own k3s; False when none does or the API refused."""
    # A native node has no container: its k3s runs on the host.
    for container in [""] if configuration.get("native") else configuration["node_containers"]:
        done = subprocess.run(annotate_command(configuration, container, report), env=_environment(configuration), cwd="/", stdin=subprocess.DEVNULL, capture_output=True, timeout=REQUEST_TIMEOUT_SECONDS * 2, check=False, **_as_user(configuration))
        if done.returncode == 0:
            return True
    return False


def write_status(directory: Path, report: Mapping[str, Any]) -> None:
    staged = directory / ".status.json"
    staged.write_text(json.dumps(report, indent=2) + "\n")
    staged.chmod(0o644)
    staged.replace(directory / "status.json")


def _terminate(signum: int, frame: object) -> None:
    raise Terminated


def main() -> int:
    if sys.argv[1:2] == ["check-trust"]:
        return check_trust(sys.argv[2:])
    # Raised through run_play, which kills the run's process group, so that nothing goes on writing after the agent has gone.
    signal.signal(signal.SIGTERM, _terminate)
    directory = Path(__file__).resolve().parent
    # Before anything is read: nothing here, the credential included, is used unless only root could have put it there. The interpreter's own directory is inside this one as installed, and is checked wherever it is.
    refuse_untrusted(trees=[str(directory), sys.base_prefix], paths=[sys.executable])
    configuration = json.loads((directory / "configuration.json").read_text())
    if pwd.getpwnam(configuration["user"]).pw_uid == 0:
        # Run as root, what the role's PATH finds is run as root too.
        folders = [folder for folder in configuration["path"].split(os.pathsep) if os.path.exists(folder)]
        docker = shutil.which("docker", path=configuration["path"])
        k3s = [configuration["kubectl"][0]] if configuration.get("native") else []
        refuse_untrusted(trees=[], paths=folders + ([docker] if docker else []) + k3s)
    # One run at a time, since each takes up what an earlier one left. A release's agent taking this one's place takes the lock again.
    with open(directory / ".lock", "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            sys.exit("Another run of the host agent is under way.")
        report = run_once(configuration, directory)
    return 1 if report["result"] == "failed" or report.get("apply", {}).get("state") == "failed" else 0


def run_once(configuration: Mapping[str, Any], directory: Path, owner: int = 0) -> dict[str, Any]:
    """Read the published state, report on it, apply it where that is on, record the outcome in directory and on the Node, and return the report. owner is who must own credential.json."""
    route = Route(configuration)
    try:
        if not configuration.get("native"):
            resume(configuration, directory, SwitchLock(configuration))
        credential = read_credential(directory / "credential.json", owner)
        document, env_secrets = read_state(configuration, credential, fetch=lambda url, token, ca: https_get(url, token, ca, route))
        if update_enabled(configuration, document) and document["collection_version"] != configuration["collection_version"]:
            update(configuration, str(document["collection_version"]), directory)
            # Run the release's own agent from the start; its configuration now names that release, so this happens once.
            os.execv(sys.executable, [sys.executable, "-I", str(directory / "agent.py")])
        document = accept_settings(document, configuration, env_secrets)
        report, records = check(document, configuration, secrets=env_secrets)
        if apply_enabled(configuration, document):
            native = document["node"]["native"]
            cluster = Cluster(document, configuration, credential, send=route)
            switch = SwitchLock(configuration) if controlled(document) else None

            def part(name: str, failure: str) -> Callable[[], list[str]]:
                def fetch() -> list[str]:
                    fetched, returncode = run_play(document, configuration, check=False, restart=not native, part=name)
                    return [] if returncode == 0 and not any(record["failed"] for record in fetched) else [failure]

                return fetch

            restart, prepare = None, None
            if restart_enabled(configuration, document):
                shell = NativeShell(configuration) if native else NodeShell(configuration, running_container(configuration))
                tidy(directory, shell, cluster)
                # A native node's files are written by the run that restarts it.
                restart = (configuration, shell, lambda: run_play(document, configuration, check=False, secrets=env_secrets, restart=True, part="" if native else "host_restart.yml"))
                prepare = part("host_stage_native.yml", "the k3s release binary could not be fetched") if native else part("host_images.yml", "the images could not be fetched")

            def write() -> tuple[list[dict[str, Any]], int]:
                return run_play(document, configuration, check=False, secrets=env_secrets)

            report["apply"] = apply(document, report, records, directory, cluster, lambda _: write(), env_secrets=env_secrets, restart=restart, prepare=prepare, stage=write, switch=switch)
    except (AgentError, OSError, ValueError, KeyError, subprocess.TimeoutExpired) as error:
        # Only the agent's own messages are safe to repeat; another error's text may quote what was read.
        reason = str(error) if isinstance(error, AgentError) else type(error).__name__
        report = _report({}, "failed", failed=[reason])
    try:
        report["node_annotated"] = annotate(configuration, report)
    except (OSError, subprocess.TimeoutExpired):
        report["node_annotated"] = False
    write_status(directory, report)
    return report


if __name__ == "__main__":
    sys.exit(main())
