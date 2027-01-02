"""The .env the host agent writes is the one site.yml writes, byte for byte: any difference would have an opted-in node's container recreated. One inventory goes both ways: through the controller's own composition of the published state and the agent's evaluation of it, and through the role's own tasks and template as a run of site.yml takes them."""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

import yaml

from test_host_agent import DEFAULTS, ROOT, TASKS, Evaluation, agent, configuration, installed_for
from test_host_agent_apply import APPLY_DOCKER

SITE = ROOT / "tests" / "host_state" / "render_env_site.yml"
TOKEN = "sentinel-k3s-token"
KEY = "sentinel-join-key"
NOTHING_MEASURED = {"link": "unknown", "storage": {"ceiling_gib": None, "kubelet_env": {}}}
MEMBERS = ["node1", "node2", "node3", "node4"]


def _filters(name: str) -> Any:
    spec = importlib.util.spec_from_file_location(name, ROOT / "plugins" / "filter" / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def template_tasks() -> list[dict[str, Any]]:
    """Every task of main.yml that templates .env."""
    found: list[dict[str, Any]] = []
    pending = yaml.safe_load((TASKS / "main.yml").read_text())
    while pending:
        task = pending.pop(0)
        pending.extend(task.get("block", []))
        if task.get("ansible.builtin.template", {}).get("src") == "env.j2":
            found.append(task)
    return found


class ParityTest(Evaluation):
    def host_variables(self, host: str, group: dict[str, Any], own: dict[str, Any]) -> dict[str, Any]:
        return {"github_runner_cluster_tailnet_domain": "example.ts.net", **group, **own}

    def published(self, host: str, group: dict[str, Any], own: dict[str, dict[str, Any]]) -> dict[str, Any]:
        """The state.json the reconciler composes for host from this inventory."""
        hostvars = {name: self.host_variables(name, group, own.get(name, {})) for name in MEMBERS}
        topology = _filters("cluster_topology").github_runner_cluster_topology(MEMBERS, hostvars, DEFAULTS["github_runner_cluster_max_servers"], DEFAULTS["github_runner_cluster_api_port"])
        self.assertEqual(topology["errors"], [])
        shared = {name.removeprefix("github_runner_cluster_"): group.get(name, DEFAULTS[name]) for name in (f"github_runner_cluster_{key}" for key in ("mesh", "datastore", "api_port", "network_policy_enforced", "etcd_heartbeat_interval", "etcd_election_timeout", "max_servers", "voters", "role_controller", "headscale_url", "headscale_host"))}
        settings = {**shared, "headscale_standby": "", "collection_version": "1.2.3"}
        composed = _filters("desired_state").cluster_desired_state(MEMBERS, hostvars, topology, settings, {"k3s_token": TOKEN, "tailscale_join_key": KEY})
        self.assertEqual(composed["errors"], [])
        document: dict[str, Any] = json.loads(composed["hosts"][host]["data"]["state.json"])
        return document

    def site_env(self, host: str, group: dict[str, Any], own: dict[str, dict[str, Any]], measured: dict[str, Any]) -> str:
        [task, other] = template_tasks()
        self.assertEqual(task["ansible.builtin.template"], other["ansible.builtin.template"], "both roles write one .env")
        env_task = self.work / "env_task.yml"
        # The task as main.yml has it, its template found by path since it runs from outside the role.
        template = {**task["ansible.builtin.template"], "src": str(TASKS.parent / "templates" / "env.j2")}
        env_task.write_text(yaml.safe_dump([{**task, "ansible.builtin.template": template}]))
        (self.work / "home" / ".github-runner").mkdir(parents=True, exist_ok=True)
        inventory = self.work / "site.json"
        inventory.write_text(json.dumps({"github_runner_cluster": {"hosts": {name: self.host_variables(name, group, own.get(name, {})) for name in MEMBERS}}}))
        extra = self.work / "site-extra.json"
        extra.write_text(json.dumps({"parity_host": host, "measured": measured, "env_task": str(env_task), "github_runner_cluster_k3s_token": TOKEN, "github_runner_cluster_tailscale_join_key": KEY}))
        environment = {**os.environ, "HOME": str(self.work / "home"), "ANSIBLE_COLLECTIONS_PATH": str(ROOT / "playbooks" / "collections")}
        playbook = shutil.which(os.environ.get("ANSIBLE_PLAYBOOK", "ansible-playbook")) or "ansible-playbook"
        done = subprocess.run([playbook, "-i", str(inventory), str(SITE), "-e", f"@{extra}"], env=environment, capture_output=True, text=True, check=False)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        return (self.work / "home" / ".github-runner" / ".env").read_text()

    def assert_parity(self, host: str, group: dict[str, Any] | None = None, own: dict[str, dict[str, Any]] | None = None, measured: dict[str, Any] = NOTHING_MEASURED) -> str:
        group, own = group or {}, own or {}
        site = self.site_env(host, group, own, measured)
        document = self.published(host, group, own)
        (self.work / "bin" / "docker").write_text(APPLY_DOCKER)
        self.configuration.update(host=host, node_name=host)
        secrets = {"k3s-token": TOKEN, "mesh-join-key": KEY}
        with mock.patch.dict(os.environ, {"DOCKER_LOG": str(self.log)}):
            _, records = agent.check(document, installed_for(document, self.configuration), secrets=secrets, extra_environment={"DOCKER_LOG": str(self.log)})
        env = [record for record in records if record["file"] == "env_file.yml" and record["task"].endswith("Template .env for this node")]
        self.assertEqual(len(env), 1, "the agent evaluated .env")
        self.assertEqual([record["task"] for record in records if record["failed"]], [])
        if env[0]["changed"]:
            (self.work / "home" / ".github-runner" / "k3s").mkdir(exist_ok=True)
            with mock.patch.dict(os.environ, {"DOCKER_LOG": str(self.log)}):
                agent.run_play(document, installed_for(document, self.configuration), check=False, secrets=secrets, extra_environment={"DOCKER_LOG": str(self.log)})
            self.assertEqual((self.work / "home" / ".github-runner" / ".env").read_text(), site)
        self.assertFalse(env[0]["changed"])
        return site

    def test_a_bootstrap_server(self) -> None:
        self.assertIn("K3S_JOIN_SERVER_URL=\n", self.assert_parity("node1"))

    def test_a_joining_server_with_the_group_s_settings(self) -> None:
        group = {"github_runner_cluster_etcd_heartbeat_interval": 500, "github_runner_cluster_etcd_election_timeout": 5000, "github_runner_cluster_network_policy_enforced": True}
        self.assertIn("K3S_NETWORK_POLICY_ENFORCED=true", self.assert_parity("node2", group=group))

    def test_a_worker_with_taints_and_its_own_kubelet_figures(self) -> None:
        own = {"node4": {"github_runner_cluster_node_taints": ["a=b:NoSchedule"], "github_runner_cluster_kubelet_image_gc_high_percent": 80, "github_runner_cluster_kubelet_image_gc_low_percent": 70, "github_runner_cluster_kubelet_eviction_available": "5%"}}
        self.assertIn("K3S_EVICTION_AVAILABLE=5%", self.assert_parity("node4", own=own))

    def test_a_host_with_node_labels(self) -> None:
        site = self.assert_parity("node2", own={"node2": {"github_runner_cluster_voter_eligible": True}}, measured={**NOTHING_MEASURED, "link": "wired"})
        self.assertIn("link=wired", site)

    def test_a_colima_node_whose_storage_is_bounded(self) -> None:
        storage = {"ceiling_gib": 123, "kubelet_env": {"K3S_IMAGE_GC_HIGH_PERCENT": "40", "K3S_IMAGE_GC_LOW_PERCENT": "30", "K3S_EVICTION_AVAILABLE": "900Mi", "K3S_IMAGE_MAXIMUM_GC_AGE": "24h"}}
        self.assertIn("K3S_STORAGE_CEILING_GIB=123", self.assert_parity("node3", measured={**NOTHING_MEASURED, "storage": storage}))

    def test_a_colima_node_with_an_image_age_and_no_bound(self) -> None:
        storage = {"ceiling_gib": None, "kubelet_env": {"K3S_IMAGE_MAXIMUM_GC_AGE": "24h"}}
        self.assertIn("K3S_IMAGE_MAXIMUM_GC_AGE=24h", self.assert_parity("node3", measured={**NOTHING_MEASURED, "storage": storage}))


# The base class's own tests belong to test_host_agent.
for _name in [name for name in dir(Evaluation) if name.startswith("test_")]:
    setattr(ParityTest, _name, None)
del Evaluation


if __name__ == "__main__":
    unittest.main()
