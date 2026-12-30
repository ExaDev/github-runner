# Host agent

The third step of applying the host half from inside the fleet ([#403](https://github.com/ExaDev/github-runner/issues/403)): a launchd daemon (macOS) or systemd timer (Linux) on a Docker host that reads the host's [published desired state](desired-state.md) and records what a run of the per-host part of the cluster role would change. It is report-only: it never applies anything. It is off by default.

## Turning it on

1. Set `github_runner_arc_host_state_enabled: true` and let a reconciler pass publish the state.
2. Set `github_runner_cluster_host_agent: true` and run `site.yml` on the host. The run has a server's API create a token Secret `host-agent-<node name>-token` for the host's ServiceAccount, and places the agent, a copy of this release's cluster role, an `ansible-core` virtualenv (installed from PyPI) and the unit. The virtualenv needs a Python that the control node's `ansible-core` release supports: set `github_runner_cluster_host_agent_venv_python` where the Python Ansible runs on the host is older.

Setting it back to `false` and running again stops the unit and removes its directory, credential included. The token Secret goes with the ServiceAccount, when the host leaves the inventory or publishing is turned off; to revoke it sooner, delete the Secret.

Files are in `/Library/github-runner-host-agent` on macOS and `/usr/local/lib/github-runner-host-agent` on Linux. `credential.json` is root's alone (mode 0600).

## What a run does

The unit runs `agent.py` as root, hourly by default (`github_runner_cluster_host_agent_interval_seconds`). It reads `state.json` from the host's own Secret through the first API that answers (this host's on a server, then the servers and voter-eligible hosts the run that installed it knew of), and drops the Secret's other keys unread. It then runs `tasks/host_part.yml` of the cluster role as the user the role runs as, with `--check`, against an inventory of this host alone, and records:

- `status.json` in its directory: the result, the names of the tasks that would change something or failed, and the parts not evaluated;
- the annotation `github-runner.exadev.com/host-agent` on the host's Node: the result and the counts. It is written with the node's own kubelet credential, inside the node's container, so the agent's account needs no permission beyond reading its Secret.

No task output or diff is kept, since either may quote a value.

| `result` | Meaning |
|---|---|
| `no_change_in_evaluated_parts` | Nothing evaluated would change. It says nothing about the parts listed in `not_evaluated`. |
| `would_change` | A run of the role would change what `would_change` names. |
| `failed` | The state could not be read, or a task failed or was refused. |
| `version_mismatch` | The state was composed by another release than the agent holds. Run `site.yml` with the reconciler's release. |
| `unsupported` | A native node, which the agent does not evaluate. |

A check run still reads through Docker, including throwaway containers of the node's helper image that read its named volumes, and pulls that image if it is missing.

## What is evaluated

The Docker context, the host's recorded role and running node containers, the Compose files and k3s build context, the entrypoint in the node-files volume, and, on a server with regrading on, the regrade service's files and settings. The shape of the cluster comes from `state.json`, where an operator's run reads other hosts' variables.

Everything else in the role is not evaluated yet; `NOT_EVALUATED_FILES` in `files/host_agent/agent.py` names each task file, and a test fails when `tasks/main.yml` gains a part that is in neither list. The parts that read or act through other hosts are:

| Task file | What it does with other hosts |
|---|---|
| `role_lease_guard.yml` | reads the swap lease through the servers |
| `versions.yml`, `etcd_timing.yml`, `network_policy.yml`, `voters.yml` (and `api_port.yml`, from the desired state pass) | compare the group's settings; the controller runs them |
| `host_network.yml` | judges the one node that may move from every host of the play |
| `etcd_lan.yml` | reads and rolls back through peers |
| `colima_size.yml` | drains and cordons through another server |
| `mesh/main.yml` | sets up the control server and shares the join key between hosts |
| `start_servers.yml` | one server at a time, after reading when the others started |
| `role_actuator.yml` | applies its credential through another server |
| `wait_for_nodes.yml`, `cluster_dns.yml` | read and act on the whole cluster |

The node's `.env` is not compared either, since it takes facts from `etcd_lan.yml`, `colima_storage.yml`, `link.yml`, `kubelet_settings.yml` and the mesh step, so comparing it now would report changes a real run would not make.
