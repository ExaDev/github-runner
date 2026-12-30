"""Tests that the github_runner_arc role runs under --check against a cluster that has none of its namespaces yet. kubernetes.core runs check mode as a server-side dry run, which refuses to create an object in a namespace that does not exist, and check mode never creates the namespace an earlier task would have, so every such object has to be reported as to be created (changed) instead of failing the run. The whole role is run (through tests/arc_check_mode/run.yml, with ansible-playbook) against stand-ins for kubernetes.core, kubectl and helm, and every apply in the role's task files is checked to carry the clauses that do this."""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from typing import Any

import yaml
from test_deploy_lock import KUBECTL

ROOT = Path(__file__).resolve().parents[2]
ROLE = ROOT / "roles" / "github_runner_arc"
RUN = ROOT / "tests" / "arc_check_mode" / "run.yml"
PENDING = "exadev.github_runner.k8s_namespace_pending"
# A call over several objects leaves those in a namespace that does not exist yet out of the call, and a task after it reports them.
LEFT_OUT = "exadev.github_runner.arc_in_namespaces"

_SPEC = importlib.util.spec_from_file_location("arc_k8s_api", ROOT / "plugins" / "test" / "k8s_api.py")
assert _SPEC is not None and _SPEC.loader is not None
k8s_api = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(k8s_api)

# Kinds that live in no namespace, so their creation cannot be refused for a missing one.
CLUSTER_SCOPED = {"ClusterRole", "ClusterRoleBinding", "CustomResourceDefinition", "Namespace", "Node", "PriorityClass"}
# Tasks whose definition is a lookup or a loop variable that only ever holds cluster-scoped objects.
CLUSTER_SCOPED_TASKS = {"Platform: create the priority class for the platform's own pods", "Platform: create the priority class of the runner pods room is held for", "ARC CRDs: apply them", "Create and mark the namespaces of {{ org | exadev.github_runner.arc_scope }}", "Node cache: the namespaces its RBAC lives in"}

BUILTIN_NAMESPACES = ["default", "kube-node-lease", "kube-public", "kube-system"]

# Stands in for kubernetes.core's modules. Every call is logged to STUB_CALLS with its arguments, and every object a present-state k8s call applies to STUB_LOG, a list of definitions object by object, stopping at the first failure as the real module does. As the API server's dry run does, k8s in check mode refuses to create an object in a namespace that is not in STUB_NAMESPACES, with the message kubernetes.core 7.0.0 reports for it; a lookup finds nothing, a patch or a removal of what is not there changes nothing. With STUB_OUTAGE set, its first apply finds the API server away, reported the way that variable names: an exception the module does not handle, or a failure with a message.
STUB_MODULE = """from ansible.module_utils.basic import AnsibleModule
import json, os

ARGUMENTS = ("api_version", "apply", "chart_ref", "chart_version", "create_namespace", "definition", "force_conflicts", "kind", "kubeconfig", "label_selectors", "merge_type", "name", "namespace", "patch", "release_namespace", "server_side", "set_values", "state", "values", "wait")


def main():
    module = AnsibleModule(argument_spec={key: {"type": "raw"} for key in ARGUMENTS}, supports_check_mode=True)
    params = module.params
    if os.environ.get("STUB_CALLS"):
        with open(os.environ["STUB_CALLS"], "a") as log:
            log.write(json.dumps({"module": MODULE, "params": {key: value for key, value in params.items() if value is not None}}) + "\\n")
    if MODULE == "k8s_info":
        namespaces = json.loads(os.environ["STUB_NAMESPACES"]) if params["kind"] == "Namespace" else []
        module.exit_json(changed=False, resources=[{"metadata": {"name": name}, "status": {"phase": "Active"}} for name in namespaces if params["name"] in (None, name)])
    if MODULE == "helm_info":
        module.exit_json(changed=False, status={})
    if MODULE != "k8s":
        module.exit_json(changed=True)
    if params["state"] in ("absent", "patched"):
        module.exit_json(changed=False, result={})
    definitions = params["definition"] or {}
    for definition in definitions if isinstance(definitions, list) else [definitions]:
        apply(module, params, definition)
    module.exit_json(changed=True, result=definitions)


def apply(module, params, definition):
    namespace = definition.get("metadata", {}).get("namespace") or params["namespace"]
    with open(os.environ["STUB_LOG"], "a") as log:
        log.write(json.dumps({"kind": definition.get("kind"), "namespace": namespace}) + "\\n")
    outage, marker = os.environ.get("STUB_OUTAGE"), os.environ["STUB_LOG"] + ".outage"
    after = int(os.environ.get("STUB_OUTAGE_AFTER") or 1)
    if outage and not os.path.exists(marker) and len(open(os.environ["STUB_LOG"]).readlines()) >= after:
        open(marker, "w").close()
        if outage == "exception":
            raise ConnectionRefusedError(111, "Connection refused")
        module.fail_json(msg="Failed to create object: [Errno 111] Connection refused")
    if namespace and module.check_mode and namespace not in json.loads(os.environ["STUB_NAMESPACES"]):
        status = {"kind": "Status", "apiVersion": "v1", "metadata": {}, "status": "Failure", "message": 'namespaces "%s" not found' % namespace, "reason": "NotFound", "details": {"name": namespace, "kind": "namespaces"}, "code": 404}
        verb = "apply" if params["apply"] else "create"
        module.fail_json(msg="Failed to %s object: %s\\n" % (verb, json.dumps(status, separators=(",", ":"))), reason="Not Found")


main()
"""

# Records each result of a kubernetes.core.k8s task, one per loop item.
CALLBACK = """import json, os
from ansible.plugins.callback import CallbackBase


class CallbackModule(CallbackBase):
    CALLBACK_VERSION = 2.0
    CALLBACK_TYPE = "aggregate"
    CALLBACK_NAME = "record_k8s"
    CALLBACK_NEEDS_ENABLED = True

    def record(self, result, failed):
        task = result._task
        if "what check mode cannot dry run" in task.get_name() and not result._result.get("skipped") and os.environ.get("STUB_UNCHECKED"):
            with open(os.environ["STUB_UNCHECKED"], "a") as log:
                log.write(json.dumps(result._result["msg"]) + "\\n")
        if task.action in ("k8s", "kubernetes.core.k8s") and "results" not in result._result and not result._result.get("skipped"):
            with open(os.environ["STUB_RESULTS"], "a") as log:
                log.write(json.dumps({"task": task.get_name(), "state": task.args.get("state", "present"), "changed": bool(result._result.get("changed")), "failed": failed}) + "\\n")

    def v2_playbook_on_task_start(self, task, is_conditional):
        if os.environ.get("STUB_TASKS"):
            with open(os.environ["STUB_TASKS"], "a") as log:
                log.write(json.dumps(task.get_name()) + "\\n")

    def v2_runner_on_ok(self, result):
        self.record(result, False)

    def v2_runner_on_failed(self, result, ignore_errors=False):
        self.record(result, True)

    v2_runner_item_on_ok = v2_runner_on_ok
    v2_runner_item_on_failed = v2_runner_on_failed
"""

SETTINGS = {
    "github_runner_arc_orgs": [{
        "name": "example",
        "app_id": 1,
        "installation_id": 2,
        "private_key": "-----BEGIN RSA PRIVATE KEY-----\nexample\n-----END RSA PRIVATE KEY-----",
        "image": "ghcr.io/example/runner:latest",
        "scale_set_profiles": [
            {"autoscale": True, "max_runners": 2},
            {"suffix": "-build", "max_runners": 1, "capabilities": ["pnpm-store"]},
        ],
    }],
    "github_runner_arc_capabilities": {"pnpm-store": {"node_cache": {"init_image": "docker.io/library/busybox:1.37.0@sha256:" + "2" * 64, "dirs": {"STORE": "pnpm"}}}},
    "github_runner_arc_kubeconfig_path": "",
    "github_runner_arc_heartbeat_gist_id": "example-gist",
    "github_runner_arc_heartbeat_gh_token": "example-token",
    "github_runner_arc_ghcr_username": "example",
    "github_runner_arc_ghcr_token": "example-token",
    "github_runner_arc_verify_image_pull": False,
    "github_runner_arc_node_label_key": "example/ci",
    "github_runner_arc_autoscaler_node_pressure_enabled": True,
    "github_runner_arc_autoscaler_floor": 1,
    "github_runner_arc_node_recovery_enabled": True,
    "github_runner_arc_role_controller_enabled": True,
    "github_runner_arc_reconciler_enabled": True,
    "github_runner_arc_reconciler_repository": "git@github.com:example/fleet.git",
    "github_runner_arc_reconciler_limit": "localhost",
    "github_runner_arc_registry_cache_enabled": True,
    "github_runner_arc_runner_reaper_enabled": True,
}


def run_role(namespaces: list[str], check: bool = True, playbook: Path = RUN, outage: str = "", settings: dict[str, Any] | None = None, trace: dict[str, list[Any]] | None = None, outage_after: int = 1) -> tuple[subprocess.CompletedProcess[str], list[dict[str, Any]], list[dict[str, Any]]]:
    """Run the role against a cluster holding the given namespaces (and those every cluster has from the start), and return the playbook's outcome, every object a present-state k8s call applied and every k8s result. A trace is filled with "tasks", the name of every task the run started, "modules", every kubernetes.core module call with its arguments, and "unchecked", the objects check mode reported without dry running them. outage_after is the object, counting from the first applied, at which the outage hits."""
    with tempfile.TemporaryDirectory() as temporary:
        work = Path(temporary)
        collection = work / "stubs" / "ansible_collections" / "kubernetes" / "core"
        (collection / "plugins" / "modules").mkdir(parents=True)
        (collection / "meta").mkdir()
        (collection / "meta" / "runtime.yml").write_text(yaml.safe_dump({"action_groups": {"k8s": ["k8s", "k8s_info", "k8s_json_patch"], "helm": ["helm", "helm_info"]}}))
        for module in ("k8s", "k8s_info", "k8s_json_patch", "helm", "helm_info"):
            (collection / "plugins" / "modules" / f"{module}.py").write_text(STUB_MODULE.replace("MODULE", repr(module)))
        (work / "callbacks").mkdir()
        (work / "callbacks" / "record_k8s.py").write_text(CALLBACK)
        (work / "bin").mkdir()
        # A real run takes the deploy lock, so kubectl keeps its Lease as test_deploy_lock.py's stand-in does; every other call answers ok.
        (work / "state").mkdir()
        (work / "bin" / "lease-kubectl").write_text(f"#!{sys.executable}\n" + textwrap.dedent(KUBECTL).lstrip().removeprefix("#!/usr/bin/env python3\n"))
        (work / "bin" / "kubectl").write_text('#!/bin/sh\ncase "$1 $2" in "get lease"|"create -f"|"replace -f") exec "$(dirname "$0")/lease-kubectl" "$@" ;; esac\necho ok\n')
        (work / "bin" / "helm").write_text("#!/bin/sh\necho v4.1.0\n")
        for tool in ("lease-kubectl", "kubectl", "helm"):
            (work / "bin" / tool).chmod(0o755)
        extra = work / "extra.json"
        # The role installs its Kubernetes client into a virtualenv unless the host already runs that virtualenv's Python, so this run names the interpreter running these tests as that one.
        extra.write_text(json.dumps({**SETTINGS, **(settings or {}), "ansible_python_interpreter": f"{Path(sys.executable).parent}/python3", "github_runner_k8s_client_venv_path": str(Path(sys.executable).parent.parent)}))
        calls, results = work / "calls.jsonl", work / "results.jsonl"
        env = {
            **os.environ,
            "PATH": os.pathsep.join([str(work / "bin"), os.environ["PATH"]]),
            "ANSIBLE_COLLECTIONS_PATH": os.pathsep.join([str(work / "stubs"), str(ROOT / "playbooks" / "collections")]),
            "ANSIBLE_CALLBACK_PLUGINS": str(work / "callbacks"),
            "ANSIBLE_CALLBACKS_ENABLED": "record_k8s",
            "ANSIBLE_LOCALHOST_WARNING": "false",
            "ANSIBLE_INVENTORY_UNPARSED_WARNING": "false",
            "ANSIBLE_HOME": str(work / "home"),
            "STUB_LOG": str(calls),
            "STATE": str(work / "state"),
            "STUB_RESULTS": str(results),
            "STUB_OUTAGE": outage,
            "STUB_OUTAGE_AFTER": str(outage_after),
            "STUB_TASKS": str(work / "tasks.jsonl"),
            "STUB_CALLS": str(work / "modules.jsonl"),
            "STUB_UNCHECKED": str(work / "unchecked.jsonl"),
            "STUB_NAMESPACES": json.dumps([*BUILTIN_NAMESPACES, *namespaces]),
        }
        command = [os.environ.get("ANSIBLE_PLAYBOOK", "ansible-playbook"), str(playbook), "-e", f"@{extra}", *(["--check"] if check else [])]
        completed = subprocess.run(command, env=env, cwd=work, capture_output=True, text=True, stdin=subprocess.DEVNULL, check=False, timeout=600)
        read = [[json.loads(line) for line in log.read_text().splitlines()] if log.exists() else [] for log in (calls, results)]
        if trace is not None:
            for key in ("tasks", "modules", "unchecked"):
                trace[key] = [json.loads(line) for line in (work / f"{key}.jsonl").read_text().splitlines()] if (work / f"{key}.jsonl").exists() else []
        return completed, read[0], read[1]


class EmptyClusterTest(unittest.TestCase):
    completed: subprocess.CompletedProcess[str]
    calls: list[dict[str, Any]]
    results: list[dict[str, Any]]

    trace: dict[str, list[Any]]

    @classmethod
    def setUpClass(cls) -> None:
        cls.trace = {}
        cls.completed, cls.calls, cls.results = run_role([], trace=cls.trace)

    def test_the_run_succeeds(self) -> None:
        self.assertEqual(self.completed.returncode, 0, self.completed.stdout + self.completed.stderr)

    def test_every_object_it_would_create_is_reported_as_changed(self) -> None:
        self.assertEqual([result for result in self.results if result["failed"]], [])
        # A removal or a patch of what is not there changes nothing.
        self.assertEqual([result for result in self.results if result["state"] not in ("absent", "patched") and not result["changed"]], [], self.completed.stdout)

    def test_it_dry_runs_or_reports_every_object_a_real_run_applies(self) -> None:
        real, applied, _ = run_role([], check=False)
        self.assertEqual(real.returncode, 0, real.stdout + real.stderr)
        reported = [entry.split("/") for entries in self.trace["unchecked"] for entry in entries]
        dry_run = {(call["kind"], call["namespace"]) for call in self.calls} | {(parts[0], parts[1] if len(parts) == 3 else None) for parts in reported}
        namespaced = {(call["kind"], call["namespace"]) for call in applied if call["namespace"]}
        self.assertEqual({pair for pair in namespaced if pair not in dry_run and (pair[0], None) not in dry_run}, set(), self.completed.stdout)

    def test_it_reaches_every_namespace_it_creates(self) -> None:
        self.assertEqual(
            ({call["namespace"] for call in self.calls if call["namespace"]} | {parts.split("/")[1] for entries in self.trace["unchecked"] for parts in entries if parts.count("/") == 2}) - set(BUILTIN_NAMESPACES),
            {"github-runner-platform", "actions-runner-controller", "github-runner-registry-cache", "arc-runners-example", "arc-runners-example-build"},
            self.completed.stdout,
        )


class OtherFailureTest(unittest.TestCase):
    def test_a_real_run_still_fails_on_a_namespace_that_does_not_exist(self) -> None:
        namespace = "arc-runners-example"
        refused = {"failed": True, "msg": f'Failed to create object: {{"message":"namespaces \\"{namespace}\\" not found"}}'}
        self.assertTrue(k8s_api.k8s_namespace_pending(refused, [namespace], True))
        self.assertFalse(k8s_api.k8s_namespace_pending(refused, [namespace], False))
        self.assertFalse(k8s_api.k8s_namespace_pending(refused, ["someone-elses"], True))
        self.assertFalse(k8s_api.k8s_namespace_pending({**refused, "failed": False}, [namespace], True))
        self.assertFalse(k8s_api.k8s_namespace_pending({"failed": True, "msg": "Failed to create object: forbidden"}, [namespace], True))


def tasks_of(tasks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Every task of a list, with the tasks inside its blocks, rescues and always sections."""
    found: list[dict[str, Any]] = []
    for task in tasks:
        found.append(task)
        for key in ("block", "rescue", "always"):
            found.extend(tasks_of(task.get(key, [])))
    return found


class ClauseTest(unittest.TestCase):
    def test_every_apply_of_a_namespaced_object_tolerates_its_namespace_being_new(self) -> None:
        missing: list[str] = []
        applies = 0
        for path in sorted((ROLE / "tasks").glob("*.yml")):
            for task in tasks_of(yaml.safe_load(path.read_text()) or []):
                module = task.get("kubernetes.core.k8s")
                if module is None or module.get("state") in ("absent", "patched") or task["name"] in CLUSTER_SCOPED_TASKS:
                    continue
                definition = module.get("definition")
                if isinstance(definition, dict) and definition.get("kind") in CLUSTER_SCOPED:
                    continue
                applies += 1
                if LEFT_OUT in str(definition):
                    continue
                if not all(PENDING in str(task.get(key, "")) for key in ("failed_when", "changed_when")):
                    missing.append(f"{path.name}: {task['name']}")
        self.assertGreater(applies, 0)
        self.assertEqual(missing, [])


if __name__ == "__main__":
    unittest.main()
