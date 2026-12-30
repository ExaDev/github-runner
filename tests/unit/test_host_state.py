"""Tests for the host half's desired state: what tasks/publish_host_state.yml of the github_runner_arc role writes into the cluster for each host, run (through tests/host_state/publish.yml, with ansible-playbook) against stand-ins for kubernetes.core that record every call, for an inventory of which the play runs only one host."""

from __future__ import annotations

import base64
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[2]
ARC = ROOT / "roles" / "github_runner_arc"
PUBLISH = ROOT / "tests" / "host_state" / "publish.yml"
NAMESPACE = "github-runner-hosts"

# Made-up values, each unique, so that finding one anywhere says which leaked.
SECRETS = {
    "github_runner_cluster_k3s_token": "sentinel-k3s-token",
    "github_runner_cluster_tailscale_join_key": "sentinel-tailscale-join",
    "github_runner_cluster_tailscale_oauth_client_secret": "sentinel-oauth-secret",
    "github_runner_cluster_headscale_join_key": "sentinel-headscale-join",
    "github_runner_cluster_headscale_api_key": "sentinel-headscale-api",
    "github_runner_cluster_headscale_noise_private_key": "sentinel-noise-key",
}
LITESTREAM_SECRET = "sentinel-litestream-secret"
ACTUATOR_TOKEN = "sentinel-actuator-token"
# What no host is ever given: the credential that administers the tailnet.
NEVER_DELIVERED = "sentinel-oauth-secret"

STUB_MODULE = """from ansible.module_utils.basic import AnsibleModule
import json, os

ARGUMENTS = ("api_version", "apply", "definition", "kind", "label_selectors", "name", "namespace", "server_side_apply", "state")


def main():
    module = AnsibleModule(argument_spec={key: {"type": "raw"} for key in ARGUMENTS}, supports_check_mode=True)
    with open(os.environ["STUB_LOG"], "a") as log:
        log.write(json.dumps({"module": MODULE, "check_mode": module.check_mode, **module.params}) + "\\n")
    info = json.loads(os.environ.get("STUB_INFO", "{}"))
    kind, name = module.params.get("kind"), module.params.get("name")
    found = info.get(f"{kind}/{name}" if name else kind, []) if MODULE == "k8s_info" else []
    module.exit_json(changed=MODULE != "k8s_info", resources=found)


main()
"""


def b64(value: str) -> str:
    return base64.b64encode(value.encode()).decode()


ACTUATOR_SECRET = {"Secret/fleet-role-actuator-token": [{"kind": "Secret", "metadata": {"name": "fleet-role-actuator-token"}, "data": {"token": b64(ACTUATOR_TOKEN), "ca.crt": b64("test-ca")}}]}


def inventory(hosts: dict[str, dict[str, Any]] | None = None, outside: dict[str, dict[str, Any]] | None = None, **group_vars: Any) -> dict[str, Any]:
    """A cluster group of four: three servers, the first of which runs the play, and an agent."""
    members = hosts or {"controller": {}, "server-b": {}, "server-c": {}, "agent-a": {}}
    variables = {"github_runner_cluster_tailnet_domain": "example.ts.net", "ansible_connection": "local", **SECRETS, **group_vars}
    return {"all": {"vars": variables, "hosts": outside or {}, "children": {"github_runner_cluster": {"hosts": members}}}}


def run(tree: dict[str, Any], info: dict[str, list[dict[str, Any]]] | None = None, options: tuple[str, ...] = (), enabled: bool = True, running: bool = True) -> tuple[subprocess.CompletedProcess[str], list[dict[str, Any]]]:
    with tempfile.TemporaryDirectory() as work:
        modules = Path(work) / "stubs" / "ansible_collections" / "kubernetes" / "core" / "plugins" / "modules"
        modules.mkdir(parents=True)
        for module in ("k8s", "k8s_info"):
            (modules / f"{module}.py").write_text(STUB_MODULE.replace("MODULE", repr(module)))
        hosts_file = Path(work) / "inventory.yml"
        # Unsorted, since inventory order decides which hosts are servers.
        hosts_file.write_text(yaml.safe_dump(tree, sort_keys=False))
        log = Path(work) / "calls.jsonl"
        extra = Path(work) / "extra.json"
        extra.write_text(json.dumps({"github_runner_arc_host_state_enabled": enabled, "github_runner_arc_reconciler_running": running, "github_runner_arc_kubeconfig_path": ""}))
        env = {
            **os.environ,
            "ANSIBLE_COLLECTIONS_PATH": os.pathsep.join([str(Path(work) / "stubs"), str(ROOT / "playbooks" / "collections")]),
            "ANSIBLE_HOME": str(Path(work) / "home"),
            "STUB_LOG": str(log),
            "STUB_INFO": json.dumps(info or {}),
        }
        command = [os.environ.get("ANSIBLE_PLAYBOOK", "ansible-playbook"), "-i", str(hosts_file), str(PUBLISH), "-e", f"@{extra}", *options]
        completed = subprocess.run(command, env=env, cwd=work, capture_output=True, text=True, stdin=subprocess.DEVNULL, check=False)
        calls = [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []
        return completed, calls


def applied(calls: list[dict[str, Any]], kind: str) -> dict[str, dict[str, Any]]:
    return {call["definition"]["metadata"]["name"]: call["definition"] for call in calls if call["module"] == "k8s" and call["state"] != "absent" and call["definition"] and call["definition"]["kind"] == kind}


def data(secret: dict[str, Any]) -> dict[str, str]:
    return {key: base64.b64decode(value).decode() for key, value in secret["data"].items()}


def removed(calls: list[dict[str, Any]]) -> set[tuple[str, str]]:
    return {(call["kind"], call["name"]) for call in calls if call["module"] == "k8s" and call["state"] == "absent"}


class Published(unittest.TestCase):
    def publish(self, tree: dict[str, Any], **options: Any) -> tuple[dict[str, dict[str, str]], list[dict[str, Any]]]:
        completed, calls = run(tree, **options)
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        return {name.removeprefix("host-state-"): data(secret) for name, secret in applied(calls, "Secret").items()}, calls


class DesiredStateTest(Published):
    @classmethod
    def setUpClass(cls) -> None:
        completed, cls.calls = run(inventory())
        assert completed.returncode == 0, completed.stdout + completed.stderr
        cls.secrets = {name.removeprefix("host-state-"): data(secret) for name, secret in applied(cls.calls, "Secret").items()}
        cls.states = {name: json.loads(held["state.json"]) for name, held in cls.secrets.items()}

    def test_every_host_of_the_group_has_its_own_state_though_the_play_runs_one(self) -> None:
        self.assertEqual(set(self.states), {"controller", "server-b", "server-c", "agent-a"})

    def test_each_holds_the_token_and_join_key_and_nothing_else(self) -> None:
        for held in self.secrets.values():
            self.assertEqual(set(held), {"state.json", "k3s-token", "mesh-join-key"})
            self.assertEqual((held["k3s-token"], held["mesh-join-key"]), ("sentinel-k3s-token", "sentinel-tailscale-join"))

    def test_the_state_holds_no_secret(self) -> None:
        for state in self.states.values():
            self.assertNotIn("sentinel", json.dumps(state))

    def test_it_records_the_topology(self) -> None:
        agent = self.states["agent-a"]
        self.assertEqual(agent["schema_version"], 1)
        self.assertEqual(agent["node"]["inventory_role"], "agent")
        self.assertEqual(agent["node"]["role_authority"], "inventory")
        self.assertEqual(agent["node"]["server_url"], "https://controller.example.ts.net:6443")
        self.assertEqual(agent["cluster"]["bootstrap"], "controller")
        self.assertEqual([candidate["node_name"] for candidate in agent["api_candidates"]], ["controller", "server-b", "server-c"])
        self.assertEqual({peer["node_name"] for peer in agent["peers"]}, {"controller", "server-b", "server-c"})
        self.assertEqual([candidate["node_name"] for candidate in self.states["server-b"]["api_candidates"]], ["controller", "server-c"])

    def test_it_carries_the_hosts_own_inventory_settings_without_control_side_ones(self) -> None:
        variables = self.states["agent-a"]["variables"]
        self.assertEqual(variables["github_runner_cluster_tailnet_domain"], "example.ts.net")
        self.assertEqual([name for name in variables if name in SECRETS or "join_key" in name], [])

    def test_each_account_may_read_only_its_own_secret(self) -> None:
        roles = applied(self.calls, "Role")
        bindings = applied(self.calls, "RoleBinding")
        accounts = applied(self.calls, "ServiceAccount")
        self.assertEqual(len(roles), 4)
        for host in self.states:
            self.assertEqual(roles[f"host-state-{host}"]["rules"], [{"apiGroups": [""], "resources": ["secrets"], "resourceNames": [f"host-state-{host}"], "verbs": ["get"]}])
            binding = bindings[f"host-state-{host}"]
            self.assertEqual(binding["roleRef"]["name"], f"host-state-{host}")
            self.assertEqual(binding["subjects"], [{"kind": "ServiceAccount", "name": f"host-agent-{host}", "namespace": NAMESPACE}])
            self.assertIs(accounts[f"host-agent-{host}"]["automountServiceAccountToken"], False)

    def test_secrets_are_applied_server_side_so_a_dropped_key_goes(self) -> None:
        writes = [call for call in self.calls if call["module"] == "k8s" and call["definition"] and call["definition"]["kind"] == "Secret"]
        self.assertTrue(writes)
        for call in writes:
            self.assertIs(call["apply"], True)
            self.assertIn("field_manager", call["server_side_apply"])
            self.assertNotIn("stringData", call["definition"])


class EvaluationTest(Published):
    def test_a_setting_built_from_the_controller_pods_facts_stops_the_publish(self) -> None:
        completed, calls = run(inventory({"controller": {"github_runner_cluster_dir": "{{ ansible_facts.env.HOME }}/runner"}, "agent-a": {}}))
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("controller: github_runner_cluster_dir cannot be evaluated", completed.stdout)
        self.assertEqual([call for call in calls if call["module"] == "k8s"], [])

    def test_a_nested_setting_of_a_host_outside_the_play_is_resolved(self) -> None:
        hosts = {"controller": {}, "server-b": {}, "server-c": {}, "agent-a": {"github_runner_cluster_compose_files": ["{{ example_file }}"]}}
        held, _ = self.publish(inventory(hosts, example_file="extra.yml"))
        self.assertEqual(json.loads(held["agent-a"]["state.json"])["variables"]["github_runner_cluster_compose_files"], ["extra.yml"])


class RoleControllerTest(Published):
    CONTROLLER = {"github_runner_cluster_role_controller": True, "github_runner_cluster_max_servers": 5}
    HOSTS = {"controller": {"github_runner_cluster_voter_eligible": True}, "server-b": {}, "server-c": {}, "standby": {"github_runner_cluster_node_role": "agent", "github_runner_cluster_voter_eligible": True}, "server-d": {"github_runner_cluster_node_role": "agent", "github_runner_cluster_voter_eligible": True}, "agent-a": {"github_runner_cluster_node_role": "agent"}}

    def test_servers_and_eligible_hosts_alone_get_the_actuator_credential(self) -> None:
        held, _ = self.publish(inventory(self.HOSTS, **self.CONTROLLER), info=ACTUATOR_SECRET)
        with_kubeconfig = {name for name, keys in held.items() if "actuator.kubeconfig" in keys}
        self.assertEqual(with_kubeconfig, {"controller", "server-b", "server-c", "standby", "server-d"})
        kubeconfig = yaml.safe_load(held["standby"]["actuator.kubeconfig"])
        self.assertEqual(kubeconfig["users"][0]["user"]["token"], ACTUATOR_TOKEN)
        self.assertEqual(kubeconfig["clusters"][0]["cluster"], {"server": "https://controller.example.ts.net:6443", "certificate-authority-data": b64("test-ca")})
        self.assertIn("server-b https://server-b.example.ts.net:6443\n", held["standby"]["join-urls"])

    def test_an_eligible_hosts_role_file_decides_its_role(self) -> None:
        held, _ = self.publish(inventory(self.HOSTS, **self.CONTROLLER), info=ACTUATOR_SECRET)
        node = json.loads(held["standby"]["state.json"])["node"]
        self.assertEqual((node["inventory_role"], node["role_authority"]), ("agent", "role_file"))

    def test_it_fails_before_writing_when_the_actuator_token_is_missing(self) -> None:
        completed, calls = run(inventory(self.HOSTS, **self.CONTROLLER))
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("fleet-role-actuator-token", completed.stdout)
        self.assertEqual([call for call in calls if call["module"] == "k8s"], [])


class HeadscaleTest(Published):
    def test_only_the_server_and_standby_hosts_get_the_servers_keys(self) -> None:
        tree = inventory(
            outside={"headscale": {}, "spare": {}},
            github_runner_cluster_mesh="headscale_hosted",
            github_runner_cluster_headscale_url="https://headscale.example.com",
            github_runner_cluster_headscale_host="headscale",
            github_runner_cluster_headscale_standby_host="spare",
            github_runner_cluster_headscale_litestream_replica={"url": "s3://example/headscale"},
            github_runner_cluster_headscale_litestream_env={"LITESTREAM_SECRET_ACCESS_KEY": LITESTREAM_SECRET},
        )
        held, _ = self.publish(tree)
        server_keys = {"headscale-api-key", "headscale-noise-private-key", "headscale-litestream-replica.json", "headscale-litestream-env.json"}
        for host in ("headscale", "spare"):
            self.assertEqual(set(held[host]), {"state.json", *server_keys})
        self.assertEqual(set(held["agent-a"]), {"state.json", "k3s-token", "mesh-join-key"})
        self.assertEqual(held["agent-a"]["mesh-join-key"], "sentinel-headscale-join")
        self.assertEqual(json.loads(held["spare"]["state.json"])["headscale"]["part"], "standby")
        self.assertEqual(json.loads(held["agent-a"]["state.json"])["cluster"]["headscale"], {"url": "https://headscale.example.com", "server": "headscale", "standby": "spare"})

    def test_a_standby_whose_keys_are_not_supplied_stops_the_publish(self) -> None:
        # The standby has no server of its own to take these from, and the controller cannot read the server's copies.
        for variable in ("github_runner_cluster_headscale_api_key", "github_runner_cluster_headscale_noise_private_key"):
            with self.subTest(variable=variable):
                tree = inventory(outside={"headscale": {}, "spare": {}}, github_runner_cluster_mesh="headscale_hosted", github_runner_cluster_headscale_host="headscale", github_runner_cluster_headscale_standby_host="spare", **{variable: ""})
                completed, calls = run(tree)
                self.assertNotEqual(completed.returncode, 0)
                self.assertIn(variable, completed.stdout)
                self.assertEqual([call for call in calls if call["module"] == "k8s"], [])

    def test_a_join_key_only_the_headscale_host_holds_stops_the_publish(self) -> None:
        tree = inventory(github_runner_cluster_mesh="headscale_hosted", github_runner_cluster_headscale_join_key="")
        completed, calls = run(tree)
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("github_runner_cluster_headscale_join_key", completed.stdout)
        self.assertEqual([call for call in calls if call["module"] == "k8s"], [])


class SecrecyTest(unittest.TestCase):
    def assert_nothing_printed(self, completed: subprocess.CompletedProcess[str]) -> None:
        output = completed.stdout + completed.stderr
        for value in [*SECRETS.values(), ACTUATOR_TOKEN]:
            self.assertNotIn(value, output)
            self.assertNotIn(b64(value), output)

    def test_a_verbose_check_run_with_diff_prints_no_secret(self) -> None:
        completed, _ = run(inventory(github_runner_cluster_role_controller=True), info=ACTUATOR_SECRET, options=("--check", "--diff", "-vvv"))
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        self.assert_nothing_printed(completed)

    def test_a_failing_run_prints_no_secret(self) -> None:
        completed, _ = run(inventory(github_runner_cluster_k3s_token=""), options=("-vvv",))
        self.assertNotEqual(completed.returncode, 0)
        self.assert_nothing_printed(completed)

    def test_the_tailnets_administering_secret_reaches_no_host(self) -> None:
        completed, calls = run(inventory())
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        for secret in applied(calls, "Secret").values():
            self.assertNotIn(NEVER_DELIVERED, json.dumps(data(secret)))


class LifecycleTest(Published):
    @staticmethod
    def labelled(kind: str, *names: str) -> list[dict[str, Any]]:
        return [{"kind": kind, "metadata": {"name": name}} for name in names]

    def test_a_host_that_left_the_group_loses_its_objects(self) -> None:
        info = {"Secret": self.labelled("Secret", "host-state-gone", "host-state-agent-a"), "ServiceAccount": self.labelled("ServiceAccount", "host-agent-gone")}
        _, calls = self.publish(inventory(), info=info)
        self.assertEqual(removed(calls), {("Secret", "host-state-gone"), ("ServiceAccount", "host-agent-gone")})

    def test_turned_off_it_removes_every_hosts_objects_and_writes_nothing(self) -> None:
        info = {"Namespace/github-runner-hosts": self.labelled("Namespace", NAMESPACE), "Secret": self.labelled("Secret", "host-state-agent-a"), "Role": self.labelled("Role", "host-state-agent-a")}
        completed, calls = run(inventory(), info=info, enabled=False)
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        self.assertEqual(removed(calls), {("Secret", "host-state-agent-a"), ("Role", "host-state-agent-a")})
        self.assertEqual(applied(calls, "Secret"), {})

    def test_a_run_the_reconciler_did_not_start_writes_nothing(self) -> None:
        completed, calls = run(inventory(), running=False)
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        self.assertEqual(calls, [])

    def test_node_names_that_cannot_name_an_object_stop_the_publish(self) -> None:
        completed, calls = run(inventory({"controller": {}, "agent_a": {}}))
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("agent_a", completed.stdout)
        self.assertEqual([call for call in calls if call["module"] == "k8s"], [])


class ApplyAccessTest(Published):
    """The access a host needs to apply: the regrade Lease, the Node list and each server's etcd check, for the hosts whose own settings turn apply on."""

    NAME = "host-agent-apply"

    def apply_objects(self, calls: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
        kinds = ("ClusterRole", "ClusterRoleBinding", "Role", "RoleBinding")
        return {kind: applied(calls, kind)[self.NAME] for kind in kinds if self.NAME in applied(calls, kind)}

    def test_no_host_that_leaves_apply_off_gets_any(self) -> None:
        _, calls = self.publish(inventory())
        self.assertEqual(self.apply_objects(calls), {})

    def test_the_hosts_that_turn_it_on_alone_are_bound(self) -> None:
        hosts = {"controller": {}, "server-b": {}, "server-c": {}, "agent-a": {"github_runner_cluster_host_agent_apply": True}}
        _, calls = self.publish(inventory(hosts))
        objects = self.apply_objects(calls)
        self.assertEqual(set(objects), {"ClusterRole", "ClusterRoleBinding", "Role", "RoleBinding"})
        subjects = [{"kind": "ServiceAccount", "name": "host-agent-agent-a", "namespace": NAMESPACE}]
        self.assertEqual(objects["ClusterRoleBinding"]["subjects"], subjects)
        self.assertEqual(objects["RoleBinding"]["subjects"], subjects)
        self.assertEqual(objects["ClusterRole"]["rules"], [{"apiGroups": [""], "resources": ["nodes"], "verbs": ["list"]}, {"nonResourceURLs": ["/readyz/etcd", "/metrics"], "verbs": ["get"]}])
        self.assertEqual(objects["Role"]["metadata"]["namespace"], "kube-system")
        self.assertEqual(
            objects["Role"]["rules"],
            [{"apiGroups": ["coordination.k8s.io"], "resources": ["leases"], "resourceNames": ["fleet-regrade"], "verbs": ["get", "update"]}, {"apiGroups": ["coordination.k8s.io"], "resources": ["leases"], "verbs": ["create"]}],
        )

    def test_they_are_removed_once_no_host_applies(self) -> None:
        info = {kind: [{"kind": kind, "metadata": {"name": self.NAME, "labels": {"app.kubernetes.io/name": self.NAME}}}] for kind in ("ClusterRole", "ClusterRoleBinding", "Role", "RoleBinding")}
        _, calls = self.publish(inventory(), info=info)
        self.assertEqual({kind for kind, name in removed(calls) if name == self.NAME}, set(info))


class WiringTest(unittest.TestCase):
    def test_it_is_off_by_default(self) -> None:
        defaults = yaml.safe_load((ARC / "defaults" / "main.yml").read_text())
        self.assertIs(defaults["github_runner_arc_host_state_enabled"], False)

    def test_the_cluster_secrets_are_read_only_for_a_pass_that_publishes(self) -> None:
        playbook = (ROOT / "playbooks" / "arc.yml").read_text()
        self.assertIn("['arc', 'cluster'] if github_runner_arc_host_state_enabled", playbook)

    def test_publishing_needs_the_reconciler_and_the_cluster_must_agree(self) -> None:
        validate = (ARC / "tasks" / "validate.yml").read_text()
        self.assertIn("github_runner_arc_host_state_enabled needs github_runner_arc_reconciler_enabled", validate)
        self.assertIn("github_runner_arc_host_state_enabled differs between", validate)


if __name__ == "__main__":
    unittest.main()
