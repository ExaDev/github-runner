# Host agent

The third and fourth steps of applying the host half from inside the fleet ([#403](https://github.com/ExaDev/github-runner/issues/403)): a launchd daemon (macOS) or systemd timer (Linux) on a Docker host that reads the host's [published desired state](desired-state.md) and records what a run of the per-host part of the cluster role would change. It applies nothing unless [apply mode](#apply-mode) is on for the host. Both are off by default.

## Turning it on

1. Set `github_runner_arc_host_state_enabled: true` and let a reconciler pass publish the state.
2. Set `github_runner_cluster_host_agent: true` and run `site.yml` on the host. The run has a server's API create a token Secret `host-agent-<node name>-token` for the host's ServiceAccount, and places a Python of its own, the agent, a copy of this release's cluster role, an `ansible-core` virtualenv (installed from PyPI) and the unit.

Setting it back to `false` and running again stops the unit and removes its directory, credential included. The token Secret goes with the ServiceAccount, when the host leaves the inventory or publishing is turned off; to revoke it sooner, delete the Secret.

Files are in `/Library/github-runner-host-agent` on macOS and `/usr/local/lib/github-runner-host-agent` on Linux. `credential.json` is root's alone (mode 0600).

## What root runs

The unit runs as root, so no user may be able to change anything it runs. No interpreter on the host is used, a Homebrew, mise or system Python included: the role downloads the CPython [python-build-standalone](https://github.com/astral-sh/python-build-standalone) release that the [`github_runner_standalone_python`](../roles/github_runner_standalone_python/README.md) role pins, checks its SHA-256, and unpacks it into the agent's directory. macOS and Linux on arm64 and x86-64 are pinned; other platforms fail the run. The download needs the host to reach GitHub and PyPI. The [GitHub CLI](https://github.com/cli/cli) that verifies releases is installed beside it in the same way, from its own pinned release and checksum: root must not run one that Homebrew made writable by a user. `ansible-core` is pinned to the release running the play; its dependencies are resolved by pip and not pinned by checksum.

One check, made by the role and again by the agent, refuses any file or directory in the agent's directory, its interpreter, and every directory they or the unit are reached through, following links, that is not owned by root or that its group or others may write. A sticky directory such as `/tmp` is refused too.

- **The role** fails before pip runs as root, and again before it writes the credential or the unit.
- **The agent** exits with status 1 before it reads its configuration or credential. It writes no `status.json` then, so an older one stays; the reason is on standard error, in the journal on Linux (`journalctl -u github-runner-host-agent`) and `/Library/Logs/github-runner-host-agent.log` on macOS.

The check reads owners and permission bits, not access control lists. Where an ancestor is group-writable, as `/usr/local` is on some Debian-derived systems, set `github_runner_cluster_host_agent_dir` to a path under directories only root can write.

## What the published state may choose

The role's per-host part is run with the host's published settings, and on a native node as root. So the agent takes from them only what cannot choose what the host downloads or runs, by the two lists in `roles/github_runner_cluster/files/host_agent_settings.json`:

- **Published:** switches, numbers, quantities, taints, and the k3s and Tailscale version, each only in its own form. A version names a release of the source the host already uses, and can be an older one.
- **Installed:** download addresses, checksums, images, Compose files, paths, units, container names, the Docker context and the like. The run of `site.yml` that installs the agent records what the inventory gives the host, and the agent takes a published one only if it is the same.

Where an installed setting differs, is missing or is new in the published state, the run fails, names it and runs nothing of the role; run `site.yml` on the host to change it. That includes the node mode, which decides whether the native or the Docker part is run. A variable in neither list, such as one of Ansible's own, never reaches the role. The addresses, URLs and node names in the rest of the state may hold no quote, line break or shell character, since they are written into files that Compose, a shell and systemd read. Of another member the agent keeps only its names, address and role, so a path or Docker context of one host's never stops another's run.

This does not protect a host from its cluster. The state still names the servers a node joins and carries the token it joins with, and whoever administers the cluster can run a privileged pod on any of its nodes.

## Apply mode

`github_runner_cluster_host_agent_apply: true` (a YAML boolean, off by default) lets the agent write what it evaluates: the Compose files, the k3s build context, the node entrypoint and the node's `.env`. A node reads them when it is next started or recreated, so an apply starts, restarts and recreates nothing. Every disruptive step, the regrade service and everything under [What is evaluated](#what-is-evaluated) as central stay with a run of `site.yml`, under the guards they already have. That run is also the break-glass.

To turn it on, set the variable in the host's inventory, run `site.yml` on the host and let a reconciler pass publish the state. The agent applies only while both its installed configuration and the published state say so, so setting it back to `false` takes effect at the next pass. A release change needs `site.yml` or [the update setting](#new-releases): the agent refuses state composed by another release than the one it holds.

For the hosts that turn it on, the reconciler binds their ServiceAccounts to `host-agent-apply` objects: `get` and `update` on the `fleet-regrade` Lease and `create` on Leases in its namespace (RBAC cannot limit `create` by name), `list` on Nodes, and `get` on `/readyz/etcd`. So root on such a host can hold that Lease, which delays every other step that waits for it.

A run that finds something to write:

1. takes the `fleet-regrade` Lease, which every step that takes a node away holds, so one host applies at a time and never during a voter swap;
2. checks that this host's Node and every voter's are Ready and that every voter's etcd answers, and otherwise gives the Lease back and tries again at the next run;
3. writes the files;
4. checks the same again and gives the Lease back.

A run of `site.yml` stops the agent before it writes anything an apply writes, and starts it again at the end, so a run that fails in between leaves it stopped. An agent stopped mid-apply gives the Lease back.

A failed or interrupted apply, or a cluster that stays unhealthy for five minutes after it, leaves the Lease to expire and `apply-failed.json` in the agent's directory. That desired state is not applied again; a changed state or a run of `site.yml` clears the way.

The agent refuses, without touching the Lease, a host where:

| Case | Why |
|---|---|
| it is the Headscale server or standby | the mesh step sets these up across hosts |
| it or a peer sets `github_runner_cluster_etcd_lan_address` | the LAN move reads and rolls back through peers |
| the node would move to or from the host network | the move is judged from every host |
| the Colima VM's size differs from the memory or CPUs set | resizing drains through another server |
| the Colima VM's memory is left to be derived from a reserve | the published state does not name the host's other workloads it is derived from |
| the regrade service's files or settings would change | only `site.yml` restarts the service to read them |
| a role directory has still to move into its volume | the move is not part of the per-host path |
| the role controller is on, and the role actuator's scripts, settings or Compose file would change | only `site.yml` restarts the actuator to read them, and a swap would start k3s with the old list of Compose files |
| the role controller may switch the host, Compose files or `.env` would change, and the restart setting is off | the actuator runs Compose with them (see [Servers and voter-eligible hosts](#servers-and-voter-eligible-hosts)) |

Native nodes are not evaluated, so never applied. The result is under `apply` in `status.json`: `applied`, `nothing_to_apply`, `waiting` (Lease or health), `refused`, `failed` or `held_after_failure`, with its reasons.

The files an apply writes are those of the release the agent holds, and state from another release is refused. So apply mode restores files that have drifted from that release, and writes or removes the writable-cgroup containerd template when the setting changes. It rolls out a release only with [the update setting](#new-releases). Without the restart setting below, a changed `.env` takes effect at the node's next recreate.

## Restarting

`github_runner_cluster_host_agent_restart: true` (a YAML boolean, off by default, set and published like the apply setting, which it needs) also lets the agent recreate its node's container where Compose's configuration has changed. It runs `docker compose up` for the host's role, under the `fleet-regrade` Lease, one host at a time:

1. It refuses while a [voter swap](role-controller.md#voter-swap) is in progress, while the node is cordoned by someone else, while another node is annotated `github-runner.exadev.com/host-agent-restart` as applying or failed, when the k3s version in `.env` breaks the upgrade path from what the cluster runs, and, on a voter, unless the [quorum conditions](#quorum-conditions) hold, which include while another voter's k3s has run for less than `github_runner_cluster_server_stability_window` seconds. That age is read from each voter's `/metrics`; what cannot be read refuses.
2. It cordons its node and waits for the ARC runner pods on it to finish. If they do not within the runner wait, it uncordons and tries again at the next run. No job is cut.
3. It checks the cluster's health again, annotates the node, recreates the container, and waits for a kubelet heartbeat later than the container's start with every voter healthy.
4. It removes the annotation, uncordons and gives the Lease back.

A recreate that fails leaves the node cordoned and annotated and the Lease to expire. No other host recreates its own node while the annotation stands. A run of `site.yml` on the host clears the failure; the agent's next run then lifts its own cordon and annotation. The reconciler also grants `get` on `/metrics` for this.

## Servers and voter-eligible hosts

A server's recreate takes an etcd member away, and with the role controller on, the host's role can change at run time. The same two settings cover these hosts, on Docker, with the conditions below. Whatever cannot be read refuses.

### Never beside a voter swap

- **The Lease.** The controller holds `fleet-regrade` for the whole of a swap and acts on no node without it; its actuators check it before every step. The agent holds it from before its checks until the node is back. Each write names the version it read, so only one of the two can take it.
- **An expired Lease.** A controller that is down lets its Lease run out in the middle of a swap. The agent never takes a Lease that carries a swap's id or that the controller last held, however old. The controller resumes the swap, or a run of `site.yml` settles it.
- **The Nodes.** Holding the Lease, the agent also refuses while any Node carries a swap's annotations or a request to remove an etcd member.
- **The switch lock.** Finishing a demotion is the one step an actuator takes without the Lease. So the agent holds the actuator's own lock on the host, inside the actuator's container, while it works. The lock goes when the agent does.
- **Its own cordon.** A cordon left by an agent that was killed is lifted only under the Lease and outside a swap, since the swap may have cordoned the same node.
- **Afterwards.** The agent annotates its Node with the time it brought the node back. The controller decides on no swap until a window of samples has passed since, because the restart makes the host and its peers look unfit. A swap by command is not held back. The controller also refuses a candidate whose Node says an agent's recreate is under way or failed.

### The role file decides

The published state gives a host's inventory role, which a swap does not change. The agent reads the role file again while it holds the Lease and the lock, and refuses unless it agrees with the container that runs, with the Node's etcd label and with its `desired-role` label if it has one. A voter-eligible host with no role file, a server whose datastore is missing or holds k3s's tombstone, and an agent that still holds a server's datastore are refused too. The run that starts the container reads the role file once more and starts that role's service. The agent never writes the role file.

Compose files and `.env` are written only once the node is cordoned and empty, right before the recreate, with the Lease and the lock held. If the images cannot be fetched, or the last look at the cluster refuses, the new files stay and the node is given back on its old container; the next run finds the recreate still to do. A swap in between would start the other service from the new files, which are the ones published for the host.

### Quorum conditions

All of these hold before the cordon, again after the wait for runner pods, and again just before the container is replaced:

- There are at least three voters (or only one, without the role controller), and with the role controller on, exactly `github_runner_cluster_voters`.
- Every Node with the etcd label is a voter: no learner, and no member being removed.
- Every voter is Ready, its etcd answers, and none is at a regrade level.
- Every other voter's k3s has run for the stability window.
- This server's own etcd has a leader, is not a learner, knows exactly as many members as there are voters, and is connected to each of the others. A member whose Node is gone shows here.

After the recreate the same conditions must hold, with the same etcd member id, on a kubelet heartbeat later than the container's start. Only then are the mark and the cordon lifted and the Lease given back. The next host then waits out the stability window.

Images are fetched before the container is touched, so a registry that does not answer takes no member away.

### When the node does not come back

The other voters keep quorum, and nothing takes a second member away: the Node keeps its cordon and its `host-agent-restart` annotation, which stops every other host's agent, and the Lease is left to expire. That state is not applied again.

- If the agent was killed while Compose was replacing the container, no node container may be left. The agent's next run starts the service the role file names, as a reboot of the host would. A member that was removed meanwhile does not rejoin, since the entrypoint idles on k3s's tombstone.
- After the Lease expires, the role controller may swap the voter out like any other that is down.
- A run of `site.yml` on the host converges it and clears the failure.

### Reaching the other servers

A Docker host may not be on the mesh itself, since Tailscale runs in the node's container. Where a direct connection fails, the agent connects through that container with `tailscale nc`. TLS still ends in the agent, so the container sees neither the token nor the answers.

## New releases

The agent evaluates and applies only state composed by the release it holds. With `github_runner_cluster_host_agent_update: true` (a YAML boolean, off by default, set and published like the apply setting) it takes up a newer one itself: when the published state names a later version of the same major, it downloads `exadev-github_runner-<version>.tar.gz` from that version's GitHub release, verifies that this repository's release workflow built it, unpacks it beside the current install, replaces its copy of the role, its callback, its configuration and itself, and starts again as the new agent.

### Who can publish code the host runs as root

The new `agent.py` runs as root. So turning this on trusts whoever can push to the branch [ExaDev/github-runner](https://github.com/ExaDev/github-runner/releases) releases this major version from, which holds the release workflow too. **The check below is worth no more than that branch's protection:** it means something only while nobody can push to `main`, or to `3.x`, without review, and nothing else can, a deploy key that bypasses the branch's rules included. Write access to the releases alone is not enough, since a replaced archive has no valid attestation. That is the same repository an operator installs the collection from and runs as root with `site.yml`; what changes is that a host takes a new release up without an operator choosing to.

The cluster, the fleet's repository and the reconciler cannot supply the code of an update. They only name its version, and the agent refuses one that is not newer than its own, so they cannot put back a release with a known fault either, or one of another major version.

### What the host verifies

- The source is fixed in the installed agent: this repository's release, over HTTPS checked against the system's certificate authorities, never a URL from the cluster.
- The release must carry an [artifact attestation](https://docs.github.com/en/actions/concepts/security/artifact-attestations) (`<archive>.sigstore.json`), which `gh attestation verify` has to accept before anything of the archive is read. It says that this very file was built by this repository's `.github/workflows/release.yml`, run for the branch this major version is released from, on a GitHub-hosted runner. No key is kept anywhere: the workflow is identified to [Sigstore](https://www.sigstore.dev/) by GitHub. A release without one, or with another's, is refused, and nothing is installed in its place.
- The agent's own pinned `gh` makes the check, with no login and none of a user's configuration. It fetches Sigstore's trusted roots, so the host must reach `tuf-repo-cdn.sigstore.dev` and `tuf-repo.github.com`; one that cannot takes up no release.
- The archive's manifest must name the version asked for, so an attested release cannot be served as another.
- It may hold only regular files and directories inside itself, within a size bound.
- The unpacked tree must be changeable by root alone, and its agent must start on this host's interpreter and need no setting that this install's configuration lacks; otherwise the current install stays and the run reports why.

The attestation covers the collection and nothing else. It does not say that what was merged is sound, and says nothing about the settings in the published state, which the role is run with whether or not updates are on.

An agent whose major version moves to a maintenance branch of its own goes on asking for the branch it was released from, so it takes up nothing released from the new one until `site.yml` has installed a release made there.

### Turning updates on for the first time

An agent from a release older than the first attested one verifies nothing, so it must not be what takes that release up.

1. Keep `github_runner_cluster_host_agent_update` off on every host.
2. Once the first attested release is out, [verify it by hand](releases.md#verifying-a-release-by-hand), install it in the fleet's repository and run `site.yml` on every host. Each agent now has the check and its `gh`.
3. On one host, set `github_runner_cluster_host_agent_update: true` and run `site.yml`. When the next release is out and published as the desired state, check that the host took it up: its `configuration.json` names that release and `status.json` no longer reads `version_mismatch`.
4. Then set it on the others.

The interpreter, `gh` and `ansible-core` stay as `site.yml` installed them; a release that needs newer ones fails its check run and waits for `site.yml`, which also goes back to an older release.

## Native nodes

A native agent node (`github_runner_cluster_node_mode: native`) is reported on: the pinned k3s binary, the helper scripts, configuration, secrets and units, the role actuator's scripts and settings, and a restart the unit still waits for. The agent runs the role's per-host part as root there, since those files are root's. With both the apply and restart settings, the agent applies it: a native k3s takes up its files at any restart, so nothing is written until the node is cordoned and empty of runner pods under the `fleet-regrade` Lease, and then the files are written and the unit restarted in one run. The pinned binary is fetched before the cordon. With apply on and restart off, nothing is written. A worker is never taken ahead of the cluster's servers. A voter-eligible standby is applied too, while its role file says it runs as an agent. A native server, a removal of the writable-cgroup runtime and a role change stay with `site.yml`, and a native server is not evaluated. The Tailscale package and login, host prerequisites, the binfmt_misc handlers and the writable-cgroup RuntimeClass and label are not evaluated.

## What a run does

The unit runs `agent.py` as root, hourly by default (`github_runner_cluster_host_agent_interval_seconds`). It reads `state.json` from the host's own Secret through the first API that answers (this host's on a server, then the servers and voter-eligible hosts the run that installed it knew of), keeps the k3s token and mesh join key that `.env` needs, and drops the Secret's other keys unread. It then runs `tasks/host_part.yml` of the cluster role as the user the role runs as, with `--check` (without it only for an apply), against an inventory of this host alone, and records:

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
| `host_network.yml` | judges the one node that may move from every host of the play; the agent only sees that its node would move |
| `etcd_lan.yml` | reads and rolls back through peers |
| `colima_size.yml` | drains and cordons through another server; the agent only sees that its VM would be resized |
| `mesh/main.yml` | sets up the control server and shares the join key between hosts |
| `start_servers.yml` | one server at a time, after reading when the others started |
| `role_actuator.yml` | applies its credential through another server |
| `wait_for_nodes.yml`, `cluster_dns.yml` | read and act on the whole cluster |

The node's `.env` is evaluated on a host that already has one. It is made from the published state, the k3s token and mesh join key in the host's Secret, and two things only a run of `site.yml` measures, which are kept from the `.env` that run wrote: the link's medium and a Colima node's storage bound. A change to either still needs `site.yml`. A Headscale mesh whose control URL the state does not name leaves `.env` unevaluated.
