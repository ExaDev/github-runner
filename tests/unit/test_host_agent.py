"""Tests for the report-only host agent: the agent itself (roles/github_runner_cluster/files/host_agent), the per-host part of the role it evaluates (tasks/host_part.yml, through playbooks/host_agent.yml, run with ansible-playbook against a stand-in docker), and the operator's install of it (tasks/host_agent.yml). What they hold to: the agent never applies a change, and the per-host part never reaches another host."""

from __future__ import annotations

import base64
import getpass
import importlib.util
import json
import os
import re
import shutil
import subprocess
import tempfile
import textwrap
import unittest
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest import mock

import yaml

ROOT = Path(__file__).resolve().parents[2]
ROLE = ROOT / "roles" / "github_runner_cluster"
TASKS = ROLE / "tasks"
AGENT = ROLE / "files" / "host_agent" / "agent.py"
PLAYBOOK = ROOT / "playbooks" / "host_agent.yml"
DEFAULTS: dict[str, Any] = yaml.safe_load((ROLE / "defaults" / "main.yml").read_text())

_spec = importlib.util.spec_from_file_location("host_agent", AGENT)
assert _spec is not None and _spec.loader is not None
agent = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(agent)

TOKEN = "sentinel-agent-token"
JOIN_KEY = "sentinel-join-key"
K3S_TOKEN = "sentinel-k3s-token"

# Records each call and answers as a host with no node container and no volume. Anything that is not a read fails.
STUB_DOCKER = textwrap.dedent(
    """\
    #!/bin/sh
    echo "$*" >> "$DOCKER_LOG"
    case "$1 $2" in
      "context show") echo default ;;
      "context inspect"|"context ls") ;;
      "ps --all") ;;
      "volume ls") ;;
      *) echo "stand-in docker: refused $*" >&2; exit 1 ;;
    esac
    """
)
READS = re.compile(r"(context (show|inspect|ls)|ps --all|volume ls)\b")


def b64(value: str) -> str:
    return base64.b64encode(value.encode()).decode()


def state(**variables: Any) -> dict[str, Any]:
    """The state.json of one server of a cluster of two servers and an agent, as plugins/filter/desired_state.py composes it."""
    return {
        "schema_version": 1,
        "collection_version": "1.2.3",
        "host": "server-a",
        "node_name": "server-a",
        "variables": {"github_runner_cluster_tailnet_domain": "example.ts.net", **variables},
        "node": {"address": "server-a.example.ts.net", "inventory_role": "server", "role_authority": "inventory", "bootstrap": True, "server_url": "", "tls_sans": ["server-a"], "native": False, "eligible": False},
        "cluster": {"mesh": "tailscale", "datastore": "etcd", "api_port": 6443, "bootstrap": "server-a", "servers": [{"node_name": "server-a", "address": "server-a.example.ts.net"}, {"node_name": "server-b", "address": "server-b.example.ts.net"}]},
        "api_candidates": [{"node_name": "server-b", "address": "server-b.example.ts.net"}],
        "peers": [
            {"host": "server-b", "node_name": "server-b", "address": "server-b.example.ts.net", "role": "server", "eligible": False, "native": False},
            {"host": "agent-a", "node_name": "agent-a", "address": "agent-a.example.ts.net", "role": "agent", "eligible": False, "native": False},
        ],
    }


def configuration(work: Path, **overrides: Any) -> dict[str, Any]:
    return {
        "namespace": "github-runner-hosts",
        "host": "server-a",
        "node_name": "server-a",
        "secret": "host-state-server-a",
        "api_urls": ["https://127.0.0.1:6443"],
        "user": getpass.getuser(),
        "home": str(work / "home"),
        "path": os.environ["PATH"],
        "collection_version": "1.2.3",
        "collections_path": str(ROOT / "playbooks" / "collections"),
        "playbook": str(PLAYBOOK),
        "ansible_playbook": shutil.which(os.environ.get("ANSIBLE_PLAYBOOK", "ansible-playbook")) or "ansible-playbook",
        "node_containers": ["github-runner-k3s", "github-runner-k3s-agent"],
        "docker_environment": {},
        "annotation": DEFAULTS["github_runner_cluster_host_agent_annotation"],
        **overrides,
    }


def tree(root: Path) -> dict[str, bytes]:
    return {str(path.relative_to(root)): path.read_bytes() if path.is_file() else b"" for path in sorted(root.rglob("*"))}


class Evaluation(unittest.TestCase):
    """One run of the per-host part, as the agent makes it."""

    def setUp(self) -> None:
        self.work = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.work)
        (self.work / "home" / ".github-runner").mkdir(parents=True)
        bin_dir = self.work / "bin"
        bin_dir.mkdir()
        (bin_dir / "docker").write_text(STUB_DOCKER)
        (bin_dir / "docker").chmod(0o755)
        self.log = self.work / "docker.log"
        self.configuration = configuration(self.work, path=f"{bin_dir}{os.pathsep}{os.environ['PATH']}")

    def evaluate(self, document: dict[str, Any]) -> dict[str, Any]:
        with mock.patch.dict(os.environ, {"DOCKER_LOG": str(self.log)}):
            report = agent.evaluate(document, self.configuration, extra_environment={"DOCKER_LOG": str(self.log)})
        assert isinstance(report, dict)
        return report

    def calls(self) -> list[str]:
        return self.log.read_text().splitlines() if self.log.exists() else []

    def test_reports_what_would_change_and_changes_nothing(self) -> None:
        project = self.work / "home" / ".github-runner"
        before = tree(project)
        report = self.evaluate(state())
        self.assertEqual(report["failed"], [], report)
        self.assertEqual(report["result"], "would_change", report)
        self.assertTrue(any("Compose file and k3s build context" in name for name in report["would_change"]), report)
        self.assertTrue(any("entrypoint" in name for name in report["would_change"]), report)
        self.assertEqual(tree(project), before)
        self.assertTrue(self.calls())
        self.assertEqual([call for call in self.calls() if not READS.match(call)], [])
        self.assertTrue(report["not_evaluated"])

    def test_what_the_install_places_is_enough_to_evaluate(self) -> None:
        placed = self.work / "collections" / "ansible_collections" / "exadev" / "github_runner"
        tasks = list(flatten(yaml.safe_load((TASKS / "host_agent_install.yml").read_text())))
        [place] = [task for task in tasks if task.get("name") == "Place this release's cluster role, plugins and report playbook"]
        for item in place["loop"]:
            source, destination = ROLE / item["src"], placed / item["dest"]
            if source.is_file():
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy(source, destination)
            else:
                shutil.copytree(source, destination / source.name)
        self.configuration.update(collections_path=str(self.work / "collections"), playbook=str(placed / "playbooks" / "host_agent.yml"))
        report = self.evaluate(state())
        self.assertEqual((report["result"], report["failed"]), ("would_change", []), report)

    def test_a_setting_that_looks_like_a_template_is_not_evaluated_on_the_host(self) -> None:
        marker = self.work / "evaluated"
        report = self.evaluate(state(github_runner_cluster_compose_project="{{ lookup('ansible.builtin.pipe', 'touch " + str(marker) + "') }}"))
        self.assertFalse(marker.exists(), report)

    def test_a_native_node_is_not_evaluated(self) -> None:
        document = state()
        document["node"]["native"] = True
        report = self.evaluate(document)
        self.assertEqual(report["result"], "unsupported")
        self.assertEqual(self.calls(), [])

    def test_another_release_s_state_is_not_evaluated(self) -> None:
        document = state()
        document["collection_version"] = "9.9.9"
        self.assertEqual(self.evaluate(document)["result"], "version_mismatch")
        self.assertEqual(self.calls(), [])

    def test_the_play_refuses_to_run_outside_check_mode(self) -> None:
        inventory = self.work / "inventory.json"
        inventory.write_text(json.dumps(agent.inventory(state())))
        extra = self.work / "extra.json"
        extra.write_text(json.dumps(agent.extra_variables(state())))
        env = {**os.environ, "HOME": str(self.work / "home"), "PATH": self.configuration["path"], "DOCKER_LOG": str(self.log)}
        done = subprocess.run([self.configuration["ansible_playbook"], "-i", str(inventory), str(PLAYBOOK), "-e", f"@{extra}"], env=env, capture_output=True, text=True, check=False)
        self.assertNotEqual(done.returncode, 0, done.stdout)
        self.assertIn("check mode", done.stdout)
        self.assertEqual(self.calls(), [])

    def test_a_delegation_to_another_host_fails_the_run(self) -> None:
        records = [{"task": "reach a peer", "changed": False, "failed": False, "delegate_to": "server-b"}]
        report = agent.summarise(state(), records, returncode=0)
        self.assertEqual(report["result"], "failed")
        self.assertEqual(report["failed"], ["delegated to another host: reach a peer"])


class AgentTest(unittest.TestCase):
    def test_the_play_is_only_ever_run_in_check_mode(self) -> None:
        command = agent.ansible_command(configuration(Path("/nowhere")), Path("/tmp/i"), Path("/tmp/e"))
        self.assertIn("--check", command)
        # No setting of the agent's can take it away.
        hostile = configuration(Path("/nowhere"), check=False, extra_arguments=["--diff"])
        self.assertEqual(agent.ansible_command(hostile, Path("/tmp/i"), Path("/tmp/e")), command)

    def test_the_inventory_holds_this_host_alone(self) -> None:
        inventory = agent.inventory(state())
        self.assertEqual(list(inventory["github_runner_cluster"]["hosts"]), ["server-a"])
        self.assertNotIn("server-b.example.ts.net", json.dumps(inventory))

    def test_only_the_host_s_own_secret_is_read_and_only_its_state_is_kept(self) -> None:
        requests: list[tuple[str, str]] = []
        secret = {"data": {"state.json": b64(json.dumps(state())), "k3s-token": b64(K3S_TOKEN), "mesh-join-key": b64(JOIN_KEY)}}

        def fetch(url: str, token: str, ca: str) -> bytes:
            requests.append((url, token))
            return json.dumps(secret).encode()

        document = agent.read_state(configuration(Path("/nowhere")), {"token": TOKEN, "ca": b64("ca")}, fetch=fetch)
        self.assertEqual(requests, [("https://127.0.0.1:6443/api/v1/namespaces/github-runner-hosts/secrets/host-state-server-a", TOKEN)])
        self.assertNotIn("sentinel", json.dumps(document))

    def test_a_state_for_another_host_is_refused(self) -> None:
        other = {**state(), "node_name": "server-b"}
        with self.assertRaisesRegex(agent.AgentError, "another host"):
            agent.read_state(configuration(Path("/nowhere")), {"token": TOKEN, "ca": b64("ca")}, fetch=lambda *_: json.dumps({"data": {"state.json": b64(json.dumps(other))}}).encode())

    def test_a_credential_others_can_read_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as work:
            credential = Path(work) / "credential.json"
            credential.write_text(json.dumps({"token": TOKEN, "ca": ""}))
            credential.chmod(0o644)
            with self.assertRaisesRegex(agent.AgentError, "readable by others"):
                agent.read_credential(credential, owner=os.getuid())
            credential.chmod(0o600)
            self.assertEqual(agent.read_credential(credential, owner=os.getuid())["token"], TOKEN)
            with self.assertRaisesRegex(agent.AgentError, "not owned"):
                agent.read_credential(credential, owner=os.getuid() + 1)

    def test_the_node_annotation_is_set_with_the_node_s_own_kubelet_credential_and_holds_no_secret(self) -> None:
        report = agent.summarise(state(), [{"task": "a task", "changed": True, "failed": False, "delegate_to": None}], returncode=0)
        command = agent.annotate_command(configuration(Path("/nowhere")), "github-runner-k3s", report)
        self.assertEqual(command[:4], ["docker", "exec", "github-runner-k3s", "kubectl"])
        self.assertIn("/var/lib/rancher/k3s/agent/kubelet.kubeconfig", " ".join(command))
        self.assertEqual(command[command.index("node") + 1], "server-a")
        self.assertNotIn("sentinel", " ".join(command))

    def test_no_secret_reaches_the_evaluation(self) -> None:
        secrets_in = json.dumps(agent.inventory(state())) + json.dumps(agent.extra_variables(state()))
        self.assertNotIn("sentinel", secrets_in)


# What a task of the per-host part may run although check mode would not stop it, each a read. A script taking --check is listed with the text that passes it.
ALLOWED_UNDER_CHECK = {
    "docker_context.yml": {"Read how the host chooses its Docker daemon"},
    "fleet_role_volume.yml": {"Read which of those files the fleet-role volume holds"},
    "docker_role.yml": {"Read the role this host's role file records", "Read which of this host's node containers run"},
    "node_files.yml": {"Write the containerd template into the node-files volume", "Write the entrypoint into the node-files volume"},
}
CROSS_HOST = re.compile(r"delegate_to|delegate_facts|hostvars|groups\[|\bgroups\.|ansible_play_hosts|ansible_play_batch|run_once|add_host")
# The one delegation on the path: to the host docker_context.yml is asked about, which the per-host path never names, so it is this host.
SELF_DELEGATION = 'delegate_to: "{{ github_runner_cluster_docker_target | default(inventory_hostname) }}"'
INCLUDES = ("ansible.builtin.include_tasks", "ansible.builtin.import_tasks")
OTHER_INCLUDES = ("ansible.builtin.include_role", "ansible.builtin.import_role")


def flatten(tasks: list[dict[str, Any]]) -> Iterator[dict[str, Any]]:
    for task in tasks:
        yield task
        for section in ("block", "rescue", "always"):
            yield from flatten(task.get(section, []))


def included(path: Path, roles: bool = False) -> list[str]:
    """The task files path includes; fails on an include that cannot be followed, and on a role unless roles."""
    names = []
    for task in flatten(yaml.safe_load(path.read_text())):
        assert roles or not any(key in task for key in OTHER_INCLUDES), f"{path.name} includes a role"
        for key in INCLUDES:
            if key in task:
                assert isinstance(task[key], str) and "{{" not in task[key], f"{path.name} includes a file that cannot be followed: {task[key]}"
                names.append(task[key])
    return names


def per_host_files() -> list[Path]:
    found = ["host_part.yml"]
    for name in found:
        found.extend(child for child in included(TASKS / name) if child not in found)
    return [TASKS / name for name in found]


def cross_host(text: str) -> list[str]:
    code = "\n".join(line for line in text.replace(SELF_DELEGATION, "").splitlines() if not line.lstrip().startswith("#"))
    # docker_context.yml reads another host's context only when a caller names another target.
    code = code.replace("else hostvars[github_runner_cluster_docker_target].github_runner_cluster_docker_context", "")
    return CROSS_HOST.findall(code)


class PerHostPathTest(unittest.TestCase):
    def test_no_task_reaches_another_host(self) -> None:
        for path in per_host_files():
            with self.subTest(path.name):
                self.assertEqual(cross_host(path.read_text()), [])
                self.assertNotRegex(path.read_text(), r"github_runner_cluster_docker_target:")

    def test_the_check_would_see_a_delegation(self) -> None:
        self.assertEqual(cross_host("  delegate_to: server-b\n"), ["delegate_to"])
        self.assertEqual(cross_host("x: \"{{ hostvars[item].y }}\""), ["hostvars"])

    def test_every_task_that_runs_under_check_mode_is_a_reviewed_read(self) -> None:
        for path in per_host_files():
            for task in flatten(yaml.safe_load(path.read_text())):
                if "check_mode" not in task:
                    continue
                with self.subTest(f"{path.name}: {task['name']}"):
                    self.assertIs(task["check_mode"], False)
                    self.assertTrue(any(task["name"].startswith(name) for name in ALLOWED_UNDER_CHECK.get(path.name, set())), "not reviewed as a read")
        # The one reviewed task that could write is told not to.
        writes = [task["ansible.builtin.script"]["cmd"] for task in flatten(yaml.safe_load((TASKS / "node_files.yml").read_text())) if "ansible.builtin.script" in task]
        for command in writes:
            self.assertIn("(['--check'] if ansible_check_mode else [])", command)

    def test_every_part_of_the_role_is_either_evaluated_or_listed_as_central(self) -> None:
        evaluated = {path.name for path in per_host_files()}
        central = set(agent.NOT_EVALUATED_FILES)
        # The one role main.yml includes gives the host the client its API waits need, and belongs to them.
        parts = set(included(TASKS / "main.yml", roles=True))
        self.assertEqual(sorted(parts - evaluated - central), [], "a new part of the role: add it to host_part.yml or to agent.NOT_EVALUATED_FILES")
        self.assertEqual(sorted(evaluated & central), [])


class InstallTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tasks = [task for name in ("host_agent.yml", "host_agent_install.yml") for task in flatten(yaml.safe_load((TASKS / name).read_text()))]

    def test_it_is_off_by_default(self) -> None:
        self.assertIs(DEFAULTS["github_runner_cluster_host_agent"], False)

    def test_the_credential_is_root_s_alone_and_logged_nowhere(self) -> None:
        [write] = [task for task in self.tasks if "credential.json" in str(task.get("ansible.builtin.copy", {}).get("dest", ""))]
        copy = write["ansible.builtin.copy"]
        self.assertEqual((copy["owner"], copy["mode"]), ("root", "0600"))
        self.assertIs(write["no_log"], True)
        self.assertIs(write["become"], True)
        for task in self.tasks:
            if "token" in str(task.get("register", "")) or "stdin" in task.get("ansible.builtin.command", {}):
                if "secret" in str(task.get("register", "")):
                    self.assertIs(task.get("no_log"), True, task["name"])

    def test_an_agent_that_is_off_templates_no_delegation(self) -> None:
        # Ansible templates delegate_to even for a task its condition skips, and the server it names is only worked out while installing. So the delegating tasks are in a file of their own, included only when the agent is on.
        own = list(flatten(yaml.safe_load((TASKS / "host_agent.yml").read_text())))
        self.assertEqual([task["name"] for task in own if "delegate_to" in task], [])
        [install] = [task for task in own if task.get("ansible.builtin.include_tasks") == "host_agent_install.yml"]
        self.assertEqual(install["when"], "github_runner_cluster_host_agent | bool")

    def test_every_docker_branch_of_the_role_installs_or_removes_it(self) -> None:
        main = yaml.safe_load((TASKS / "main.yml").read_text())
        for role in ("server", "agent"):
            [block] = [task for task in main if task.get("when") == f'github_runner_cluster_docker_role == "{role}"' and "block" in task]
            self.assertIn("host_agent.yml", [task.get("ansible.builtin.include_tasks") for task in block["block"]])


if __name__ == "__main__":
    unittest.main()
