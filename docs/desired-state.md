# Host desired state

The second step of applying the host half from inside the fleet ([#403](https://github.com/ExaDev/github-runner/issues/403)): the in-cluster [reconciler](reconciler.md), as the controller, publishes what each host should look like and the secrets that host needs. The [host agent](host-agent.md) reads it to report what would change, and writes files from it only on a host whose [apply mode](host-agent.md#apply-mode) is on; otherwise publishing changes nothing on any host. It is off by default.

Set `github_runner_arc_host_state_enabled: true` beside the reconciler's settings (in the cluster's `group_vars` where several hosts install ARC). Each pass that runs the playbook then writes, in the namespace `github_runner_arc_host_state_namespace` (default `github-runner-hosts`), for every host of the cluster group and for a Headscale server or standby host outside it:

- a Secret `host-state-<node name>`;
- a ServiceAccount `host-agent-<node name>`, with no token mounted anywhere;
- a Role and RoleBinding `host-state-<node name>` that let that account `get` that one Secret.

The Secrets are applied server-side, so a key a host no longer needs leaves its Secret. The objects of a host that has left the inventory are removed on the next pass, and turning the setting off removes them all. A pass in check mode writes nothing and prints no value. A node name has to be valid in a Kubernetes object name (lower-case letters, digits, `-` and `.`).

The play must run as a host of the cluster group, and only the reconciler's run publishes: an operator's run of `arc.yml` leaves the published objects alone unless the setting is off.

## What the Secret holds

| Key | Which hosts | Source |
|---|---|---|
| `state.json` | all | composed, below; holds no secret |
| `k3s-token` | cluster members | `github_runner_cluster_k3s_token` |
| `mesh-join-key` | cluster members | `github_runner_cluster_tailscale_join_key` with the `tailscale` mesh, otherwise `github_runner_cluster_headscale_join_key` |
| `actuator.kubeconfig`, `join-urls` | servers and voter-eligible hosts, while the role controller is on | the token and CA of the Secret `fleet-role-actuator-token`, pointed at the first API candidate |
| `headscale-api-key`, `headscale-noise-private-key` | the Headscale server, when set; a standby requires both | the variables of the same names |
| `headscale-litestream-replica.json`, `headscale-litestream-env.json`, `headscale-litestream-files.json` | the Headscale server and standby, when set | the Litestream settings, which may carry the replica's credentials |

No host is given the Tailscale OAuth client secret, the 1Password token, the deploy key or anything else that reaches the repository or the vault.

## What `state.json` holds

The controller reads the inventory alone, so it can compose every host's state in a pass limited to one host. It evaluates no host's facts (the controller pod's own gathered facts are cleared first) and applies no role default for another host.

| Field | Meaning | Source |
|---|---|---|
| `schema_version` | format of this document | constant |
| `collection_version` | the release that composed it | `github_runner_arc_collection_version` |
| `host`, `node_name` | the inventory name and the Kubernetes node name | inventory, `github_runner_cluster_node_name` |
| `node.address`, `node.server_url`, `node.tls_sans`, `node.bootstrap`, `node.native`, `node.eligible` | the host's part in the cluster | `tasks/topology.yml` (`plugins/filter/cluster_topology.py`) |
| `node.inventory_role`, `node.role_authority` | `server` or `agent` from the inventory, and what decides the role on the host | the topology. `role_authority` is `role_file` on a voter-eligible host, where the local role file wins and `inventory_role` is only where it starts, so nothing applying this may override it |
| `cluster.mesh`, `datastore`, `api_port`, `network_policy_enforced`, `etcd_heartbeat_interval`, `etcd_election_timeout`, `max_servers`, `voters`, `role_controller` | settings the group shares | the variables as the controller's host evaluates them, after the role's own group checks (`versions.yml`, `api_port.yml`, `network_policy.yml`, `etcd_timing.yml`, `voters.yml`) |
| `cluster.bootstrap`, `cluster.servers` | the bootstrap host and every server's node name and address | the topology |
| `cluster.headscale` | with a Headscale mesh, the control URL and the server and standby hosts (empty where the role runs none) | the Headscale settings |
| `api_candidates` | the other servers, then the other voter-eligible hosts | the topology, as `github_runner_cluster_api_candidates` orders them |
| `peers` | every other member: host, node name, address, role, eligibility, and how it is reached (`docker_context`, `container_name`, `compose_project`, `native_bin_dir`, `native_server_service`, `etcd_lan_address`, each only where its inventory sets it) | the topology and each peer's inventory variables |
| `headscale.part` | `server` or `standby`, on those hosts only | `github_runner_cluster_headscale_host` (default the bootstrap host) and `_standby_host` |
| `variables` | the host's own `github_runner_cluster_*` inventory settings, and `github_runner_arc_platform_namespace`, without secrets and settings that only work on a control machine | the host's `hostvars`; unset settings take the role's defaults on the host, from the same release. The host agent takes only some of them from here ([What the published state may choose](host-agent.md#what-the-published-state-may-choose)) |

## Where the secrets come from

The pass reads them as it reads any secret. With `github_runner_secrets_source: onepassword`, `arc.yml` asks the adapter for the cluster role's fields too on a pass that publishes, so the fleet's item needs a `k3s-token` field and the reconciler's service account must be able to read it. It only reads. A join key has to be readable by the pass: `headscale_hosted` and `headscale_in_cluster` otherwise keep the keys they create only on the Headscale host, which a pod cannot reach, so such a fleet supplies `github_runner_cluster_headscale_join_key` itself. A server's own copies of its API and Noise keys, on its host, stay authoritative where those variables are unset; a standby has none, so both must be supplied for one. The embedded DERP server's key has no variable, so it is not delivered to a standby. A missing token, join key or standby key, a setting that cannot be evaluated from the inventory alone (one built from a host's facts or from a role default), or a role controller whose actuator token does not exist yet fails the pass before anything is published, naming the host and variable and never a value. The step runs after the rest of the ARC half, so that failure holds no other change back, but it marks the pass failed, so the reconciler runs the whole playbook again on every schedule rather than once per resync interval until it is fixed.

## Who can read it

Each host's account can get its own Secret only (a host in [apply mode](host-agent.md#apply-mode) is also granted the access that section lists), with the token an operator's run creates for it where the host agent is on. So can anything that can read Secrets across the cluster (cluster-admin, which includes the reconciler and a privileged job that reaches a node running such a pod), and anything that can create a pod in the namespace, which nothing else uses. Keep the namespace for these objects alone.
