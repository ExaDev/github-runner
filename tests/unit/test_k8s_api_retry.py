"""Tests for how the collection rides out a restart of the k3s server whose API a run talks to: the test that tells a transient API failure from any other (plugins/test/k8s_api.py), the bounded wait for /readyz each phase starts with (roles/github_runner_k8s_client/tasks/wait_for_api.yml), and the retry every looping kubernetes.core task carries, against stand-ins that refuse for a while and then answer."""

from __future__ import annotations

import importlib.util
import json
import os
import re
import socket
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from typing import Any

import yaml
from arc_role import locked_steps

ROOT = Path(__file__).resolve().parents[2]
ARC = ROOT / "roles" / "github_runner_arc"
CLUSTER = ROOT / "roles" / "github_runner_cluster"
PLUGIN = ROOT / "plugins" / "test" / "k8s_api.py"
WAIT = ROOT / "tests" / "k8s_api" / "wait.yml"
PRUNER_INSTALL = ROOT / "tests" / "node_cache_pruner" / "install.yml"
COLLECTIONS = ROOT / "playbooks" / "collections"

# What each client printed against a closed port, a port that accepts and closes the connection, and stub API servers that answered 503, 403, 422 or a failing /readyz: kubernetes.core 7.0.0 with the kubernetes Python client 36.0.3, kubectl and helm, captured for this test. Linux reports a refused connection as Errno 111, macOS as Errno 61.
REFUSED_MODULE = "Task failed: Module failed: HTTPSConnectionPool(host='127.0.0.1', port=6443): Max retries exceeded with url: /version (Caused by NewConnectionError(\"HTTPSConnection(host='127.0.0.1', port=6443): Failed to establish a new connection: [Errno 111] Connection refused\")): HTTPSConnection(host='127.0.0.1', port=6443): Failed to establish a new connection: [Errno 111] Connection refused"
TRANSIENT = {
    "k8s refused": {"failed": True, "msg": REFUSED_MODULE},
    "k8s TLS EOF": {"failed": True, "msg": "Task failed: Module failed: HTTPSConnectionPool(host='127.0.0.1', port=6443): Max retries exceeded with url: /version (Caused by SSLError(SSLEOFError(8, '[SSL: UNEXPECTED_EOF_WHILE_READING] EOF occurred in violation of protocol (_ssl.c:1081)'))): [SSL: UNEXPECTED_EOF_WHILE_READING] EOF occurred in violation of protocol (_ssl.c:1081)"},
    "k8s 503": {"failed": True, "reason": "Service Unavailable", "msg": 'Failed to retrieve requested object: {"kind": "Status", "apiVersion": "v1", "status": "Failure", "message": "the server is currently unable to handle the request", "reason": "ServiceUnavailable", "code": 503}'},
    "k8s_info 503": {"failed": True, "msg": "Exception '503\nReason: Service Unavailable\nHTTP response headers: HTTPHeaderDict({'Content-Type': 'application/json'})\nHTTP response body: {\"kind\": \"Status\", \"code\": 503}\n"},
    "kubectl refused": {"failed": True, "rc": 1, "stderr": "The connection to the server 127.0.0.1:6443 was refused - did you specify the right host or port?"},
    "kubectl EOF": {"failed": True, "rc": 1, "stderr": "Unable to connect to the server: EOF"},
    "kubectl 503": {"failed": True, "rc": 1, "stderr": "Error from server (ServiceUnavailable): the server is currently unable to handle the request"},
    "kubectl readyz failing": {"failed": True, "rc": 1, "stderr": 'Error from server (InternalError): an error on the server ("[+]ping ok\\n[-]etcd failed: reason withheld\\nreadyz check failed") has prevented the request from succeeding'},
    "helm refused": {"failed": True, "msg": 'Failure when executing Helm command. Exited 1.\nstdout: \nstderr: Error: kubernetes cluster unreachable: Get "https://127.0.0.1:6443/version": dial tcp 127.0.0.1:6443: connect: connection refused\n', "stderr": 'Error: kubernetes cluster unreachable: Get "https://127.0.0.1:6443/version": dial tcp 127.0.0.1:6443: connect: connection refused\n'},
    "helm EOF": {"failed": True, "msg": 'Failure when executing Helm command. Exited 1.\nstdout: \nstderr: Error: kubernetes cluster unreachable: Get "https://127.0.0.1:6443/version": EOF - error from a previous attempt: read tcp 127.0.0.1:63563->127.0.0.1:6443: read: connection reset by peer\n'},
}
# What until sees of the same failures on ansible-core 2.19 and later (2.21.7 captured), where it judges a result before ansible-core has written a message for an exception the module did not handle: kubernetes.core's k8s and k8s_info raise the client's connection error when they create the API client, so a refused or cut connection shows as failed with an exception and no msg at all. Before 2.19 the same crash shows as MODULE FAILURE with the traceback in module_stderr.
TRANSIENT_AT_UNTIL = {
    "k8s refused or cut, ansible-core 2.19 and later": {"changed": False, "failed": True, "exception": "(traceback unavailable)", "attempts": 1},
    "k8s refused, ansible-core before 2.19": {"failed": True, "msg": "MODULE FAILURE\nSee stdout/stderr for the exact error", "module_stderr": "Traceback (most recent call last):\n  ...\nurllib3.exceptions.NewConnectionError: <urllib3.connection.HTTPSConnection object at 0x7f>: Failed to establish a new connection: [Errno 111] Connection refused\n", "rc": 1},
}
NOT_TRANSIENT = {
    "succeeded": {"failed": False, "changed": True},
    "succeeded after a refusal it recovered from": {"failed": False, "msg": "Connection refused earlier, then applied"},
    "k8s 403": {"failed": True, "reason": "Forbidden", "msg": 'Failed to retrieve requested object: {"kind": "Status", "apiVersion": "v1", "status": "Failure", "message": "configmaps \\"x\\" is forbidden", "reason": "Forbidden", "code": 403}'},
    "k8s 422": {"failed": True, "reason": "Unprocessable Content", "msg": 'Failed to create object: {"kind": "Status", "apiVersion": "v1", "status": "Failure", "message": "ConfigMap \\"x\\" is invalid", "reason": "Invalid", "code": 422}'},
    "k8s_info 403": {"failed": True, "msg": "Exception '403\nReason: Forbidden\nHTTP response body: {\"kind\": \"Status\", \"code\": 403}\n"},
    "kubectl 403": {"failed": True, "rc": 1, "stderr": "Error from server (Forbidden): nodes is forbidden: User \"x\" cannot list resource \"nodes\""},
    "helm 403": {"failed": True, "msg": "Failure when executing Helm command. Exited 1.\nstdout: \nstderr: Error: list: failed to list: secrets is forbidden\n"},
    "validation": {"failed": True, "msg": "Failed to load resource definition: mapping values are not allowed here"},
    "kubeconfig missing": {"failed": True, "msg": "Could not create API client: Invalid kube-config file. No configuration found."},
    "a skipped task": {"skipped": True, "changed": False},
    "k8s 403 at until, which keeps its msg": {"changed": False, "failed": True, "exception": "(traceback unavailable)", "msg": "Failed to retrieve requested object: {\"kind\": \"Status\", \"reason\": \"Forbidden\", \"code\": 403}", "reason": "Forbidden"},
    "kubeconfig not found at until": {"changed": False, "failed": True, "exception": "(traceback unavailable)", "msg": "Could not find or access '/nonexistent/kc.yaml' on the Ansible Controller."},
    "kubernetes library missing at until": {"changed": False, "failed": True, "exception": "(traceback unavailable)", "msg": "Failed to import the required Python library (kubernetes) on host's Python /usr/bin/python3."},
    "a module crash before 2.19 that is not a connection error": {"failed": True, "msg": "MODULE FAILURE\nSee stdout/stderr for the exact error", "module_stderr": "Traceback (most recent call last):\nTypeError: unsupported operand\n", "rc": 1},
}


def load_plugin() -> Any:
    spec = importlib.util.spec_from_file_location("k8s_api_tests", PLUGIN)
    assert spec is not None and spec.loader is not None, f"no test plugin at {PLUGIN}"
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TransientTest(unittest.TestCase):
    def test_a_refused_reset_or_cut_connection_or_an_unready_server_is_transient(self) -> None:
        transient = load_plugin().TestModule().tests()["k8s_api_transient"]
        for case, result in {**TRANSIENT, **TRANSIENT_AT_UNTIL}.items():
            with self.subTest(case=case):
                self.assertTrue(transient(result))

    def test_a_refusal_by_the_api_a_bad_object_or_a_success_is_not(self) -> None:
        transient = load_plugin().TestModule().tests()["k8s_api_transient"]
        for case, result in NOT_TRANSIENT.items():
            with self.subTest(case=case):
                self.assertFalse(transient(result))

    def test_each_item_of_a_looped_result_is_judged_on_its_own(self) -> None:
        transient = load_plugin().TestModule().tests()["k8s_api_transient"]
        self.assertFalse(transient({"failed": True, "msg": "One or more items failed", "results": [TRANSIENT["k8s refused"]]}))


# Stands in for kubectl: `get --raw /readyz` connects to the API stand-in at STUB_PORT and prints what kubectl prints for a refused connection when nothing listens there, and "ok" once something does. With STUB_FORBIDDEN set it is refused by the API instead. Each call is counted in STUB_LOG once its outcome is settled, so a test that opens the port after seeing N calls knows those N were refused.
FAKE_KUBECTL = """#!/usr/bin/env python3
import atexit, os, socket, sys
def record():
    with open(os.environ["STUB_LOG"], "a") as log:
        log.write(" ".join(sys.argv[1:]) + " KUBECONFIG=" + os.environ.get("KUBECONFIG", "") + "\\n")
atexit.register(record)
if sys.argv[1:4] != ["get", "--raw", "/readyz"]:
    sys.exit("unexpected arguments: " + " ".join(sys.argv[1:]))
# As kubectl does: given --request-timeout and no kubeconfig, it no longer takes a pod's in-cluster credentials and dials localhost.
if os.environ.get("KUBERNETES_SERVICE_HOST") and not os.environ.get("KUBECONFIG") and any(a.startswith("--request-timeout") for a in sys.argv[1:]):
    sys.exit("The connection to the server localhost:8080 was refused - did you specify the right host or port?")
if os.environ.get("STUB_FORBIDDEN"):
    sys.exit('Error from server (Forbidden): forbidden: User "system:anonymous" cannot get path "/readyz"')
try:
    socket.create_connection(("127.0.0.1", int(os.environ["STUB_PORT"])), timeout=2).close()
except ConnectionRefusedError:
    sys.exit("The connection to the server 127.0.0.1:" + os.environ["STUB_PORT"] + " was refused - did you specify the right host or port?")
print("ok")
"""


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port: int = probe.getsockname()[1]
        return port


class WaitForApiTest(unittest.TestCase):
    def setUp(self) -> None:
        self.work = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: subprocess.run(["rm", "-rf", str(self.work)], check=True))
        bin_dir = self.work / "bin"
        bin_dir.mkdir()
        (bin_dir / "kubectl").write_text(FAKE_KUBECTL)
        (bin_dir / "kubectl").chmod(0o755)
        self.log = self.work / "kubectl.log"
        self.port = free_port()
        # Stands in for coreutils' or busybox's timeout, which the reconciler's image has and a Mac running these tests may not.
        (bin_dir / "timeout").write_text('#!/bin/sh\necho "$1" >> "$STUB_LOG.timeout"\nshift\nexec "$@"\n')
        (bin_dir / "timeout").chmod(0o755)
        self.env = {**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}", "STUB_LOG": str(self.log), "STUB_PORT": str(self.port), "ANSIBLE_COLLECTIONS_PATH": str(COLLECTIONS), "ANSIBLE_LOCALHOST_WARNING": "false", "ANSIBLE_INVENTORY_UNPARSED_WARNING": "false", "ANSIBLE_HOME": str(self.work / "home")}

    def wait(self, retries: int, kubeconfig: str = "", **env: str) -> subprocess.CompletedProcess[str]:
        variables = {"github_runner_k8s_client_api_kubeconfig": kubeconfig, "github_runner_k8s_client_api_retries": retries, "github_runner_k8s_client_api_delay": 1}
        extra = self.work / "extra.json"
        extra.write_text(json.dumps(variables))
        return subprocess.run([os.environ.get("ANSIBLE_PLAYBOOK", "ansible-playbook"), str(WAIT), "-e", f"@{extra}"], env=self.env | env, cwd=self.work, capture_output=True, text=True, stdin=subprocess.DEVNULL, check=False, timeout=120)

    def calls(self) -> list[str]:
        return self.log.read_text().splitlines() if self.log.exists() else []

    def test_the_wait_rides_out_an_api_that_refuses_for_a_while_and_then_answers(self) -> None:
        listener = socket.socket()
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.addCleanup(listener.close)

        def answer_later() -> None:
            # Until this one is past, every attempt is refused, as a restarting k3s's published port refuses.
            while len(self.calls()) < 3:
                time.sleep(0.05)
            listener.bind(("127.0.0.1", self.port))
            listener.listen(8)

        starter = threading.Thread(target=answer_later, daemon=True)
        starter.start()
        completed = self.wait(retries=10, kubeconfig="/srv/kubeconfig.yaml")
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        calls = self.calls()
        self.assertGreaterEqual(len(calls), 3, calls)
        self.assertTrue(all(call.endswith("KUBECONFIG=/srv/kubeconfig.yaml") for call in calls), calls)

    def test_the_wait_is_bounded_and_fails_when_the_api_never_answers(self) -> None:
        completed = self.wait(retries=2)
        self.assertNotEqual(completed.returncode, 0, completed.stdout)
        # The first attempt and its two retries.
        self.assertEqual(len(self.calls()), 3, self.calls())
        self.assertIn("was refused", completed.stdout)

    def test_the_wait_does_not_retry_an_api_that_refuses_the_request(self) -> None:
        listener = socket.socket()
        self.addCleanup(listener.close)
        listener.bind(("127.0.0.1", self.port))
        listener.listen(8)
        completed = self.wait(retries=10, STUB_FORBIDDEN="1")
        self.assertNotEqual(completed.returncode, 0, completed.stdout)
        self.assertEqual(len(self.calls()), 1, self.calls())

    def test_in_a_pod_with_no_kubeconfig_the_wait_keeps_the_in_cluster_credentials_and_is_still_bounded(self) -> None:
        listener = socket.socket()
        self.addCleanup(listener.close)
        listener.bind(("127.0.0.1", self.port))
        listener.listen(8)
        completed = self.wait(retries=1, KUBERNETES_SERVICE_HOST="10.43.0.1", KUBECONFIG="")
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        self.assertEqual(self.calls(), ["get --raw /readyz KUBECONFIG="])
        self.assertEqual((self.work / "kubectl.log.timeout").read_text().splitlines(), ["10"])

    def test_with_no_kubeconfig_the_wait_leaves_kubectl_to_its_own(self) -> None:
        listener = socket.socket()
        self.addCleanup(listener.close)
        listener.bind(("127.0.0.1", self.port))
        listener.listen(8)
        completed = self.wait(retries=1, KUBECONFIG="/from/the/environment")
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        self.assertEqual(self.calls(), ["get --raw /readyz --request-timeout=10s KUBECONFIG=/from/the/environment"])


# Stands in for kubernetes.core's k8s and k8s_info, as the pruner install tasks call them: the first STUB_FAILURES calls that apply an object fail, as calls do while a k3s server restarts, and every call after them succeeds. STUB_FAILURE "raise" raises a refused connection out of the module as kubernetes.core does when it creates its client; otherwise it holds fail_json's arguments, an API refusal's. Each call is recorded in STUB_LOG with whether it failed.
FLAKY_MODULE = """from ansible.module_utils.basic import AnsibleModule
import json, os

ARGUMENTS = ("api_version", "apply", "definition", "kind", "label_selectors", "name", "namespace", "state", "wait")


def main():
    module = AnsibleModule(argument_spec={key: {"type": "raw"} for key in ARGUMENTS}, supports_check_mode=True)
    log_path = os.environ["STUB_LOG"]
    failed = sum(json.loads(line)["failed"] for line in open(log_path)) if os.path.exists(log_path) else 0
    failing = module.params["definition"] is not None and failed < int(os.environ["STUB_FAILURES"])
    with open(log_path, "a") as log:
        log.write(json.dumps({"module": MODULE, "failed": failing, **module.params}) + "\\n")
    if failing:
        failure = json.loads(os.environ["STUB_FAILURE"])
        if failure == "raise":
            # As kubernetes.core's get_api_client lets the client's connection error out of the module.
            raise ConnectionRefusedError(111, "Connection refused")
        module.fail_json(**failure)
    module.exit_json(changed=False, resources=[])


main()
"""

PRUNER_PROFILES = [{"namespace": "arc-a", "release": "main", "target": "arc-a/main", "capabilities": ["pnpm-store"], "capability_store": False}]
PRUNER_VARIABLES = {
    "github_runner_arc_fleet": {"profiles": PRUNER_PROFILES},
    "github_runner_arc_capabilities": {"pnpm-store": {"node_cache": {"init_image": "docker.io/library/busybox:1.37.0@sha256:" + "2" * 64, "dirs": {"STORE": "pnpm"}}}},
    "github_runner_arc_node_label_key": "example/ci",
    "github_runner_arc_node_label_value": "true",
    "github_runner_arc_pull_secret_in_use": False,
    "github_runner_arc_manage_image_pull_secret": False,
    "github_runner_arc_image_pull_secret_source": "none",
    "github_runner_arc_image_pull_secret_name": "pull",
    "github_runner_arc_api_retries": 3,
    "github_runner_arc_api_delay": 0,
}


class LoopRetryTest(unittest.TestCase):
    """The run this fix is for failed on item 1 of the 217 the pruner install loop applies, while the ARC host's k3s restarted."""

    def install(self, failures: int, failure: dict[str, Any] | str) -> tuple[subprocess.CompletedProcess[str], list[dict[str, Any]]]:
        with tempfile.TemporaryDirectory() as work:
            modules = Path(work) / "stubs" / "ansible_collections" / "kubernetes" / "core" / "plugins" / "modules"
            modules.mkdir(parents=True)
            for module in ("k8s", "k8s_info"):
                (modules / f"{module}.py").write_text(FLAKY_MODULE.replace("MODULE", repr(module)))
            log = Path(work) / "calls.jsonl"
            extra = Path(work) / "extra.json"
            extra.write_text(json.dumps(PRUNER_VARIABLES))
            env = {**os.environ, "ANSIBLE_COLLECTIONS_PATH": os.pathsep.join([str(Path(work) / "stubs"), str(COLLECTIONS)]), "ANSIBLE_LOCALHOST_WARNING": "false", "ANSIBLE_INVENTORY_UNPARSED_WARNING": "false", "ANSIBLE_HOME": str(Path(work) / "home"), "STUB_LOG": str(log), "STUB_FAILURES": str(failures), "STUB_FAILURE": json.dumps(failure)}
            completed = subprocess.run([os.environ.get("ANSIBLE_PLAYBOOK", "ansible-playbook"), str(PRUNER_INSTALL), "-e", f"@{extra}"], env=env, cwd=work, capture_output=True, text=True, stdin=subprocess.DEVNULL, check=False, timeout=300)
            calls = [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []
            return completed, calls

    def applied(self, calls: list[dict[str, Any]]) -> list[tuple[str, str]]:
        return [(call["definition"]["kind"], call["definition"]["metadata"]["name"]) for call in calls if call.get("definition") and not call["failed"]]

    def test_a_restart_during_the_install_loop_is_ridden_out_and_every_resource_is_applied(self) -> None:
        healthy, healthy_calls = self.install(0, {})
        self.assertEqual(healthy.returncode, 0, healthy.stdout + healthy.stderr)
        expected = self.applied(healthy_calls)
        self.assertTrue(expected)
        # The first object applied is refused three times, every retry the settings allow, and then the API answers.
        completed, calls = self.install(3, "raise")
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        self.assertEqual(sum(call["failed"] for call in calls), 3)
        self.assertEqual(self.applied(calls), expected)

    def test_an_api_refusal_fails_the_loop_on_its_first_attempt(self) -> None:
        for case in ("k8s 403", "k8s 422"):
            with self.subTest(case=case):
                completed, calls = self.install(1, {key: value for key, value in NOT_TRANSIENT[case].items() if key != "failed"})
                self.assertNotEqual(completed.returncode, 0, completed.stdout)
                # The refused object is asked for once; the loop goes on to its other items, as an Ansible loop does, and the task then fails.
                [refused] = [call for call in calls if call["failed"]]
                key = (refused["definition"]["kind"], refused["definition"]["metadata"]["name"])
                self.assertEqual(sum(1 for call in calls if call.get("definition") and (call["definition"]["kind"], call["definition"]["metadata"]["name"]) == key), 1, calls)


UNTIL = "{register} is not failed or {register} is not exadev.github_runner.k8s_api_transient"
POLL_UNTIL = "(" + UNTIL + ") and ({register} is failed or "
# helm's subcommands that never reach a cluster: show reads a chart, version the client.
HELM_CLIENT_ONLY = ("show", "version")


def calls_the_api(task: dict[str, Any]) -> bool:
    """Whether a task calls a Kubernetes API: a kubernetes.core module, or helm run as a command with a subcommand that reaches the cluster."""
    if any(key.startswith("kubernetes.core.") for key in task):
        return True
    command = task.get("ansible.builtin.command")
    argv = command.get("argv") if isinstance(command, dict) else None
    if isinstance(argv, str):
        # A templated argv: its first two quoted words are the program and the subcommand.
        argv = re.findall(r"'([^']+)'", argv)[:2]
    return isinstance(argv, list) and len(argv) > 1 and argv[0] == "helm" and argv[1] not in HELM_CLIENT_ONLY


def tasks_in(path: Path) -> list[dict[str, Any]]:
    """Every task of a task file, the ones inside blocks, rescues and always sections included."""
    found: list[dict[str, Any]] = []

    def walk(tasks: list[Any] | None) -> None:
        for task in tasks or []:
            if not isinstance(task, dict):
                continue
            found.append(task)
            for section in ("block", "rescue", "always"):
                walk(task.get(section))

    walk(yaml.safe_load(path.read_text()))
    return found


class WiringTest(unittest.TestCase):
    def test_every_call_either_role_makes_to_the_api_retries_transient_failures_and_only_those(self) -> None:
        # Every kubernetes.core task, looping or not, and every helm command that reaches the cluster: a restart can begin after a phase's wait and before any one of them.
        checked = 0
        for role, prefix in ((ARC, "github_runner_arc"), (CLUSTER, "github_runner_cluster")):
            for path in sorted((role / "tasks").rglob("*.yml")):
                for task in tasks_in(path):
                    if not calls_the_api(task):
                        continue
                    checked += 1
                    with self.subTest(file=str(path.relative_to(role)), task=task.get("name")):
                        register = task.get("register")
                        self.assertIsInstance(register, str)
                        until = task.get("until")
                        # A task that polls for a condition stops on a non-transient failure too, and otherwise once it succeeds with the condition met.
                        self.assertTrue(until == UNTIL.format(register=register) or str(until).startswith(POLL_UNTIL.format(register=register)), until)
                        self.assertEqual(task.get("retries"), f"{{{{ {prefix}_api_retries }}}}")
                        self.assertEqual(task.get("delay"), f"{{{{ {prefix}_api_delay }}}}")
        self.assertGreater(checked, 90)

    def test_neither_role_reads_the_api_through_a_lookup(self) -> None:
        # A lookup runs on the controller and cannot take until, so it would get no retry; a k8s_info task reads the same and can.
        for role in (ARC, CLUSTER):
            for path in sorted(role.rglob("*")):
                if path.is_file() and path.suffix in (".yml", ".yaml", ".j2"):
                    with self.subTest(file=str(path.relative_to(ROOT))):
                        self.assertIsNone(re.search(r"""(query|lookup)\(\s*['"]kubernetes\.core\.""", path.read_text()))

    def test_each_arc_phase_that_talks_to_the_cluster_starts_by_waiting_for_its_api(self) -> None:
        included = [task.get("ansible.builtin.include_tasks") for task in locked_steps()]
        phases = ["check_existing_secrets.yml", "mint_app_pull_token.yml", "taint_nodes.yml", "label_nodes.yml", "install_priority_class.yml", "install_node_recovery.yml", "install_fleet_role.yml", "install_reconciler.yml", "install_platform.yml", "install_crds.yml", "install_controller.yml", "install_node_cache_pruner.yml", "install_registry_cache.yml", "install_org.yml", "remove_departed_scale_sets.yml", "record_deployed_state.yml", "publish_host_state.yml"]
        for phase in phases:
            with self.subTest(phase=phase):
                self.assertEqual(included[included.index(phase) - 1], "wait_for_api.yml")
        # Both taint phases wait too; included.index above finds the first.
        taint_phases = [index for index, name in enumerate(included) if name == "taint_nodes.yml"]
        self.assertEqual([included[index - 1] for index in taint_phases], ["wait_for_api.yml"] * 2)
        # Reading the nodes for the overlap check follows the last change to their labels and taints (releasing the role's own taints), under the same wait.
        self.assertEqual(included.index("check_measured_overlap.yml"), taint_phases[-1] + 1)

    def test_each_cluster_phase_that_reads_the_api_from_the_host_starts_by_waiting_for_it(self) -> None:
        main = yaml.safe_load((CLUSTER / "tasks" / "main.yml").read_text())
        included = [task.get("ansible.builtin.include_tasks") for task in main]
        for phase in ("wait_for_nodes.yml", "cluster_dns.yml", "record_deployed_state.yml"):
            with self.subTest(phase=phase):
                index = included.index(phase)
                self.assertEqual(included[index - 1], "wait_for_api.yml")
                self.assertEqual(main[index - 1].get("when"), main[index].get("when"))

    def test_each_role_waits_through_the_shared_task_file_with_its_own_settings(self) -> None:
        for role, prefix, kubeconfig in ((ARC, "github_runner_arc", "github_runner_arc_kubeconfig_path"), (CLUSTER, "github_runner_cluster", "github_runner_cluster_kubeconfig_path")):
            with self.subTest(role=role.name):
                [task] = yaml.safe_load((role / "tasks" / "wait_for_api.yml").read_text())
                self.assertEqual(task["ansible.builtin.include_role"], {"name": "github_runner_k8s_client", "tasks_from": "wait_for_api"})
                self.assertEqual(task["vars"], {"github_runner_k8s_client_api_kubeconfig": f"{{{{ {kubeconfig} }}}}", "github_runner_k8s_client_api_retries": f"{{{{ {prefix}_api_retries }}}}", "github_runner_k8s_client_api_delay": f"{{{{ {prefix}_api_delay }}}}"})

    def test_the_cluster_roles_own_version_stamp_retries_only_transient_failures(self) -> None:
        [stamp] = yaml.safe_load((CLUSTER / "tasks" / "record_deployed_state.yml").read_text())
        self.assertEqual(stamp["until"], UNTIL.format(register=stamp["register"]))
        self.assertEqual((stamp["retries"], stamp["delay"]), ("{{ github_runner_cluster_api_retries }}", "{{ github_runner_cluster_api_delay }}"))

    def test_the_defaults_cover_a_restart_of_a_starved_server(self) -> None:
        # The longest restart measured on the ARC host, from k3s starting to its API answering, was 166 s; the budget is that and a margin.
        for role, prefix in ((ARC, "github_runner_arc"), (CLUSTER, "github_runner_cluster")):
            with self.subTest(role=role.name):
                defaults = yaml.safe_load((role / "defaults" / "main.yml").read_text())
                self.assertGreaterEqual(defaults[f"{prefix}_api_retries"] * defaults[f"{prefix}_api_delay"], 166 * 1.5)


if __name__ == "__main__":
    unittest.main()
