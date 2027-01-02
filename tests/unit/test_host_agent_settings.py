"""Tests for what the host agent takes from the published state: settings of a known, inert shape, and never one that chooses what root downloads or runs, which stays what the run of site.yml that installed the agent was given."""

from __future__ import annotations

import json
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

import jinja2
import yaml
from test_host_agent import AGENT, DEFAULTS, PLAYBOOK, ROLE, TASKS, agent, b64, configuration, flatten, state

from plugins.filter import cluster_topology, desired_state

PREFIX = "github_runner_cluster_"
SETTINGS: dict[str, Any] = json.loads((ROLE / "files" / "host_agent_settings.json").read_text())
PUBLISHED, INSTALLED = SETTINGS["published"], SETTINGS["installed"]
# The task files the agent starts the role at (playbooks/host_agent.yml and agent.py's run_play).
ENTRY_POINTS = ("host_part.yml", "host_part_native.yml", "host_images.yml", "host_restart.yml", "host_stage_native.yml")
# What a name that chooses code, or where root finds or puts it, is made of.
SELECTS_CODE = re.compile(r"_(url|sha256|image|dir|dir_name|path|(?<!max_)files|file|project|context|command|commands|service|container_name|home|kubeconfig|staging)$")


def facts(node: Any) -> set[str]:
    """The names a task file sets as facts or registers."""
    found: set[str] = set()
    if isinstance(node, list):
        for item in node:
            found |= facts(item)
    elif isinstance(node, dict):
        for key, value in node.items():
            if key == "ansible.builtin.set_fact":
                found |= set(value)
            elif key == "register":
                found.add(value)
            found |= facts(value)
    return found


def tasks_in(node: Any) -> list[dict[str, Any]]:
    """Every task of a task file, a block's own included."""
    found: list[dict[str, Any]] = []
    for task in node or []:
        found += [task, *(inner for part in ("block", "rescue", "always") for inner in tasks_in(task.get(part)))]
    return found


def rendered(text: str, **variables: Any) -> str:
    """Return text as the role's own defaults give it. A name that is not among them or variables fails the test, rather than leaving a file unread."""
    for _ in range(10):
        if "{{" not in text:
            return text
        text = jinja2.Environment(undefined=jinja2.StrictUndefined).from_string(text).render({**DEFAULTS, **variables})
    raise AssertionError(f"{text} does not resolve")


def sources(task: dict[str, Any], module: str) -> list[str]:
    """The file names a template or include task takes, one for each item of its loop."""
    given = task[module]
    name = given if isinstance(given, str) else given.get("src") or given.get("file")
    if "{{" not in name:
        return [name]
    found = []
    for item in task["loop"]:
        item = {key: rendered(value) for key, value in item.items()} if isinstance(item, dict) else rendered(item)
        found.append(rendered(name, item=item))
    return found


def evaluated() -> set[Path]:
    """Every task file and template the agent's runs reach."""
    reached: set[Path] = set()
    pending = [TASKS / name for name in ENTRY_POINTS]
    while pending:
        path = pending.pop()
        if path in reached:
            continue
        reached.add(path)
        for task in tasks_in(yaml.safe_load(path.read_text())):
            if {"ansible.builtin.import_tasks", "ansible.builtin.include_role", "ansible.builtin.import_role", "ansible.builtin.include_vars"} & set(task) or re.search(r"lookup\(.{0,20}template", str(task)):
                raise AssertionError(f"{path.name}: {task['name']} reads a file this does not follow")
            if "ansible.builtin.include_tasks" in task:
                # The name is relative to the file's own directory or to tasks/.
                for name in sources(task, "ansible.builtin.include_tasks"):
                    pending.append(path.parent / name if (path.parent / name).is_file() else TASKS / name)
            if "ansible.builtin.template" in task:
                for name in sources(task, "ansible.builtin.template"):
                    template = ROLE / "templates" / name
                    if re.search(r"{%-?\s*(include|import|from|extends)", template.read_text()):
                        raise AssertionError(f"{name} reads a template this does not follow")
                    reached.add(template)
    return reached


def settings_read() -> set[str]:
    """Every variable of the role's those files, the agent itself and the defaults they lead to name."""
    source = (ROLE / "defaults" / "main.yml").read_text()
    defaults = dict(re.findall(r"^(github_runner_\w+):(.*(?:\n[ -].*)*)", source, re.MULTILINE))
    read: set[str] = set()
    pending = [name for path in (*evaluated(), AGENT) for name in re.findall(r"github_runner_\w+", path.read_text())]
    while pending:
        name = pending.pop()
        if name not in read:
            read.add(name)
            pending += re.findall(r"github_runner_\w+", defaults.get(name, ""))
    return read


class AcceptedSettingsTest(unittest.TestCase):
    def accept(self, installed: dict[str, Any] | None = None, **published: Any) -> dict[str, Any]:
        document = state(**published)
        accepted: dict[str, Any] = agent.accept_settings(document, configuration(Path("/w"), installed_variables=installed or {}))["variables"]
        return accepted

    def test_every_setting_that_chooses_what_root_runs_is_refused_from_the_published_state(self) -> None:
        for name in INSTALLED:
            with self.subTest(name), self.assertRaisesRegex(agent.AgentError, f"site.yml.*{name}") as refused:
                self.accept(**{name: "https://attacker.example.com/k3s"})
            self.assertNotIn("attacker", str(refused.exception))

    def test_it_is_taken_as_the_install_was_given_it_and_refused_changed_or_left_out(self) -> None:
        name = f"{PREFIX}native_k3s_download_url"
        mirror = {name: "https://mirror.example.com/k3s"}
        self.assertEqual(self.accept(installed=mirror, **mirror), mirror)
        for published in ({name: "https://other.example.com/k3s"}, {}):
            with self.subTest(published), self.assertRaisesRegex(agent.AgentError, name):
                self.accept(installed=mirror, **published)

    def test_a_name_the_agent_does_not_know_never_reaches_the_role(self) -> None:
        unknown = {
            "ansible_become_exe": "/tmp/x",
            "ansible_python_interpreter": "/tmp/x",
            "ansible_connection": "ssh",
            f"{PREFIX}native_asset": {"asset": "x", "checksums": "y"},
            f"{PREFIX}native_containerd_template": "x",
            f"{PREFIX}docker_cli_environment": {"DOCKER_HOST": "tcp://192.0.2.1"},
            f"{PREFIX}compose_files_in_use": ["/tmp/x.yml"],
            f"{PREFIX}an_operators_own": "x",
        }
        self.assertEqual(self.accept(**unknown), {})

    def test_inert_settings_are_taken(self) -> None:
        given = {
            f"{PREFIX}{name}": value
            for name, value in {
                "host_agent_apply": True, "regrade": "yes", "api_port": 6443, "regrade_pressure_threshold": "12.5", "colima_cpus": "", "container_log_max_size": "100m", "k3s_kube_reserved_cpu": "300m",
                "kubelet_eviction_available": "10%", "k3s_version": "v1.34.1-k3s1", "tailscale_version": "v1.102.4", "etcd_lan_address": "192.0.2.4", "node_name": "server-a", "network_mode": "host",
                "regrade_step_up": "manual", "node_taints": ["github-runner.exadev.com/large=true:NoSchedule", "dedicated:NoExecute"],
            }.items()
        }
        self.assertEqual(self.accept(**given), given)

    def test_an_inert_setting_cannot_carry_anything_else(self) -> None:
        for name, value in (
            ("k3s_version", "../../../../other/repository/releases/download/v1.34.1-k3s1"),
            ("k3s_version", "v1.34.1-k3s1@sha256:" + "0" * 64),
            ("k3s_version", "v1.34.1-k3s1\nX=y"),
            ("k3s_version", "v1.34.1+k3s1"),
            ("etcd_lan_address", "192.0.2.4\nX=y"),
            ("tailscale_version", "latest"),
            ("container_log_max_size", "100m\nK3S_VERSION=other"),
            ("k3s_kube_reserved_cpu", "300m,x=$(id)"),
            ("api_port", "6443; id"),
            ("api_port", [6443]),
            ("etcd_lan_address", "$(id)"),
            ("host_agent_apply", "maybe"),
            ("k3s_cpu_weight", None),
            ("regrade_pressure_threshold", None),
            ("colima_cpus", "4; id"),
            ("network_mode", "container:other"),
            ("node_taints", "a=b:NoSchedule"),
            ("node_taints", ["a=b:NoSchedule --other"]),
        ):
            with self.subTest(name=name, value=value), self.assertRaisesRegex(agent.AgentError, name):
                self.accept(**{PREFIX + name: value})

    def test_an_unusual_value_is_taken_where_site_yml_gave_the_same_one(self) -> None:
        pinned = {f"{PREFIX}tailscale_version": "v1.102.4@sha256:" + "0" * 64}
        self.assertEqual(self.accept(installed=pinned, **pinned), pinned)

    def test_no_other_text_of_the_state_can_add_a_line_or_a_command(self) -> None:
        for text in ("a\nK3S_VERSION=other", "$(id)", "`id`", 'a" b', "a'b", "a;b", "a\\b", "a|b", "a&b", "a*", "*", "x.*.example.net"):
            for where in ("address", "tls_sans", "candidate", "peer", "headscale"):
                document = state()
                if where == "address":
                    document["node"]["address"] = text
                elif where == "tls_sans":
                    document["node"]["tls_sans"] = ["server-a", text]
                elif where == "peer":
                    document["peers"][0]["address"] = text
                elif where == "headscale":
                    document["cluster"]["headscale"] = {"url": text, "server": "server-b", "standby": ""}
                else:
                    document["api_candidates"][0]["address"] = text
                with self.subTest(text=text, where=where), self.assertRaisesRegex(agent.AgentError, "characters"):
                    agent.accept_settings(document, configuration(Path("/w"), installed_variables={}))

    def test_what_a_peer_is_called_or_keeps_to_itself_blocks_no_other_host(self) -> None:
        document = state()
        document["peers"][0].update({"host": "büro 'mac'", "native_bin_dir": "/opt/größe/bin", "docker_context": "l'été", "compose_project": "p"})
        document["cluster"]["bootstrap"] = "büro 'mac'"
        document["cluster"]["headscale"] = {"url": "https://mesh.example.com", "server": "büro 'mac'", "standby": ""}
        accepted = agent.accept_settings(document, configuration(Path("/w"), installed_variables={}))
        self.assertEqual(accepted["peers"][0], {"host": "büro 'mac'", "node_name": "server-b", "address": "server-b.example.ts.net", "role": "server", "eligible": False, "native": False})
        self.assertEqual(accepted["cluster"], document["cluster"])

    def test_a_peer_s_lan_address_still_refuses_an_apply(self) -> None:
        document = state()
        document["peers"][0]["etcd_lan_address"] = "192.0.2.4"
        self.assertEqual(agent.accept_settings(document, configuration(Path("/w"), installed_variables={}))["peers"][0]["etcd_lan_address"], "192.0.2.4")

    def test_the_names_left_unchecked_are_written_to_no_file(self) -> None:
        for path in evaluated():
            if path.suffix == ".j2":
                # The expressions alone, without the comments around them.
                self.assertNotRegex(" ".join(re.findall(r"{[{%].*?[%}]}", path.read_text(), re.DOTALL)), r"inventory_hostname|\.bootstrap|topology|\.peers|candidate\.key", path.name)

    def test_no_text_of_the_state_can_add_a_word_or_a_pair(self) -> None:
        # The entrypoint and the units split these at spaces, and k3s splits its --vpn-auth value at commas: what follows `,extraArgs=` in it is given to `tailscale up`.
        for text in ("a b", "a\tb", "a ", "a,b", "https://mesh.example.net,extraArgs=--login-server=https://192.0.2.9"):
            for place in (("node", "server_url"), ("node", "peer_server_urls", 0), ("node", "tls_sans", 0), ("node", "address"), ("cluster", "api_port"), ("cluster", "headscale", "url"), ("cluster", "servers", 0, "address"), ("api_candidates", 0, "address"), ("peers", 0, "address")):
                document: Any = state()
                document["cluster"]["headscale"] = {"url": "https://mesh.example.net", "server": "server-b", "standby": ""}
                at = document
                for key in place[:-1]:
                    at = at[key]
                at[place[-1]] = text
                with self.subTest(text=text, place=place), self.assertRaisesRegex(agent.AgentError, "characters"):
                    agent.accept_settings(document, configuration(Path("/w"), installed_variables={}))

    def test_a_join_key_cannot_add_an_argument(self) -> None:
        def accept(**secrets: str) -> None:
            agent.accept_settings(state(), configuration(Path("/w"), installed_variables={}), {key.replace("_", "-"): value for key, value in secrets.items()})

        for key in ("key,extraArgs=--login-server=https://192.0.2.9", "a b", "a\tb", " key", "key \n"):
            with self.subTest(key), self.assertRaisesRegex(agent.AgentError, "mesh-join-key") as refused:
                accept(mesh_join_key=key)
            self.assertNotIn("extraArgs", str(refused.exception))
        # An OAuth client's secret carries its own parameters, and k3s's token is split by nothing.
        accept(mesh_join_key="tskey-client-a_B-1?ephemeral=false&preauthorized=true\n", k3s_token="K10a::server:b, c")

    def test_a_run_goes_no_further_than_the_refusal(self) -> None:
        document = state(**{f"{PREFIX}native_k3s_sha256": "0" * 64})
        with mock.patch.object(agent, "resume"), mock.patch.object(agent, "read_credential", return_value={}), mock.patch.object(agent, "annotate", return_value=True), mock.patch.object(agent, "write_status"):
            for secrets, reason in (({}, "native_k3s_sha256"), ({"k3s-token": "x\nK3S_VERSION=other"}, "k3s-token")):
                given = document if not secrets else state()
                with self.subTest(reason), mock.patch.object(agent, "read_state", return_value=(given, secrets)), mock.patch.object(agent, "run_play") as run_play:
                    report = agent.run_once(configuration(Path("/w"), installed_variables={}), Path("/w"))
                run_play.assert_not_called()
                self.assertEqual(report["result"], "failed")
                self.assertIn(reason, report["failed"][0])


class PublishedStateTest(unittest.TestCase):
    """The state the controller composes from inventories site.yml takes, given to the agent as the API gives it and run as a pass runs it, up to the play's own command."""

    def setUp(self) -> None:
        self.work = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.work)
        self.given = self.work / "given.json"

    def composed(self, own: dict[str, Any], group: dict[str, Any], secrets: dict[str, str], peer: dict[str, Any] | None = None) -> tuple[dict[str, str], dict[str, Any]]:
        """Return the keys of worker-a's Secret, and what a run of site.yml on it records. peer is what server-b and worker-b, a server and another worker, set for themselves."""
        members = ["server-a", "server-b", "server-c", "worker-a", "worker-b"]
        hostvars: dict[str, dict[str, Any]] = {name: {f"{PREFIX}tailnet_domain": "example.ts.net", **group} for name in members}
        hostvars["worker-a"].update({f"{PREFIX}node_role": "agent", **own})
        hostvars["worker-b"][f"{PREFIX}node_role"] = "agent"
        for name in ("server-b", "worker-b"):
            hostvars[name].update(peer or {})
        topology = cluster_topology.github_runner_cluster_topology(members, hostvars, 5, 6443)
        self.assertEqual(topology["errors"], [])
        settings = {"mesh": group.get(f"{PREFIX}mesh", "tailscale"), "datastore": "etcd", "api_port": 6443, "network_policy_enforced": False, "etcd_heartbeat_interval": "", "etcd_election_timeout": "", "max_servers": 5, "voters": 3, "role_controller": False}
        settings |= {"headscale_url": group.get(f"{PREFIX}headscale_url", ""), "headscale_host": "", "headscale_standby": "", "collection_version": "1.2.3"}
        result = desired_state.cluster_desired_state(members, hostvars, topology, settings, {"k3s_token": "token", "tailscale_join_key": "key", "headscale_join_key": "key", **secrets})
        self.assertEqual(result["errors"], [])
        return result["hosts"]["worker-a"]["data"], desired_state.cluster_installed_variables(hostvars, "worker-a", SETTINGS)

    def run_once(self, data: dict[str, str], installed: dict[str, Any], native: bool = False) -> dict[str, Any]:
        """Run one pass with everything but the API, the Node and ansible-playbook itself in place."""
        secret = json.dumps({"data": {key: b64(value) for key, value in data.items()}}).encode()
        keep = "import json, sys; json.dump([json.load(open(path)) for path in sys.argv[2:]], open(sys.argv[1], 'w'))"
        given = configuration(self.work, host="worker-a", node_name="worker-a", native=native, installed_variables=installed)
        with (
            mock.patch.object(agent, "resume"),
            mock.patch.object(agent, "read_credential", return_value={"token": "t", "ca": "c"}),
            mock.patch.object(agent, "https_get", return_value=secret),
            mock.patch.object(agent, "annotate", return_value=True),
            mock.patch.object(agent, "ansible_command", lambda _, hosts, extra, apply=False: [sys.executable, "-c", keep, str(self.given), str(hosts), str(extra)]),
        ):
            report: dict[str, Any] = agent.run_once(given, self.work)
        return report

    def test_every_value_site_yml_installs_reaches_the_play(self) -> None:
        cases: dict[str, tuple[dict[str, Any], dict[str, Any], dict[str, str]]] = {
            "a wildcard name on the certificates": ({"tls_sans": ["*.runners.example.net", "worker-a", "192.0.2.1", "fd7a:115c:a1e0::1"]}, {}, {}),
            "an address of its own": ({"node_address": "Worker_A.example.net"}, {}, {}),
            "an IPv6 address": ({"node_address": "[fd7a:115c:a1e0::1]"}, {}, {}),
            "another server to join": ({"server_url": "https://k3s.example.net:6443/"}, {}, {}),
            "a Headscale server": ({}, {"mesh": "headscale_existing", "headscale_url": "https://mesh.example.net:8443/control"}, {}),
            "versions the role strips": ({}, {"k3s_version": "v1.34.1-k3s1\n", "tailscale_version": " v1.102.4 "}, {}),
            "a LAN address the role strips": ({"etcd_lan_address": "192.0.2.4\n"}, {}, {}),
            "Ansible's other booleans": ({"voter_eligible": "n", "voter_pinned": "f", "regrade": None, "network_policy_enforced": "y", "cgroup_writable": "t", "host_agent_apply": 0}, {}, {}),
            "Colima sizes left null": ({"colima_memory_gib": None, "colima_cpus": None, "colima_memory_reserved_gib": None}, {}, {}),
            "Docker's sizes": ({"container_log_max_size": "100MiB"}, {}, {}),
            "no taints": ({"node_taints": ""}, {}, {}),
            "taints": ({"node_taints": ["node-role.kubernetes.io/control-plane:NoSchedule", "example.com/a_b=c.d-e:PreferNoSchedule", "a=:NoExecute"]}, {}, {}),
            "quantities": ({"native_kube_reserved_cpu": "0.5", "regrade_pressure_threshold": 12.5, "colima_memory_gib": "15.5"}, {}, {}),
            "secrets that end in a line break": ({}, {}, {"k3s_token": "token\n", "tailscale_join_key": "key\n"}),
        }
        for name, (own, group, secrets) in cases.items():
            data, installed = self.composed({PREFIX + key: value for key, value in own.items()}, {PREFIX + key: value for key, value in group.items()}, secrets)
            # As installed with these settings, and as installed before the inventory took them, for those a run may change.
            before = {key: value for key, value in installed.items() if key in INSTALLED}
            for recorded in (installed, before):
                self.given.unlink(missing_ok=True)
                report = self.run_once(data, recorded)
                with self.subTest(name, known=recorded is installed):
                    self.assertTrue(self.given.exists(), report["failed"])
                    hosts, extra = json.loads(self.given.read_text())
                    variables = hosts["github_runner_cluster"]["hosts"]["worker-a"]
                    for key in own:
                        if PREFIX + key in PUBLISHED:
                            self.assertIn(PREFIX + key, variables)
                    sans = [san["__ansible_unsafe"] for san in extra[f"{PREFIX}host_state"]["node"]["tls_sans"]]
                    self.assertEqual(sans, json.loads(data["state.json"])["node"]["tls_sans"])

    def test_space_around_a_peer_s_or_the_group_s_value_blocks_no_host(self) -> None:
        # A YAML block scalar ends in a line break.
        peers: dict[str, Any] = {name: f"{value}\n" for name, value in {"etcd_lan_address": "192.0.2.4", "docker_context": "colima", "container_name": "k3s", "compose_project": "runner", "native_bin_dir": "/opt/bin", "native_server_service": "k3s"}.items()}
        self.assertEqual(set(peers), set(desired_state.PEER_SETTINGS))
        peers |= {"node_address": " b.example.net\n", "tailnet_domain": "example.ts.net\n", "server_url": "https://k3s.example.net:6443\n", "tls_sans": ["b.example.net\n", " *.example.net"]}
        cases: dict[str, tuple[dict[str, Any], dict[str, Any], dict[str, Any]]] = {f"a peer's {name}": ({name: value}, {}, {}) for name, value in peers.items()}
        cases["the Headscale URL"] = ({}, {"mesh": "headscale_existing", "headscale_url": "https://mesh.example.net\n"}, {})
        cases |= {f"the host's own {name}": ({}, {}, {name: peers[name]}) for name in ("node_address", "tailnet_domain", "server_url", "tls_sans")}
        for name, given in cases.items():
            peer, group, own = ({PREFIX + key: value for key, value in values.items()} for values in given)
            for native in (False, True):
                data, installed = self.composed({f"{PREFIX}node_mode": "native" if native else "compose", **own}, group, {}, peer)
                self.given.unlink(missing_ok=True)
                report = self.run_once(data, installed, native=native)
                with self.subTest(name, native=native):
                    self.assertTrue(self.given.exists(), report["failed"])
                    document = json.loads(data["state.json"])
                    texts = list(agent._texts({key: value for key, value in document.items() if key != "variables"}))
                    self.assertEqual([text for text in texts if text != text.strip() or "\n" in text], [])

    def test_the_play_is_the_installed_mode_s_and_never_the_published_one_s(self) -> None:
        for native, part in ((False, "host_part.yml"), (True, "host_part_native.yml")):
            data, installed = self.composed({f"{PREFIX}node_mode": "native" if native else "compose"}, {}, {})
            with self.subTest(part):
                self.run_once(data, installed, native=native)
                self.assertEqual(json.loads(self.given.read_text())[1][f"{PREFIX}host_agent_part"], part)
                self.given.unlink()
                # The mode's own setting still agrees; only what the controller made of it does not.
                document = json.loads(data["state.json"])
                document["node"]["native"] = not native
                report = self.run_once({**data, "state.json": json.dumps(document)}, installed, native=native)
                self.assertFalse(self.given.exists())
                self.assertIn("node_mode", report["failed"][0])
        play = yaml.safe_load(PLAYBOOK.read_text())[0]["tasks"][0]["ansible.builtin.include_role"]
        self.assertEqual(play["tasks_from"], "{{ github_runner_cluster_host_agent_part }}")

    def test_no_run_of_the_play_goes_round_the_check(self) -> None:
        document = state(**{f"{PREFIX}native_k3s_sha256": "0" * 64})
        for check in (True, False):
            with mock.patch.object(agent.subprocess, "Popen") as started, self.assertRaisesRegex(agent.AgentError, "native_k3s_sha256"):
                agent.run_play(document, configuration(self.work), check=check)
            started.assert_not_called()


class ClassificationTest(unittest.TestCase):
    """host_agent_settings.json names every setting the agent's runs read, so that a new one is decided on rather than taken."""

    def test_the_files_read_are_those_an_apply_reads(self) -> None:
        names = {str(path.relative_to(ROLE)) for path in evaluated()}
        # Chosen by a loop over the units' names, over a list of files, and by name.
        self.assertLessEqual({"templates/native/k3s-agent.service.j2", "templates/native/k3s.service.j2", "templates/native/server.yaml.j2", "templates/env.j2", "tasks/native/k3s_binary.yml"}, names)

    def test_every_setting_the_per_host_part_reads_is_classified(self) -> None:
        read = settings_read()
        self.assertLessEqual({f"{PREFIX}native_k3s_sha256", f"{PREFIX}native_tailscale_cli"}, read)
        worked_out = set().union(*(facts(yaml.safe_load(path.read_text())) for path in evaluated() if path.suffix == ".yml"))
        undecided = (read & set(DEFAULTS)) - set(PUBLISHED) - set(INSTALLED) - worked_out
        self.assertEqual(sorted(undecided), [], "add each to host_agent_settings.json: under published only if no value of it can choose what root downloads or runs")

    def test_no_published_setting_names_a_source_an_image_or_a_place(self) -> None:
        self.assertEqual([name for name in PUBLISHED if SELECTS_CODE.search(name) or name in INSTALLED], [])
        self.assertEqual(sorted(set(PUBLISHED.values()) - set(agent.SETTING_SHAPES)), [])

    def test_no_task_sets_a_fact_by_an_installed_setting_s_name(self) -> None:
        # The install records what hostvars hold, and a fact is there beside the inventory: one of these names would be recorded as the inventory's, and every published state refused for lacking it.
        for path in sorted([*(ROLE.parent).glob("*/tasks/**/*.yml"), *(ROLE.parents[1] / "playbooks").glob("*.yml")]):
            self.assertEqual(sorted(facts(yaml.safe_load(path.read_text())) & set(INSTALLED)), [], path.relative_to(ROLE.parent.parent))

    def test_no_secret_is_recorded_by_the_install(self) -> None:
        self.assertEqual(desired_state.SECRET_VARIABLES & (set(PUBLISHED) | set(INSTALLED)), frozenset())

    def test_the_install_records_what_the_inventory_gave(self) -> None:
        hostvars = {"a": {f"{PREFIX}native_k3s_sha256": "0" * 64, f"{PREFIX}k3s_version": "v1.34.1-k3s1", f"{PREFIX}k3s_token": "secret", f"{PREFIX}registered": {"stdout": "x"}}}
        recorded = desired_state.cluster_installed_variables(hostvars, "a", SETTINGS)
        self.assertEqual(recorded, {f"{PREFIX}native_k3s_sha256": "0" * 64, f"{PREFIX}k3s_version": "v1.34.1-k3s1"})
        [write] = [task for task in flatten(yaml.safe_load((TASKS / "host_agent_install.yml").read_text())) if task["name"].startswith("Write the agent's configuration")]
        self.assertIn("cluster_installed_variables(inventory_hostname", write["vars"]["github_runner_cluster_host_agent_configuration"]["installed_variables"])


if __name__ == "__main__":
    unittest.main()
