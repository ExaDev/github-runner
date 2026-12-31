#!/usr/bin/env python3
"""The host agent: reads this host's published desired state (docs/host-agent.md), runs the role's per-host part against this host in check mode, and records what would change in status.json beside itself and in an annotation on this host's Node. Where this host's install and its published state both set github_runner_cluster_host_agent_apply, it then applies that part, under the fleet-regrade Lease and between health checks; otherwise it applies nothing.

Run as root by launchd or systemd, since its credential is readable by root alone; everything it runs, it runs as the user the role runs as. Before anything else it refuses to run unless its interpreter and its directory, and every directory they are reached through, are root's alone to change; `check-trust` makes the same check for the role before it installs the unit. Python's standard library only.
"""

from __future__ import annotations

import argparse
import base64
import datetime
import email.utils
import hashlib
import importlib.util
import io
import json
import os
import pwd
import re
import secrets
import shutil
import signal
import ssl
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
import types
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping, Sequence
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
POLL_SECONDS = 15
UPDATE_SETTING = "github_runner_cluster_host_agent_update"
# Where a release is downloaded from. The repository is fixed here, in the installed agent: the cluster names a version, never a source.
RELEASE_URL = "https://github.com/ExaDev/github-runner/releases/download/v{version}/exadev-github_runner-{version}.tar.gz"
RELEASE_VERSION = re.compile(r"(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)")
# Raised when a release's agent needs something of configuration.json that an older install did not write, so that such a release waits for site.yml.
CONFIGURATION_PROTOCOL = 1
# Far above what the collection's archive holds; a bound on what root will read into memory and write.
MAX_RELEASE_BYTES = 50 * 1024 * 1024
# The task files whose changes an apply makes: files a node's container reads when it is next started or recreated, so writing them restarts nothing.
APPLIED_FILES = frozenset({"project_files.yml", "node_files.yml", "env_file.yml", "node_password.yml"})
# A native node's: the files its k3s unit reads, and the binary.
NATIVE_APPLIED_FILES = frozenset({"config.yml", "k3s_binary.yml", "cgroup_writable_config.yml"})
# The keys of the host's Secret its .env needs; every other one is dropped unread.
ENV_SECRETS = {"k3s-token": "github_runner_cluster_k3s_token", "mesh-join-key": "github_runner_cluster_host_mesh_join_key"}
ETCD_LABEL = "node-role.kubernetes.io/etcd"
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
    "host_network.yml": "the node's network mode, gated on every host of a run",
    "etcd_lan.yml": "the etcd LAN move, which reads and rolls back through peers",
    "colima_size.yml": "the Colima VM's size, drained through another server",
    "colima_storage.yml": "a Colima node's storage bound, which .env keeps from the last run of site.yml",
    "compose_files.yml": "the Compose file names",
    "instance_check.yml": "clashes with other Compose projects",
    "fleet_role_move.yml": "the move of the role directory into its volume",
    "docker_role_record.yml": "the recorded role",
    "mesh/main.yml": "the mesh and its join key",
    "start_servers.yml": "the server's containers, started one server at a time",
    "start_agent.yml": "the agent's container",
    "regrade_service.yml": "the regrade service's container, and its removal",
    "role_actuator.yml": "the role actuator",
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


def https_get(url: str, token: str, ca: str) -> bytes:
    """Return the body of a GET of url, as https_send makes it; OSError when it did not answer 200."""
    status, body, _ = https_send("GET", url, token, ca)
    if status != 200:
        raise OSError(f"HTTP {status}")
    return body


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
    chosen = {"github_runner_cluster_host_agent_part": part} if part else {}
    return {"github_runner_cluster_host_state": _unsafe(dict(document)), **applying, **restarting, **chosen, **given}


def ansible_command(configuration: Mapping[str, Any], hosts: Path, extra: Path, apply: bool = False) -> list[str]:
    """Return the only command the agent runs the role with. --check is part of it unless apply, which only run_play's caller decides."""
    return [str(configuration["ansible_playbook"]), *([] if apply else ["--check"]), "--inventory", str(hosts), str(configuration["playbook"]), "--extra-vars", f"@{extra}"]


def _as_user(configuration: Mapping[str, Any]) -> dict[str, Any]:
    """Return the arguments that make subprocess run as the role's user: none when already that user."""
    user = pwd.getpwnam(configuration["user"])
    if user.pw_uid == os.geteuid():
        return {}
    return {"user": user.pw_uid, "group": user.pw_gid, "extra_groups": os.getgrouplist(user.pw_name, user.pw_gid)}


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

    :raises subprocess.TimeoutExpired: after killing the run's whole process group, so that nothing of it goes on writing.
    """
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
    if variables.get("github_runner_cluster_network_mode") == "host":
        blockers.append("the node uses the host network, whose moves are judged from every host")
    if any(variables.get(f"github_runner_cluster_colima_{name}") for name in ("memory_gib", "cpus", "memory_reserved_gib")):
        blockers.append("the Colima VM's size is set, and resizing drains through another server")
    if "regrade_files.yml" in changed:
        blockers.append("the regrade service's files would change, and only a run of site.yml restarts the service to read them")
    if "host_part.yml" in changed:
        blockers.append("the role directory has still to be moved into its volume")
    if changed & {"project_files.yml", "env_file.yml"} and node["eligible"] and document["cluster"].get("role_controller"):
        blockers.append("the Compose files or .env would change on a host whose containers the role actuator switches")
    return blockers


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

    def _request(self, method: str, path: str, body: Mapping[str, Any] | None = None) -> tuple[int, bytes]:
        """Return the answer of the first API that gives one; status 0 when none does."""
        for base in self.configuration["api_urls"]:
            try:
                status, answer = self.send(method, base + path, self.credential["token"], self.credential["ca"], None if body is None else json.dumps(body).encode())[:2]
                return status, answer
            except OSError:
                continue
        return 0, b""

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

    def claim(self, holder: str, seconds: int = LEASE_SECONDS) -> str:
        """Take the Lease as holder, and return "" when taken, else why not."""
        now = datetime.datetime.now(datetime.timezone.utc).timestamp()
        claim = _guard(self.configuration).cluster_lease_claim(self._lease_read(), holder, now, seconds, self.configuration["lease_name"], self.configuration["lease_namespace"])
        if claim["state"] == "held":
            return f"the {self.configuration['lease_name']} Lease is held by {claim['holder']}"
        if not claim["verb"]:
            return f"the {self.configuration['lease_name']} Lease cannot be read ({claim['problem']})"
        if not self._lease_write(claim["verb"], claim["manifest"]):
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
        return status == 200 and body.strip() == b"ok"

    def unhealthy(self) -> list[str]:
        """Return why the cluster is not fit for a step, one sentence each, and nothing when it is: this host's Node and every voter's are Ready, and every voter's etcd answers. Voters are the Nodes labelled so now; where no role controller moves votes, the inventory's servers count too. Whatever cannot be read is a reason."""
        status, body = self._request("GET", "/api/v1/nodes")
        if status != 200:
            return ["the cluster's nodes could not be read"]
        nodes = {item["metadata"]["name"]: item for item in json.loads(body)["items"]}
        document, cluster = self.document, self.document["cluster"]
        voters = {name for name, item in nodes.items() if (item["metadata"].get("labels") or {}).get(ETCD_LABEL) == "true"}
        if cluster["datastore"] == "etcd" and not voters:
            return ["no node is labelled as an etcd voter"]
        if cluster["datastore"] != "etcd" or not cluster.get("role_controller"):
            voters |= {server["node_name"] for server in cluster["servers"]}
        ready = {name for name, item in nodes.items() if any(c.get("type") == "Ready" and c.get("status") == "True" for c in item.get("status", {}).get("conditions") or [])}
        reasons = [f"node {name} is not Ready" for name in sorted((voters | {document["node_name"]}) - ready)]
        addresses = {peer["node_name"]: peer["address"] for peer in document["peers"]}
        addresses[document["node_name"]] = document["node"]["address"]
        for name in sorted(voters):
            if name not in addresses:
                reasons.append(f"the published state gives no address for the voter {name}")
            elif not self._etcd_healthy("127.0.0.1" if name == document["node_name"] else addresses[name]):
                reasons.append(f"etcd on {name} is not healthy")
        return reasons


    def nodes(self) -> list[dict[str, Any]] | None:
        status, body = self._request("GET", "/api/v1/nodes")
        return json.loads(body)["items"] if status == 200 else None

    def unsettled(self, window: int) -> list[str]:
        """Return why another voter's k3s has not run long enough to lose this one's vote, one sentence each. k3s is one process, so its API server's own start is k3s's; the age is told from the same answer's Date, so no two clocks are compared. Whatever cannot be read is a reason."""
        nodes = self.nodes()
        if nodes is None:
            return ["the cluster's nodes could not be read"]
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
        return done.stdout.strip()

    def _kubectl(self, *arguments: str) -> str:
        return self._docker("exec", self.container, "kubectl", f"--kubeconfig={KUBELET_KUBECONFIG}", *arguments)

    def cordon(self, on: bool) -> None:
        self._kubectl("cordon" if on else "uncordon", self.configuration["node_name"])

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


def running_container(configuration: Mapping[str, Any]) -> str:
    """Return the node container that runs, which follows the role the host records rather than the inventory's."""
    for container in configuration["node_containers"]:
        if NodeShell(configuration, container)._docker("ps", "--quiet", "--filter", f"name=^/{container}$"):
            return str(container)
    raise AgentError("no node container runs on this host")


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


def _replace(path: Path, content: bytes) -> None:
    staged = path.with_name(f".{path.name}.new")
    staged.write_bytes(content)
    staged.chmod(0o644)
    staged.replace(path)


def update(configuration: Mapping[str, Any], version: str, directory: Path, fetch: Callable[[str], bytes] = download, trusted: Callable[[Path], list[str]] | None = None) -> None:
    """Replace this install's copy of the role, its agent and configuration with release version's.

    The release comes from the repository's GitHub release over HTTPS, never from the cluster, which only names the version; an older one than the installed is refused, so the cluster cannot put back a release with a known fault, and so is another major version, whose breaking changes a run of site.yml takes up. Everything is unpacked and checked beside the current install, which stays whole until the last file is moved into place.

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
        unpack(fetch(RELEASE_URL.format(version=version)), collection)
        manifest = json.loads((collection / "MANIFEST.json").read_text())["collection_info"]
        role = collection / "roles" / "github_runner_cluster"
        agent_file = role / "files" / "host_agent" / "agent.py"
        if manifest["version"] != version or not agent_file.is_file():
            raise AgentError("the download is not that release of the collection")
        text = agent_file.read_text()
        protocol = re.search(r"^CONFIGURATION_PROTOCOL = (\d+)$", text, re.MULTILINE)
        if protocol is None or int(protocol.group(1)) != CONFIGURATION_PROTOCOL:
            raise AgentError("the release's agent needs a configuration only site.yml writes")
        # It has to start on this host's interpreter before it takes this one's place.
        if subprocess.run([sys.executable, "-I", str(agent_file), "check-trust", "--path", "/"], capture_output=True, timeout=REQUEST_TIMEOUT_SECONDS, check=False).returncode != 0:
            raise AgentError("the release's agent does not start on this host")
        problems = (trusted or (lambda tree: untrusted(trees=[str(tree)])))(staged)
        if problems:
            raise AgentError("the unpacked release could be changed by another user")
        staged.rename(final)
    except (OSError, tarfile.TarError, ValueError, KeyError, subprocess.TimeoutExpired) as error:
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
    """Return the k3s version a recreate or restart would bring the node to: a Docker node's from the .env that names it, a native node's from its own setting or the installed role's default."""
    if not document["node"]["native"]:
        env = Path(configuration["project_dir"]) / ".env"
        return next((line.split("=", 1)[1] for line in env.read_text().splitlines() if line.startswith("K3S_VERSION=")), "")
    own = document["variables"].get("github_runner_cluster_k3s_version")
    if own:
        return str(own)
    defaults = Path(configuration["collections_path"]) / "ansible_collections" / "exadev" / "github_runner" / "roles" / "github_runner_cluster" / "defaults" / "main.yml"
    found = re.search(r'^github_runner_cluster_k3s_tested_version: "([^"]+)"$', defaults.read_text(), re.MULTILINE)
    return found.group(1) if found else ""


def restart_refusals(document: Mapping[str, Any], configuration: Mapping[str, Any], cluster: Cluster, directory: Path) -> list[str]:
    """Return why this node's container must not be recreated now, one sentence each; whatever cannot be read is a reason."""
    nodes = cluster.nodes()
    if nodes is None:
        return ["the cluster's nodes could not be read"]
    name = document["node_name"]
    own = next((node for node in nodes if node["metadata"]["name"] == name), None)
    if own is None:
        return ["this host's node is not in the cluster's node list"]
    reasons = []
    if own.get("spec", {}).get("unschedulable") and not (directory / CORDON_MARKER).exists():
        reasons.append("the node was cordoned by someone else")
    # A native host's part is read from its role file again by the run made while the Lease is held, and every switch of it holds that Lease.
    if document["node"]["eligible"] and document["cluster"].get("role_controller") and not document["node"]["native"]:
        reasons.append("the role controller switches this host's containers")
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
    return reasons


def _until(ready: Callable[[], bool], seconds: int, wait: Callable[[float], None]) -> bool:
    for _ in range(seconds // POLL_SECONDS + 1):
        try:
            if ready():
                return True
        except OSError:
            pass
        wait(POLL_SECONDS)
    return False


def recreate(configuration: Mapping[str, Any], cluster: Cluster, shell: NodeShell, directory: Path, digest: str, start: Callable[[], tuple[list[dict[str, Any]], int]], wait: Callable[[float], None], recheck: Callable[[], list[str]]) -> tuple[str, list[str], bool]:
    """Recreate this node's container: cordon, wait for its runner pods, mark, start, wait until it is back. Return the outcome's state, its reasons and whether the node was touched, from which point the Lease must not be given back on failure."""
    marker = directory / CORDON_MARKER
    marker.write_text("cordoned")
    touched = False
    try:
        shell.cordon(True)
        if not _until(lambda: shell.runner_pods() == 0, int(configuration["runner_wait_seconds"]), wait):
            return "waiting", ["runner pods are still running on this node"], False
        # The wait can be long: take the Lease again and look again at everything that allowed this.
        refusals = recheck() or cluster.unhealthy()
        if refusals:
            return "waiting", refusals, False
        marker.write_text("touched")
        shell.mark(f"applying:{digest[:12]}")
        touched = True
        records, returncode = start()
        failed = [record["task"] for record in records if record["failed"]]
        if returncode != 0 or failed:
            return "failed", [f"failed: {name}" for name in failed] or ["the recreate did not complete"], True
        started = shell.started()[:19]
        if not _until(lambda: shell.heartbeat()[:19] > started and not cluster.unhealthy(), int(configuration["ready_seconds"]), wait):
            return "failed", ["the node did not come back healthy"], True
        shell.mark("")
        shell.cordon(False)
        marker.unlink()
        return "restarted", [], True
    finally:
        # Before the container is touched, any way out leaves the node schedulable again.
        if not touched and marker.exists():
            shell.cordon(False)
            marker.unlink()


def _touched(directory: Path) -> bool:
    """Whether this agent's cordon covers a container it went on to recreate."""
    marker = directory / CORDON_MARKER
    return marker.exists() and marker.read_text() == "touched"


class NativeShell(NodeShell):
    """NodeShell for a native node, whose k3s runs on the host: its own kubectl with the kubelet's kubeconfig, as root."""

    def __init__(self, configuration: Mapping[str, Any]) -> None:
        super().__init__(configuration, "")
        self._since = ""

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


def tidy(directory: Path, shell: NodeShell) -> None:
    """Lift a cordon and mark this agent left. One whose container was never touched is lifted at once, and the apply it interrupted is tried again; one that was touched stays while its failed apply does, until a run of site.yml has converged the host."""
    marker = directory / CORDON_MARKER
    if not marker.exists() or (_touched(directory) and (directory / FAILURE_MARKER).exists()):
        return
    shell.mark("")
    shell.cordon(False)
    if not _touched(directory):
        (directory / FAILURE_MARKER).unlink(missing_ok=True)
    marker.unlink()


def _outcome(state: str, reasons: Sequence[str] = ()) -> dict[str, Any]:
    return {"state": state, "reasons": list(reasons)}


def apply(document: Mapping[str, Any], report: Mapping[str, Any], records: Sequence[Mapping[str, Any]], directory: Path, cluster: Cluster, run: Callable[[Mapping[str, Any]], tuple[list[dict[str, Any]], int]], wait: Callable[[float], None] = time.sleep, env_secrets: Mapping[str, str] | None = None, restart: tuple[Mapping[str, Any], NodeShell, Callable[[], tuple[list[dict[str, Any]], int]]] | None = None, prepare: Callable[[], list[str]] | None = None) -> dict[str, Any]:
    """Apply the per-host part that report and records, a check run's, say would change, and return the outcome.

    One host applies at a time: the fleet-regrade Lease is held for the run, and the cluster must be healthy before and after. A refusal or an unhealthy cluster before the apply writes nothing and is tried again at the next run. Once the apply starts, a failure leaves the Lease to expire and FAILURE_MARKER in directory, and that desired state is not applied again. An agent told to stop gives the Lease back, since the run stopping it needs it, and keeps the marker.

    A native node's k3s takes up its files at any restart, so nothing is written until the node is cordoned and empty of runner pods: start writes and restarts together, after prepare has fetched what needs the network. Without the restart setting nothing is written.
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
    marker = directory / FAILURE_MARKER
    digest = hashlib.sha256(json.dumps([document, env_secrets or {}], sort_keys=True).encode()).hexdigest()
    if marker.exists() and json.loads(marker.read_text())["digest"] == digest:
        return _outcome("held_after_failure", ["an apply of this desired state failed; it is not tried again until the state changes or site.yml is run"])
    holder = f"host-agent/{document['node_name']}/{secrets.token_hex(10)}"
    seconds = LEASE_SECONDS
    if restart is not None:
        # Every phase a recreate adds: the wait for runner pods, the run that starts the container and the wait for it to be back.
        seconds += int(restart[0]["runner_wait_seconds"]) + RUN_TIMEOUT_SECONDS + int(restart[0]["ready_seconds"])
    refusal = cluster.claim(holder, seconds)
    if refusal:
        return _outcome("waiting", [refusal])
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
        applied, returncode = ([], 0) if native else run(document)
        outcome = summarise(document, applied, returncode)
        reasons = [f"failed: {name}" for name in outcome["failed"]]
        if not reasons and not native:
            reasons = cluster.unhealthy()
            for _ in range(HEALTH_SETTLE_ATTEMPTS):
                if not reasons:
                    break
                wait(HEALTH_SETTLE_INTERVAL_SECONDS)
                reasons = cluster.unhealthy()
    except Terminated:
        cluster.release(holder)
        raise
    except (OSError, ValueError, KeyError, subprocess.TimeoutExpired) as error:
        reasons = [f"the apply did not complete ({type(error).__name__})"]
    if reasons:
        return _outcome("failed", reasons)
    state = "applied"
    if restart is not None and (native or restart_pending(applied)):
        configuration, shell, start = restart
        refusals = restart_refusals(document, configuration, cluster, directory) or (prepare() if prepare is not None else [])
        if refusals:
            state, reasons, touched = "waiting", refusals, False
        else:
            try:
                def recheck(cluster: Cluster = cluster) -> list[str]:
                    refusal = cluster.claim(holder, seconds)
                    return [refusal] if refusal else restart_refusals(document, configuration, cluster, directory)

                state, reasons, touched = recreate(configuration, cluster, shell, directory, digest, start, wait, recheck)
            except (OSError, ValueError, KeyError, subprocess.TimeoutExpired) as error:
                state, reasons, touched = "failed", [f"the recreate did not complete ({type(error).__name__})"], _touched(directory)
            except Terminated:
                # The cordon marker survives only once the container was touched.
                if not _touched(directory):
                    cluster.release(holder)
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
    try:
        credential = read_credential(directory / "credential.json")
        document, env_secrets = read_state(configuration, credential)
        if update_enabled(configuration, document) and document["collection_version"] != configuration["collection_version"]:
            update(configuration, str(document["collection_version"]), directory)
            # Run the release's own agent from the start; its configuration now names that release, so this happens once.
            os.execv(sys.executable, [sys.executable, "-I", str(directory / "agent.py")])
        report, records = check(document, configuration, secrets=env_secrets)
        if apply_enabled(configuration, document):
            cluster = Cluster(document, configuration, credential)
            restart, prepare = None, None
            if restart_enabled(configuration, document):
                shell = NativeShell(configuration) if document["node"]["native"] else NodeShell(configuration, running_container(configuration))
                tidy(directory, shell)
                restart = (configuration, shell, lambda: run_play(document, configuration, check=False, secrets=env_secrets, restart=True))
                if document["node"]["native"]:
                    def prepare() -> list[str]:
                        fetched, returncode = run_play(document, configuration, check=False, part="host_stage_native.yml")
                        return [] if returncode == 0 and not any(record["failed"] for record in fetched) else ["the k3s release binary could not be fetched"]
            report["apply"] = apply(document, report, records, directory, cluster, lambda published: run_play(published, configuration, check=False, secrets=env_secrets), env_secrets=env_secrets, restart=restart, prepare=prepare)
    except (AgentError, OSError, ValueError, KeyError, subprocess.TimeoutExpired) as error:
        # Only the agent's own messages are safe to repeat; another error's text may quote what was read.
        reason = str(error) if isinstance(error, AgentError) else type(error).__name__
        report = _report({}, "failed", failed=[reason])
    try:
        report["node_annotated"] = annotate(configuration, report)
    except (OSError, subprocess.TimeoutExpired):
        report["node_annotated"] = False
    write_status(directory, report)
    return 1 if report["result"] == "failed" or report.get("apply", {}).get("state") == "failed" else 0


if __name__ == "__main__":
    sys.exit(main())
