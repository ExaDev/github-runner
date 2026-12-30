#!/usr/bin/env python3
"""The host agent, report-only: reads this host's published desired state (docs/host-agent.md), runs the role's per-host part against this host in check mode, and records what would change in status.json beside itself and in an annotation on this host's Node. It never applies anything.

Run as root by launchd or systemd, since its credential is readable by root alone; everything it runs, it runs as the user the role runs as. Before anything else it refuses to run unless its interpreter and its directory, and every directory they are reached through, are root's alone to change; `check-trust` makes the same check for the role before it installs the unit. Python's standard library only.
"""

from __future__ import annotations

import argparse
import base64
import datetime
import json
import os
import pwd
import shutil
import ssl
import stat
import subprocess
import sys
import tempfile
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
    "k3s_reserved.yml": "the CPU and memory kept for k3s",
    "network_policy.yml": "the group's NetworkPolicy setting, checked by the controller",
    "voters.yml": "the role controller's settings, checked by the controller",
    "link.yml": "the link's Node label",
    "regrade.yml": "the regrading settings",
    "k3s_token.yml": "the k3s token",
    "host_network.yml": "the node's network mode, gated on every host of a run",
    "etcd_lan.yml": "the etcd LAN move, which reads and rolls back through peers",
    "kubelet_settings.yml": "the kubelet's image GC and eviction figures",
    "colima_size.yml": "the Colima VM's size, drained through another server",
    "colima_storage.yml": "the node's storage bound",
    "compose_files.yml": "the Compose file names",
    "instance_check.yml": "clashes with other Compose projects",
    "compose_files_in_use.yml": "the Compose files a command can name",
    "fleet_role_move.yml": "the move of the role directory into its volume",
    "docker_role_record.yml": "the recorded role",
    "node_password.yml": "the node password's volume",
    "mesh/main.yml": "the mesh and its join key",
    "start_servers.yml": "the server's containers, started one server at a time",
    "start_agent.yml": "the agent's container",
    "regrade_service.yml": "the regrade service's container, and its removal",
    "role_actuator.yml": "the role actuator",
    "host_agent.yml": "this agent's own install",
    "host_share_retire.yml": "files earlier releases left in the project directory",
    "end_checks.yml": "the end checks",
    "wait_for_api.yml": "the cluster's API",
    "record_deployed_state.yml": "the deployed version annotation",
    "wait_for_nodes.yml": "node readiness",
    "cluster_dns.yml": "cluster DNS",
    "cgroup_writable.yml": "the writable-cgroup RuntimeClass and Node label",
}
NOT_EVALUATED = [*NOT_EVALUATED_FILES.values(), "the node's .env, which needs facts from the parts above"]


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


def https_get(url: str, token: str, ca: str) -> bytes:
    """Return the body of a GET of url with the bearer token, trusting only ca (base64 PEM)."""
    context = ssl.create_default_context(cadata=base64.b64decode(ca).decode())
    request = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}", "Accept": "application/json"})
    with urllib.request.urlopen(request, context=context, timeout=REQUEST_TIMEOUT_SECONDS) as response:
        body: bytes = response.read()
    return body


def read_state(configuration: Mapping[str, Any], credential: Mapping[str, str], fetch: Callable[[str, str, str], bytes] = https_get) -> dict[str, Any]:
    """Return state.json from this host's own Secret, through the first API that answers. The Secret's other keys are dropped unread."""
    failures = []
    for base in configuration["api_urls"]:
        url = f"{base}/api/v1/namespaces/{configuration['namespace']}/secrets/{configuration['secret']}"
        try:
            body = fetch(url, credential["token"], credential["ca"])
        except (OSError, ssl.SSLError) as error:
            failures.append(f"{base}: {type(error).__name__}")
            continue
        document: dict[str, Any] = json.loads(base64.b64decode(json.loads(body)["data"]["state.json"]))
        if document.get("schema_version") != SCHEMA_VERSION:
            raise AgentError("the published state has a schema this agent does not read")
        if document.get("host") != configuration["host"] or document.get("node_name") != configuration["node_name"]:
            raise AgentError("the published state is for another host")
        return document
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


def inventory(document: Mapping[str, Any]) -> dict[str, Any]:
    """Return an inventory holding this host alone, so that no task can be delegated to another one. Modules run with the interpreter running the play, the agent's own, never one discovered on the PATH."""
    variables = {**_unsafe(document["variables"]), "ansible_connection": "local", "ansible_python_interpreter": "{{ ansible_playbook_python }}"}
    return {GROUP: {"hosts": {document["host"]: variables}}}


def extra_variables(document: Mapping[str, Any]) -> dict[str, Any]:
    return {"github_runner_cluster_host_state": _unsafe(dict(document))}


def ansible_command(configuration: Mapping[str, Any], hosts: Path, extra: Path) -> list[str]:
    """Return the only command the agent evaluates with. --check is part of it, whatever the configuration says."""
    return [str(configuration["ansible_playbook"]), "--check", "--inventory", str(hosts), str(configuration["playbook"]), "--extra-vars", f"@{extra}"]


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
        "LANG": "en_US.UTF-8",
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
        "not_evaluated": NOT_EVALUATED,
    }


def evaluate(document: Mapping[str, Any], configuration: Mapping[str, Any], extra_environment: Mapping[str, str] | None = None) -> dict[str, Any]:
    """Run the per-host part in check mode for the published state, and return the report."""
    if document["node"]["native"]:
        return _report(document, "unsupported")
    if document["collection_version"] != configuration["collection_version"]:
        return _report(document, "version_mismatch")
    work = Path(tempfile.mkdtemp(prefix="github-runner-host-agent-"))
    try:
        hosts, extra, records = work / "inventory.json", work / "extra.json", work / "records.json"
        hosts.write_text(json.dumps(inventory(document)))
        extra.write_text(json.dumps(extra_variables(document)))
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
        done = subprocess.run(ansible_command(configuration, hosts, extra), env=environment, cwd=work, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=RUN_TIMEOUT_SECONDS, check=False, **identity)
        return summarise(document, read_records(records), done.returncode)
    finally:
        shutil.rmtree(work, ignore_errors=True)


def annotate_command(configuration: Mapping[str, Any], container: str, report: Mapping[str, Any]) -> list[str]:
    """Return the command that records the report's outcome on this host's Node, with the node's own kubelet credential, which the API lets change its own Node only."""
    summary = {key: report[key] for key in ("result", "checked_at", "collection_version")}
    summary["would_change"], summary["failed"] = len(report["would_change"]), len(report["failed"])
    return ["docker", "exec", container, "kubectl", f"--kubeconfig={KUBELET_KUBECONFIG}", "annotate", "node", configuration["node_name"], f"{configuration['annotation']}={json.dumps(summary, sort_keys=True)}", "--overwrite"]


def annotate(configuration: Mapping[str, Any], report: Mapping[str, Any]) -> bool:
    """Annotate through whichever of the node's containers runs; False when none does or the API refused."""
    for container in configuration["node_containers"]:
        done = subprocess.run(annotate_command(configuration, container, report), env=_environment(configuration), cwd="/", stdin=subprocess.DEVNULL, capture_output=True, timeout=REQUEST_TIMEOUT_SECONDS * 2, check=False, **_as_user(configuration))
        if done.returncode == 0:
            return True
    return False


def write_status(directory: Path, report: Mapping[str, Any]) -> None:
    staged = directory / ".status.json"
    staged.write_text(json.dumps(report, indent=2) + "\n")
    staged.chmod(0o644)
    staged.replace(directory / "status.json")


def main() -> int:
    if sys.argv[1:2] == ["check-trust"]:
        return check_trust(sys.argv[2:])
    directory = Path(__file__).resolve().parent
    # Before anything is read: nothing here, the credential included, is used unless only root could have put it there. The interpreter's own directory is inside this one as installed, and is checked wherever it is.
    refuse_untrusted(trees=[str(directory), sys.base_prefix], paths=[sys.executable])
    configuration = json.loads((directory / "configuration.json").read_text())
    if pwd.getpwnam(configuration["user"]).pw_uid == 0:
        # Run as root, what the role's PATH finds is run as root too.
        folders = [folder for folder in configuration["path"].split(os.pathsep) if os.path.exists(folder)]
        docker = shutil.which("docker", path=configuration["path"])
        refuse_untrusted(trees=[], paths=folders + ([docker] if docker else []))
    try:
        document = read_state(configuration, read_credential(directory / "credential.json"))
        report = evaluate(document, configuration)
    except (AgentError, OSError, ValueError, KeyError, subprocess.TimeoutExpired) as error:
        # Only the agent's own messages are safe to repeat; another error's text may quote what was read.
        reason = str(error) if isinstance(error, AgentError) else type(error).__name__
        report = _report({}, "failed", failed=[reason])
    try:
        report["node_annotated"] = annotate(configuration, report)
    except (OSError, subprocess.TimeoutExpired):
        report["node_annotated"] = False
    write_status(directory, report)
    return 1 if report["result"] == "failed" else 0


if __name__ == "__main__":
    sys.exit(main())
