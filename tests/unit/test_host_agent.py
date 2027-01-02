"""Tests for the host agent's report: the agent itself (roles/github_runner_cluster/files/host_agent), the per-host part of the role it evaluates (tasks/host_part.yml, through playbooks/host_agent.yml, run with ansible-playbook against a stand-in docker), and the operator's install of it (tasks/host_agent.yml). What they hold to: a report never applies a change, and the per-host part never reaches another host."""

from __future__ import annotations

import base64
import getpass
import hashlib
import importlib.util
import json
import os
import platform
import re
import shutil
import subprocess
import sys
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
        "node": {"address": "server-a.example.ts.net", "inventory_role": "server", "role_authority": "inventory", "bootstrap": True, "server_url": "", "tls_sans": ["server-a"], "peer_server_urls": ["https://server-b.example.ts.net:6443"], "native": False, "eligible": False},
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
        "native": False,
        "installed_variables": {},
        **overrides,
    }


def installed_for(document: dict[str, Any], configuration: dict[str, Any]) -> dict[str, Any]:
    """Return configuration as a run of site.yml with document's own settings leaves it, which is what the agent holds the published state to."""
    settings = json.loads((ROOT / agent.SETTINGS_FILE).read_text())
    return {**configuration, "native": document["node"]["native"], "installed_variables": {name: value for name, value in document["variables"].items() if name in settings["published"] or name in settings["installed"]}}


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
            report = agent.evaluate(document, installed_for(document, self.configuration), extra_environment={"DOCKER_LOG": str(self.log)})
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

    def test_a_native_server_is_not_evaluated(self) -> None:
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

    def test_modules_run_with_the_agent_s_own_interpreter_and_never_one_found_on_the_path(self) -> None:
        self.assertEqual(agent.inventory(state())["github_runner_cluster"]["hosts"]["server-a"]["ansible_python_interpreter"], "{{ ansible_playbook_python }}")

    def test_the_inventory_holds_this_host_alone(self) -> None:
        inventory = agent.inventory(state())
        self.assertEqual(list(inventory["github_runner_cluster"]["hosts"]), ["server-a"])
        self.assertNotIn("server-b.example.ts.net", json.dumps(inventory))

    def test_only_the_host_s_own_secret_is_read_and_only_what_env_needs_is_kept(self) -> None:
        requests: list[tuple[str, str]] = []
        secret = {"data": {"state.json": b64(json.dumps(state())), "k3s-token": b64(K3S_TOKEN), "mesh-join-key": b64(JOIN_KEY), "headscale-api-key": b64("sentinel-api-key")}}

        def fetch(url: str, token: str, ca: str) -> bytes:
            requests.append((url, token))
            return json.dumps(secret).encode()

        document, secrets = agent.read_state(configuration(Path("/nowhere")), {"token": TOKEN, "ca": b64("ca")}, fetch=fetch)
        self.assertEqual(secrets, {"k3s-token": K3S_TOKEN, "mesh-join-key": JOIN_KEY})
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
    "colima_size_check.yml": {"Read the size of the profile's VM"},
    "host_network_state.yml": {"Read whether the node's container runs, and on which network"},
    "runtime_kind.yml": {"Read the Docker host of the Colima profile's context"},
    "docker_context.yml": {"Read how the host chooses its Docker daemon"},
    "fleet_role_volume.yml": {"Read which of those files the fleet-role volume holds"},
    "docker_role.yml": {"Read the role this host's role file records", "Read which of this host's node containers run"},
    "node_password.yml": {"Read whether this node's password volume exists and whether its container does"},
    "restart_pending.yml": {"Read the configuration hash this node's container was made from", "Read the configuration hash Compose renders now"},
    "compose_files_in_use.yml": {"Read which of the Compose files this role writes are on the host"},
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


def root_controlled_above(work: Path) -> Any:
    """An lstat that reports everything above work as root's and writable by nobody else, and work and below as they are, with the test's own uid standing for root."""

    def lstat(path: str) -> os.stat_result:
        real = os.lstat(path)
        if Path(path) == work or work in Path(path).parents:
            return real
        fields = list(real)
        fields[0] = real.st_mode & ~0o022
        fields[4] = os.getuid()
        return os.stat_result(fields)

    return lstat


class TrustTest(unittest.TestCase):
    """What root runs, and every directory it is reached through, must be root's alone to change."""

    def setUp(self) -> None:
        self.work = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.work)
        self.work.chmod(0o755)
        self.agent_dir = self.directory("agent")
        self.interpreter = self.file("agent/python/bin/python3")
        self.library = self.file("agent/python/lib/os.py", 0o644)

    def directory(self, name: str, mode: int = 0o755) -> Path:
        path = self.work / name
        for part in [*reversed(path.parents), path]:
            if self.work in part.parents and not part.exists():
                part.mkdir()
                part.chmod(0o755)
        path.chmod(mode)
        return path

    def file(self, name: str, mode: int = 0o755) -> Path:
        path = self.directory(str(Path(name).parent)) / Path(name).name
        path.write_text("x")
        path.chmod(mode)
        return path

    def link(self, name: str, target: Path | str) -> Path:
        path = self.directory(str(Path(name).parent)) / Path(name).name
        path.symlink_to(target)
        return path

    def problems(self, trees: list[Path] | None = None, paths: list[Path] | None = None, owner: int | None = None) -> list[str]:
        found = agent.untrusted(trees=[str(tree) for tree in (trees if trees is not None else [self.agent_dir])], paths=[str(path) for path in paths or []], owner=os.getuid() if owner is None else owner, lstat=root_controlled_above(self.work))
        assert isinstance(found, list)
        return found

    def assert_refused(self, named: Path, reason: str, **options: Any) -> None:
        found = self.problems(**options)
        self.assertTrue(any(str(named) in problem and reason in problem for problem in found), found)

    def test_a_tree_only_root_can_change_is_accepted(self) -> None:
        self.link("agent/venv/bin/python", self.interpreter)
        self.link("agent/venv/lib64", "lib")
        self.directory("agent/venv/lib")
        self.assertEqual(self.problems(paths=[self.interpreter]), [])

    def test_a_file_another_user_owns_is_refused(self) -> None:
        self.assert_refused(self.work, "owned by uid", owner=os.getuid() + 1)

    def test_a_group_or_world_writable_file_is_refused_anywhere_in_the_tree(self) -> None:
        for mode in (0o664, 0o646):
            with self.subTest(oct(mode)):
                self.library.chmod(mode)
                self.assert_refused(self.library, "writable")

    def test_a_writable_ancestor_is_refused_even_when_sticky(self) -> None:
        self.work.chmod(0o1777)
        self.assert_refused(self.work, "writable")

    def test_a_link_to_an_untrusted_target_is_refused(self) -> None:
        # A virtualenv whose base interpreter a tool manager owns.
        base = self.file("tools/python3")
        base.chmod(0o775)
        self.link("agent/venv/bin/python", base)
        self.assert_refused(base, "writable")

    def test_a_trusted_target_reached_through_a_writable_directory_is_refused(self) -> None:
        shims = self.directory("shims", 0o777)
        (shims / "python3").symlink_to(self.interpreter)
        self.link("agent/venv/bin/python", shims / "python3")
        self.assert_refused(shims, "writable")

    def test_a_link_out_of_the_tree_to_a_directory_is_followed(self) -> None:
        outside = self.directory("outside")
        writable = self.file("outside/module.py", 0o666)
        self.link("agent/site-packages", outside)
        self.assert_refused(writable, "writable")

    def test_a_named_path_that_is_missing_is_refused(self) -> None:
        self.assert_refused(self.work / "absent", "missing", paths=[self.work / "absent"])

    def test_a_dangling_link_is_as_safe_as_where_it_would_be_created(self) -> None:
        self.link("agent/dangling", self.agent_dir / "python" / "absent")
        self.assertEqual(self.problems(), [])
        open_dir = self.directory("open", 0o777)
        self.link("agent/elsewhere", open_dir / "absent")
        self.assert_refused(open_dir, "writable")

    def test_a_link_loop_is_refused(self) -> None:
        self.link("agent/loop", self.agent_dir / "loop")
        self.assert_refused(self.agent_dir / "loop", "too many links")


class RefusalTest(unittest.TestCase):
    """Both entry points, run as processes from a directory the current user owns, which root's check must refuse."""

    def setUp(self) -> None:
        if os.getuid() == 0:
            self.skipTest("needs a directory root does not own")
        self.work = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.work)
        shutil.copy(AGENT, self.work / "agent.py")

    def test_the_service_refuses_before_it_reads_anything(self) -> None:
        # Neither a configuration nor a credential exists, so getting as far as reading one would fail differently.
        done = subprocess.run([sys.executable, "-I", str(self.work / "agent.py")], capture_output=True, text=True, check=False)
        self.assertEqual(done.returncode, 1, done.stderr)
        self.assertIn("Refusing to run", done.stderr)
        self.assertIn("owned by uid", done.stderr)
        self.assertEqual([path.name for path in self.work.iterdir()], ["agent.py"])

    def test_the_provisioning_check_fails(self) -> None:
        done = subprocess.run([sys.executable, "-I", str(AGENT), "check-trust", "--tree", str(self.work)], capture_output=True, text=True, check=False)
        self.assertEqual(done.returncode, 1, done.stderr)
        self.assertIn(str(self.work), done.stderr)

    def test_the_provisioning_check_passes_what_only_root_can_change(self) -> None:
        done = subprocess.run([sys.executable, "-I", str(AGENT), "check-trust", "--path", "/"], capture_output=True, text=True, check=False)
        self.assertEqual((done.returncode, done.stderr), (0, ""))


class RootWorkTest(unittest.TestCase):
    """What root does in a directory it hands to the role's user."""

    def test_the_directory_is_handed_over_after_its_files_so_none_can_be_swapped_for_a_link(self) -> None:
        with tempfile.TemporaryDirectory() as work, mock.patch.object(agent.os, "chown") as chown:
            files = [Path(work) / "inventory.json", Path(work) / "extra.json"]
            agent.hand_over(Path(work), files, 501, 20)
            self.assertEqual([call.args[0] for call in chown.call_args_list], [*files, Path(work)])
            self.assertEqual({call.kwargs["follow_symlinks"] for call in chown.call_args_list}, {False})

    def test_the_records_are_not_read_through_a_link(self) -> None:
        with tempfile.TemporaryDirectory() as work:
            secret = Path(work) / "credential.json"
            secret.write_text("[]")
            (Path(work) / "records.json").symlink_to(secret)
            with self.assertRaises(OSError):
                agent.read_records(Path(work) / "records.json")


class InterpreterTest(unittest.TestCase):
    PINS: dict[str, Any] = yaml.safe_load((ROOT / "roles" / "github_runner_standalone_python" / "defaults" / "main.yml").read_text())

    def setUp(self) -> None:
        self.tasks = list(flatten(yaml.safe_load((TASKS / "host_agent_install.yml").read_text())))
        self.names = [task["name"] for task in self.tasks]

    def test_every_supported_platform_has_a_checksum(self) -> None:
        pins = self.PINS["github_runner_standalone_python_platform_sha256"]
        self.assertEqual(set(pins), {"aarch64-apple-darwin", "x86_64-apple-darwin", "aarch64-unknown-linux-gnu", "x86_64-unknown-linux-gnu"})
        for triple, checksum in pins.items():
            self.assertRegex(checksum, r"^[0-9a-f]{64}$", triple)
        text = (TASKS / "host_agent_pins.yml").read_text()
        for triple in pins:
            self.assertIn(triple, text)

    def test_the_download_is_checked(self) -> None:
        [download] = [task for task in self.tasks if "ansible.builtin.get_url" in task]  # gh's has tests of its own below.
        self.assertTrue(download["ansible.builtin.get_url"]["checksum"].startswith("sha256:"))
        self.assertIs(download["become"], True)

    def test_no_user_s_interpreter_is_offered(self) -> None:
        self.assertNotIn("github_runner_cluster_host_agent_python", DEFAULTS)
        self.assertNotIn("github_runner_cluster_host_agent_venv_python", DEFAULTS)
        for template in ("host-agent.service.j2", "host-agent-launchd.plist.j2"):
            self.assertIn("github_runner_cluster_host_agent_interpreter", (ROLE / "templates" / template).read_text(), template)

    def test_the_virtualenv_is_replaced_when_its_interpreter_is(self) -> None:
        [facts] = [task["ansible.builtin.set_fact"] for task in yaml.safe_load((TASKS / "host_agent_pins.yml").read_text()) if "github_runner_cluster_host_agent_venv" in task.get("ansible.builtin.set_fact", {})]
        self.assertIn("python_version", facts["github_runner_cluster_host_agent_venv"])
        self.assertIn("python_release", facts["github_runner_cluster_host_agent_venv"])

    def test_nothing_runs_from_the_directory_as_root_nor_is_trusted_before_it_is_checked(self) -> None:
        checks = [index for index, task in enumerate(self.tasks) if task.get("ansible.builtin.include_tasks") == "host_agent_check.yml"]
        self.assertEqual(len(checks), 2, "before the interpreter runs pip, and after")
        [check] = yaml.safe_load((TASKS / "host_agent_check.yml").read_text())
        self.assertIn("check-trust", check["ansible.builtin.script"]["cmd"])
        for tolerated in ("failed_when", "ignore_errors", "when"):
            self.assertNotIn(tolerated, check)
        first, last = checks
        self.assertLess(first, self.names.index("Make the agent's virtualenv and install ansible-core in it"))
        for name in ("Apply this host's token Secret", "Read the token and the cluster's CA, once the token controller has filled them", "Write the agent's credential, root's alone to read", "Write the launchd daemon", "Write the systemd service and timer"):
            self.assertLess(last, self.names.index(name))


class InstallTasksRunTest(unittest.TestCase):
    """The install's own task files, run by ansible-playbook as the current user (ansible_become overrides become)."""

    def setUp(self) -> None:
        self.work = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.work)

    def play(self, tasks: list[dict[str, Any]], **variables: Any) -> subprocess.CompletedProcess[str]:
        playbook = self.work / "play.yml"
        playbook.write_text(json.dumps([{"hosts": "all", "gather_facts": True, "tasks": tasks}]))
        extra = self.work / "extra.json"
        extra.write_text(json.dumps({"ansible_become": False, "ansible_python_interpreter": "{{ ansible_playbook_python }}", "github_runner_cluster_host_agent_dir": str(self.work / "agent"), "github_runner_cluster_host_agent_unit_dir": str(self.work / "units"), **variables}))
        env = {**os.environ, "ANSIBLE_COLLECTIONS_PATH": str(ROOT / "playbooks" / "collections")}
        command = [shutil.which(os.environ.get("ANSIBLE_PLAYBOOK", "ansible-playbook")) or "ansible-playbook", "-i", "localhost,", "-c", "local", str(playbook), "-e", f"@{extra}"]
        return subprocess.run(command, env=env, capture_output=True, text=True, check=False)

    def include(self, name: str) -> dict[str, Any]:
        return {"ansible.builtin.include_role": {"name": "exadev.github_runner.github_runner_cluster", "tasks_from": name}}

    def test_the_pins_resolve_to_this_platform_s_interpreter(self) -> None:
        show = {"ansible.builtin.debug": {"msg": "got {{ github_runner_cluster_host_agent_interpreter }} {{ github_runner_cluster_host_agent_venv }}"}}
        done = self.play([self.include("host_agent_pins.yml"), show], github_runner_cluster_host_agent_ansible_core_version="9.9")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        version, release = InterpreterTest.PINS["github_runner_standalone_python_version"], InterpreterTest.PINS["github_runner_standalone_python_release"]
        self.assertIn(f"got {self.work}/agent/python-{version}-{release}/bin/python3 venv-9.9-python-{version}-{release}", done.stdout)

    def install_gh(self, content: bytes | None = None) -> subprocess.CompletedProcess[str]:
        """Install an archive shaped as GitHub's for this platform, whose checksum is pinned, or content in its place."""
        name = f"gh_9.8.7_{'macOS' if sys.platform == 'darwin' else 'linux'}_{'arm64' if platform.machine() in ('arm64', 'aarch64') else 'amd64'}"
        suffix = ".zip" if sys.platform == "darwin" else ".tar.gz"
        source = self.work / "source" / name / "bin"
        source.mkdir(parents=True, exist_ok=True)
        (source / "gh").write_text("#!/bin/sh\n")
        (source / "gh").chmod(0o775)
        archive = Path(shutil.make_archive(str(self.work / name), "zip" if suffix == ".zip" else "gztar", self.work / "source"))
        checksum = hashlib.sha256(archive.read_bytes()).hexdigest()
        if content is not None:
            archive.write_bytes(content)
        (self.work / "agent").mkdir(exist_ok=True)
        pins = {name.removeprefix("gh_9.8.7_") + suffix: checksum}
        return self.play([self.include("host_agent_pins.yml"), self.include("host_agent_gh.yml")], github_runner_cluster_host_agent_gh_version="9.8.7", github_runner_cluster_host_agent_gh_sha256=pins, github_runner_cluster_host_agent_gh_url=archive.as_uri(), github_runner_cluster_host_agent_ansible_core_version="9.9")

    def test_gh_is_installed_from_the_pinned_archive_alone(self) -> None:
        done = self.install_gh()
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual([path.name for path in (self.work / "agent").iterdir()], ["gh-9.8.7"])
        installed = self.work / "agent" / "gh-9.8.7" / "bin" / "gh"
        self.assertEqual(installed.stat().st_mode & 0o777, 0o755)
        self.assertIn("changed=0", self.install_gh().stdout)

    def test_a_gh_of_another_checksum_is_not_installed(self) -> None:
        done = self.install_gh(b"another gh")
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("checksum", done.stdout)
        self.assertFalse((self.work / "agent" / "gh-9.8.7").exists())

    def test_gh_is_pinned_for_every_platform_the_interpreter_is(self) -> None:
        pins = DEFAULTS["github_runner_cluster_host_agent_gh_sha256"]
        facts = str(yaml.safe_load((TASKS / "host_agent_pins.yml").read_text()))
        self.assertEqual(len(pins), len(InterpreterTest.PINS["github_runner_standalone_python_platform_sha256"]))
        for archive, checksum in pins.items():
            self.assertRegex(checksum, r"^[0-9a-f]{64}$", archive)
            self.assertIn(archive, facts)

    def test_gh_is_in_place_before_the_directory_is_checked_and_an_old_one_goes(self) -> None:
        tasks = list(flatten(yaml.safe_load((TASKS / "host_agent_install.yml").read_text())))
        included = [task.get("ansible.builtin.include_tasks") for task in tasks]
        self.assertLess(included.index("host_agent_gh.yml"), included.index("host_agent_check.yml"))
        [left] = [task for task in tasks if task.get("name") == "Read what an earlier interpreter or gh left"]
        self.assertLessEqual({"gh-*", ".gh-staging", "gh.archive"}, set(left["ansible.builtin.find"]["patterns"]))

    def test_an_untrusted_agent_directory_fails_the_play_before_anything_after_the_check(self) -> None:
        if os.getuid() == 0:
            self.skipTest("needs a directory root does not own")
        for name in ("agent", "units"):
            (self.work / name).mkdir()
        later = self.work / "credential.json"
        write = {"ansible.builtin.copy": {"content": "x", "dest": str(later)}}
        done = self.play([self.include("host_agent_check.yml"), write], github_runner_cluster_host_agent_interpreter=sys.executable)
        self.assertNotEqual(done.returncode, 0, done.stdout)
        self.assertIn("Refusing to run", done.stdout)
        self.assertFalse(later.exists())


class InstallTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tasks = [task for name in ("host_agent.yml", "host_agent_install.yml", "host_agent_pins.yml") for task in flatten(yaml.safe_load((TASKS / name).read_text()))]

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


class LocaleTest(unittest.TestCase):
    """Ansible refuses to start in a locale the host has not generated, and a Linux server need not have any language's: C.UTF-8 is built into glibc. macOS has en_US.UTF-8."""

    def environment(self, platform: str) -> dict[str, str]:
        configuration = {"home": "/h", "user": "u", "path": "/bin", "docker_environment": {}}
        with mock.patch.object(agent.sys, "platform", platform):
            return agent._environment(configuration)

    def test_linux_uses_the_locale_every_glibc_has(self) -> None:
        self.assertEqual(self.environment("linux")["LANG"], "C.UTF-8")

    def test_macos_keeps_its_own(self) -> None:
        self.assertEqual(self.environment("darwin")["LANG"], "en_US.UTF-8")


class RoleUserGroupsTest(unittest.TestCase):
    def test_no_more_groups_are_passed_than_the_system_takes(self) -> None:
        user = mock.Mock(pw_uid=501, pw_gid=20, pw_name="runner")
        groups = [20, *range(100, 122)]
        with mock.patch.object(agent.pwd, "getpwnam", return_value=user), mock.patch.object(agent.os, "geteuid", return_value=0), mock.patch.object(agent.os, "getgrouplist", return_value=groups), mock.patch.object(agent.os, "sysconf", return_value=16):
            identity = agent._as_user({"user": "runner"})
        self.assertEqual(identity["extra_groups"], groups[:16])


if __name__ == "__main__":
    unittest.main()
