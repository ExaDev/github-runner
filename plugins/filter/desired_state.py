"""Composes each host's desired state for the host half, and the secrets that host needs, from the inventory and the cluster's topology."""

from __future__ import annotations

import base64
import json
import re
from collections.abc import Iterable, Mapping
from typing import Any

SCHEMA_VERSION = 1
PREFIX = "github_runner_cluster_"
# Variables that hold a secret: a host is given the ones it needs as keys of its own, never as settings.
SECRET_VARIABLES = frozenset(PREFIX + name for name in ("k3s_token", "tailscale_join_key", "tailscale_oauth_client_secret", "headscale_api_key", "headscale_join_key", "headscale_noise_private_key", "headscale_litestream_replica", "headscale_litestream_env", "headscale_litestream_files"))
# Settings that only mean something where the role runs centrally, and the facts a run publishes, which are no host's inventory.
CENTRAL_VARIABLES = frozenset(PREFIX + name for name in ("join_key_path", "join_key_listener", "new_join_key", "mesh_join_key", "mesh_vpn_auth", "mesh_policy", "mesh_missing_key_hint", "mesh_control_server_url"))
FACT_PREFIXES = (PREFIX + "topology", PREFIX + "effective_", PREFIX + "desired_state")
# Variables outside the role's prefix that the role reads on a host.
OTHER_VARIABLES = ("github_runner_arc_platform_namespace",)
# How a host reaches a peer: what the role reads from another member's inventory.
PEER_SETTINGS = ("docker_context", "container_name", "compose_project", "native_bin_dir", "native_server_service", "etcd_lan_address")
SELF_RUN_HEADSCALE = ("headscale_hosted", "headscale_in_cluster")
# A node name has to make valid Kubernetes object names once prefixed.
NODE_NAME = re.compile(r"[a-z0-9]([-a-z0-9.]{0,200}[a-z0-9])?")


def _variables(name: str, hostvars: Mapping[str, Any], errors: list[str]) -> dict[str, Any]:
    """Return a host's own inventory settings, evaluated as that host, without secrets, central settings or published facts.

    A setting that cannot be evaluated here (one built from the host's facts or from a role default) is reported in errors by host and variable name; its value and the evaluation's own message are left out, since either may quote a secret.
    """
    found: dict[str, Any] = {}
    host = hostvars[name]
    for key in sorted(host):
        if not (key.startswith(PREFIX) or key in OTHER_VARIABLES):
            continue
        if key in SECRET_VARIABLES or key in CENTRAL_VARIABLES or key.startswith(FACT_PREFIXES):
            continue
        try:
            found[key] = json.loads(json.dumps(host[key]))
        except Exception:  # Templating raises many types, and each one's message may quote a value.
            errors.append(f"{name}: {key} cannot be evaluated by the controller; set it to a value that needs neither the host's facts nor a role default.")
    return found


def _trimmed(value: Any) -> Any:
    """Return a setting published for other hosts to read without the space around it, a YAML block scalar's final line break included, as the role's tasks trim it where they use it. Left in, it would have every host that reads it refuse its whole state."""
    return value.strip() if isinstance(value, str) else value


def cluster_installed_variables(hostvars: Mapping[str, Any], name: str, settings: Mapping[str, Any]) -> dict[str, Any]:
    """Return the settings the host agent of host name is installed with, which it holds the published state to (files/host_agent/agent.py's accept_settings): those settings (files/host_agent_settings.json) names that the host's inventory sets. None of them is a secret."""
    host = hostvars[name]
    return {key: json.loads(json.dumps(host[key])) for key in sorted([*settings["published"], *settings["installed"]]) if key in host}


def _kubeconfig(server: str, actuator: Mapping[str, str]) -> str:
    """Return the role actuator's kubeconfig, from its token Secret's base64 data."""
    name = actuator["name"]
    return json.dumps(
        {
            "apiVersion": "v1",
            "kind": "Config",
            "current-context": "fleet",
            "clusters": [{"name": "fleet", "cluster": {"server": server, "certificate-authority-data": actuator["ca"]}}],
            "users": [{"name": name, "user": {"token": base64.b64decode(actuator["token"]).decode()}}],
            "contexts": [{"name": "fleet", "context": {"cluster": "fleet", "user": name}}],
        }
    )


def cluster_desired_state(members: Iterable[str], hostvars: Mapping[str, Any], topology: Mapping[str, Any], settings: Mapping[str, Any], secrets: Mapping[str, Any], actuator: Mapping[str, str] | None = None) -> dict[str, Any]:
    """Return every host's desired state and secrets.

    :param members: the cluster group's hosts, in inventory order. :param hostvars: Ansible's hostvars. :param topology: cluster_topology's result for members. :param settings: the settings the whole group shares, as the controller's host evaluates them, with mesh, api_port, role_controller, headscale_url, headscale_host, headscale_standby and collection_version among them. :param secrets: the values of the secret variables, keyed without their prefix; an unset one is empty. :param actuator: the role actuator's ServiceAccount name and its token Secret's base64 token and ca, required when settings' role_controller is true. :returns: ``errors``, naming hosts and variables and never a value, and ``hosts``, mapping each host (the members, then a Headscale server or standby host outside the group) to its ``node_name`` and ``data``, the keys of its Secret as plain text; ``hosts`` is empty when there are errors.
    """
    members = list(members)
    errors: list[str] = []
    mesh = str(settings["mesh"])
    port = int(settings["api_port"])
    parts: dict[str, str] = {}
    if mesh in SELF_RUN_HEADSCALE:
        server = topology["bootstrap"] if mesh == "headscale_in_cluster" else (settings["headscale_host"] or topology["bootstrap"])
        parts[server] = "server"
        if mesh == "headscale_hosted" and settings["headscale_standby"]:
            parts[settings["headscale_standby"]] = "standby"
    join_key_variable = "tailscale_join_key" if mesh == "tailscale" else "headscale_join_key"
    for variable in ("k3s_token", join_key_variable):
        if not secrets.get(variable):
            errors.append(f"{PREFIX}{variable} is not set where the controller can read it, and every node needs it.")

    if "standby" in parts.values():
        for variable in ("headscale_api_key", "headscale_noise_private_key"):
            if not secrets.get(variable):
                errors.append(f"{PREFIX}{variable} is not set where the controller can read it, and the Headscale standby needs it.")

    hosts = members + [name for name in parts if name not in members]
    node_names: dict[str, str] = {}
    for name in hosts:
        if name not in hostvars:
            errors.append(f"{name} is named as a Headscale host but is not in the inventory.")
            continue
        node_name = topology["hosts"][name]["node_name"] if name in members else str(hostvars[name].get(PREFIX + "node_name") or name)
        if not NODE_NAME.fullmatch(node_name):
            errors.append(f"{name}: node name '{node_name}' cannot name a Kubernetes object; use lower-case letters, digits, '-' and '.'.")
        elif node_name in node_names.values():
            errors.append(f"{name}: node name '{node_name}' is used by another host too.")
        node_names[name] = node_name

    def reference(member: str) -> dict[str, str]:
        return {"node_name": topology["hosts"][member]["node_name"], "address": topology["hosts"][member]["address"]}

    result: dict[str, Any] = {}
    for name in node_names:
        data: dict[str, str] = {}
        state: dict[str, Any] = {
            "schema_version": SCHEMA_VERSION,
            "collection_version": settings["collection_version"],
            "host": name,
            "node_name": node_names[name],
            "variables": _variables(name, hostvars, errors),
        }
        if name in parts:
            state["headscale"] = {"part": parts[name]}
            for variable, key in (("headscale_api_key", "headscale-api-key"), ("headscale_noise_private_key", "headscale-noise-private-key")):
                if secrets.get(variable):
                    data[key] = str(secrets[variable])
            for variable in ("headscale_litestream_replica", "headscale_litestream_env", "headscale_litestream_files"):
                if secrets.get(variable):
                    data[variable.replace("_", "-") + ".json"] = json.dumps(secrets[variable], sort_keys=True)
        if name in members:
            entry = topology["hosts"][name]
            servers = [member for member in topology["servers"] if member != name]
            candidates = servers + [member for member in members if member != name and member not in topology["servers"] and topology["hosts"][member]["eligible"]]
            state["node"] = {
                "address": entry["address"],
                "inventory_role": entry["role"],
                # The role controller changes an eligible host's role at run time, so there the host's role file decides and inventory_role is only where it starts.
                "role_authority": "role_file" if entry["eligible"] else "inventory",
                "bootstrap": entry["bootstrap"],
                "server_url": entry["server_url"],
                "tls_sans": entry["tls_sans"],
                "peer_server_urls": entry["peer_server_urls"],
                "native": entry["native"],
                "eligible": entry["eligible"],
            }
            shared = ("mesh", "datastore", "api_port", "network_policy_enforced", "etcd_heartbeat_interval", "etcd_election_timeout", "max_servers", "voters", "role_controller")
            state["cluster"] = {**{key: settings[key] for key in shared}, "bootstrap": topology["bootstrap"], "servers": [reference(member) for member in topology["servers"]]}
            if mesh != "tailscale":
                placement = {role: host for host, role in parts.items()}
                state["cluster"]["headscale"] = {"url": _trimmed(settings["headscale_url"]), "server": placement.get("server", ""), "standby": placement.get("standby", "")}
            state["api_candidates"] = [reference(member) for member in candidates]
            state["peers"] = [
                {**reference(member), "host": member, "role": topology["hosts"][member]["role"], "eligible": topology["hosts"][member]["eligible"], "native": topology["hosts"][member]["native"],
                 **{setting: _trimmed(hostvars[member][PREFIX + setting]) for setting in PEER_SETTINGS if PREFIX + setting in hostvars[member]}}
                for member in members
                if member != name
            ]
            data["k3s-token"] = str(secrets.get("k3s_token", ""))
            data["mesh-join-key"] = str(secrets.get(join_key_variable, ""))
            if settings["role_controller"] and actuator and candidates and (entry["role"] == "server" or entry["eligible"]):
                data["actuator.kubeconfig"] = _kubeconfig(f"https://{reference(candidates[0])['address']}:{port}", actuator)
                data["join-urls"] = "".join(f"{reference(member)['node_name']} https://{reference(member)['address']}:{port}\n" for member in candidates)
        data["state.json"] = json.dumps(state, sort_keys=True)
        result[name] = {"node_name": node_names[name], "data": data}
    return {"errors": errors, "hosts": {} if errors else result}


def cluster_state_topology(state: Mapping[str, Any]) -> dict[str, Any]:
    """Return the cluster_topology facts a host's state.json describes: every member's entry, this host's with its join settings, the servers in the controller's order and the bootstrap host."""
    name = state["host"]
    node = state["node"]
    hosts: dict[str, Any] = {
        name: {"role": node["inventory_role"], "node_name": state["node_name"], **{key: node[key] for key in ("address", "bootstrap", "server_url", "tls_sans", "native", "eligible", "peer_server_urls")}}
    }
    for peer in state["peers"]:
        hosts[peer["host"]] = {key: peer[key] for key in ("role", "node_name", "address", "eligible", "native")}
    by_node_name = {entry["node_name"]: host for host, entry in hosts.items()}
    return {"hosts": hosts, "servers": [by_node_name[server["node_name"]] for server in state["cluster"]["servers"]], "bootstrap": state["cluster"]["bootstrap"], "errors": []}


def cluster_state_candidates(candidates: Iterable[Mapping[str, str]]) -> list[dict[str, Any]]:
    """Return state.json's api_candidates in the shape of github_runner_cluster_api_candidates."""
    return [{"key": candidate["node_name"], "value": dict(candidate)} for candidate in candidates]


def cluster_apply_accounts(hosts: Mapping[str, Any], namespace: str) -> list[dict[str, str]]:
    """Return the RBAC subjects for the hosts (cluster_desired_state's hosts) whose own settings let the agent apply, as agent.py's apply_enabled reads them."""
    return [
        {"kind": "ServiceAccount", "name": f"host-agent-{host['node_name']}", "namespace": namespace}
        for host in hosts.values()
        if "k3s-token" in host["data"] and json.loads(host["data"]["state.json"])["variables"].get(PREFIX + "host_agent_apply") is True
    ]


class FilterModule:
    """Registers the desired state filter with Ansible."""

    def filters(self) -> dict[str, Any]:
        """Return the filters this plugin provides."""
        return {"cluster_desired_state": cluster_desired_state, "cluster_installed_variables": cluster_installed_variables, "cluster_state_topology": cluster_state_topology, "cluster_state_candidates": cluster_state_candidates, "cluster_apply_accounts": cluster_apply_accounts}
