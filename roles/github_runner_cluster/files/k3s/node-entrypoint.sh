#!/bin/sh
# Entry point for the k3s and k3s-agent services in docker-compose.yml: starts Tailscale inside the node's own container, then k3s with its --vpn-auth integration, so each node joins the mesh as its own device. Read from the node-files volume, where the role writes it on every run (tasks/node_files.yml), rather than baked into the k3s image, so a host picks up a change to it at the container's next start, without rebuilding an image Compose would not otherwise rebuild. Nothing this script reads or writes, k3s's files included, is bind-mounted from the host: on a macOS host that would be the home directory the container VM shares over virtiofs, where a hang leaves whatever walks a path through it in uninterruptible sleep, the container with it (see docker-compose.yml).
#
# Usage: node-entrypoint.sh server|agent. Reads, from the container's environment (docker-compose.yml, from .env): K3S_VPN_AUTH_JOIN_KEY, K3S_VPN_AUTH_CONTROL_SERVER_URL (empty for Tailscale's own control plane, a Headscale URL otherwise), K3S_JOIN_SERVER_URL, K3S_TLS_SAN_LIST, K3S_DATASTORE, K3S_API_PORT, K3S_ETCD_HEARTBEAT_INTERVAL and K3S_ETCD_ELECTION_TIMEOUT (server), K3S_ETCD_LAN_ADDRESS and K3S_ETCD_PEER_ADDRESS (server, both unset unless docker-compose.etcd-lan.yml passes them), K3S_NETWORK_POLICY_ENFORCED (server; true drops --disable-network-policy, unset unless docker-compose.network-policy.yml passes it), K3S_MESH_SELF_HOSTED_HEALTH_URL (the bootstrap server of a cluster that runs its own Headscale, see supervise_self_hosted below), and K3S_IMAGE_GC_HIGH_PERCENT, K3S_IMAGE_GC_LOW_PERCENT, K3S_EVICTION_AVAILABLE and K3S_IMAGE_MAXIMUM_GC_AGE (server and agent, unset unless docker-compose.kubelet-config.yml passes them); and, when docker-compose.fleet-role.yml mounts it, the role directory's `role` and `join-url` (fleet_role_dir below).
# No set -e: a failed `tailscale up` falls through to waiting for an address, as it always has, rather than exiting and restarting the container.
set -u

role="${1:?usage: node-entrypoint.sh server|agent}"
join_key="${K3S_VPN_AUTH_JOIN_KEY:-}"
control_server_url="${K3S_VPN_AUTH_CONTROL_SERVER_URL:-}"
self_hosted_health_url="${K3S_MESH_SELF_HOSTED_HEALTH_URL:-}"

# One --node-taint flag per entry of K3S_NODE_TAINTS (key=value:Effect entries separated by spaces, none containing a space), for the server and the agent alike. k3s applies them when the node registers, so a node object that is deleted and registers again gets them back; a taint put on a live node by hand is lost that way.
node_taint_flags=""
for node_taint in ${K3S_NODE_TAINTS:-}; do
  node_taint_flags="$node_taint_flags --node-taint $node_taint"
done

# One --node-label flag per entry of K3S_NODE_LABELS (key=value entries separated by spaces, none containing a space), for the server and the agent alike. The kubelet writes them to its Node each time it starts, overwriting a value a label already has, so the role publishes both of its voter labels with true or false and a setting turned off is written over. Nothing removes a label the role stops passing.
set_node_label_flags() {
  node_label_flags=""
  for node_label in ${K3S_NODE_LABELS:-}; do
    node_label_flags="$node_label_flags --node-label $node_label"
  done
}
set_node_label_flags

# Writes the kubelet drop-in that bounds this node's image and snapshot storage, for the server and the agent alike: imageMaximumGCAge from K3S_IMAGE_MAXIMUM_GC_AGE, and the GC and eviction thresholds that keep the node within what its host can back from K3S_IMAGE_GC_HIGH_PERCENT, K3S_IMAGE_GC_LOW_PERCENT and K3S_EVICTION_AVAILABLE (all three or none; tasks/colima_storage.yml on a Colima node, the inventory's github_runner_cluster_kubelet_* settings on any other). The role sets them through docker-compose.kubelet-config.yml; the drop-in is removed when all are unset. A drop-in rather than --kubelet-arg flags, which the kubelet deprecates for every configuration field: k3s runs the kubelet with --config-dir at this directory, writes its own defaults there as 00-k3s-defaults.conf and leaves other files alone, and the kubelet reads the files in name order, so this one overrides those fields. evictionHard names both of k3s's signals, so the map is whole however the kubelet merges it. The directory is on the k3s data volume, which outlives the container, hence the removal.
kubelet_storage_config=${KUBELET_STORAGE_CONFIG:-/var/lib/rancher/k3s/agent/etc/kubelet.conf.d/50-github-runner-storage.conf}
write_kubelet_storage_config() {
  thresholds="${K3S_IMAGE_GC_HIGH_PERCENT:-}${K3S_IMAGE_GC_LOW_PERCENT:-}${K3S_EVICTION_AVAILABLE:-}"
  if [ -z "$thresholds${K3S_IMAGE_MAXIMUM_GC_AGE:-}" ]; then
    rm -f "$kubelet_storage_config"
    return 0
  fi
  if [ -n "$thresholds" ] && { [ -z "${K3S_IMAGE_GC_HIGH_PERCENT:-}" ] || [ -z "${K3S_IMAGE_GC_LOW_PERCENT:-}" ] || [ -z "${K3S_EVICTION_AVAILABLE:-}" ]; }; then
    echo "K3S_IMAGE_GC_HIGH_PERCENT, K3S_IMAGE_GC_LOW_PERCENT and K3S_EVICTION_AVAILABLE must be set together" >&2
    exit 1
  fi
  mkdir -p "$(dirname "$kubelet_storage_config")"
  {
    printf 'apiVersion: kubelet.config.k8s.io/v1beta1\nkind: KubeletConfiguration\n'
    if [ -n "${K3S_IMAGE_MAXIMUM_GC_AGE:-}" ]; then
      printf 'imageMaximumGCAge: %s\n' "$K3S_IMAGE_MAXIMUM_GC_AGE"
    fi
    if [ -n "$thresholds" ]; then
      printf 'imageGCHighThresholdPercent: %s\nimageGCLowThresholdPercent: %s\n' "$K3S_IMAGE_GC_HIGH_PERCENT" "$K3S_IMAGE_GC_LOW_PERCENT"
      printf 'evictionHard:\n  imagefs.available: "%s"\n  nodefs.available: "%s"\n' "$K3S_EVICTION_AVAILABLE" "$K3S_EVICTION_AVAILABLE"
    fi
  } > "$kubelet_storage_config"
}
write_kubelet_storage_config

# Sets etcd_timing_flags from etcd's timing, for the server only (the agent runs no etcd): K3S_ETCD_HEARTBEAT_INTERVAL and K3S_ETCD_ELECTION_TIMEOUT, in milliseconds, both set or both empty (the role checks that the election timeout is at least five times the heartbeat interval, and that every server has the same values). Empty leaves etcd on k3s's own timing. Each is passed as an --etcd-arg, which k3s also hands to the temporary etcd it starts on every restart to reconcile with an initialised datastore; these two flags do not change what that instance binds to, unlike the listen-peer-urls override that once broke it (see the README's known issues).
set_etcd_timing_flags() {
  etcd_timing_flags=""
  if [ -n "${K3S_ETCD_HEARTBEAT_INTERVAL:-}" ]; then
    etcd_timing_flags="$etcd_timing_flags --etcd-arg=heartbeat-interval=$K3S_ETCD_HEARTBEAT_INTERVAL"
  fi
  if [ -n "${K3S_ETCD_ELECTION_TIMEOUT:-}" ]; then
    etcd_timing_flags="$etcd_timing_flags --etcd-arg=election-timeout=$K3S_ETCD_ELECTION_TIMEOUT"
  fi
}
set_etcd_timing_flags

# Sets api_port_flags from K3S_API_PORT, for the server only: --https-listen-port at that port, or nothing when it is unset, which leaves k3s on its own 6443. docker-compose.api-port.yml sets it only for a port other than the default, and docker-compose.yml publishes the same port on the Docker host, so the kubeconfig k3s writes for 127.0.0.1 at its listen port works on the host. Joining nodes dial it too (github_runner_cluster_api_port in their join URL).
set_api_port_flags() {
  api_port_flags=""
  if [ -n "${K3S_API_PORT:-}" ]; then
    api_port_flags="--https-listen-port=$K3S_API_PORT"
  fi
}
set_api_port_flags

# Sets kube_reserved_flags from K3S_KUBE_RESERVED_CPU, K3S_KUBE_RESERVED_MEMORY and K3S_SYSTEM_RESERVED_MEMORY (github_runner_cluster_k3s_kube_reserved_cpu, github_runner_cluster_k3s_kube_reserved_memory and github_runner_cluster_k3s_system_reserved_memory), for the server only: one --kubelet-arg=kube-reserved=cpu=<millicores>,memory=<quantity> with whichever is set, since the kubelet takes the whole kube-reserved map from the last flag naming it, and --kubelet-arg=system-reserved=memory=<quantity>. Each keeps its amount out of the node's allocatable, so the scheduler admits only the pods that fit beside k3s and what shares the VM. The kubelet enforces allocatable only on the pods' cgroup (its enforce-node-allocatable default, pods): the CPU is then accounting, with enter_k3s_cgroup's weight the protection, while the memory lowers kubepods' memory.max, so the pods together cannot take the reserved memory from k3s. Empty passes nothing.
set_kube_reserved_flags() {
  kube_reserved_flags=""
  kube_reserved=""
  if [ -n "${K3S_KUBE_RESERVED_CPU:-}" ]; then
    kube_reserved="cpu=$K3S_KUBE_RESERVED_CPU"
  fi
  if [ -n "${K3S_KUBE_RESERVED_MEMORY:-}" ]; then
    kube_reserved="${kube_reserved:+$kube_reserved,}memory=$K3S_KUBE_RESERVED_MEMORY"
  fi
  if [ -n "$kube_reserved" ]; then
    kube_reserved_flags="--kubelet-arg=kube-reserved=$kube_reserved"
  fi
  if [ -n "${K3S_SYSTEM_RESERVED_MEMORY:-}" ]; then
    kube_reserved_flags="${kube_reserved_flags:+$kube_reserved_flags }--kubelet-arg=system-reserved=memory=$K3S_SYSTEM_RESERVED_MEMORY"
  fi
}
set_kube_reserved_flags

# Sets regrade_flags to the arguments that put this server at the level the regrade service (docker-compose.yml, files/regrade) last recorded for it, and records the level k3s is about to start at. A server that has never been stepped down has no record and starts at full. Only etcd-only changes k3s's arguments: it turns off the API server, controller manager, scheduler and agent, so the node keeps its etcd member, and its vote, and little else. full and control-plane run the same k3s and differ in the cordon and taint the regrade service puts on the Node.
#
# The regrade service writes regrade_level_file, on the k3s data volume, before it restarts the container, so the level survives the container being recreated and the host restarting; a level is left only by stepping up. regrade_started_file is on the container's tmpfs, so it exists only while this container runs and says what its k3s started at, which the regrade service reads as the level the node is at: k3s hides its arguments from /proc, so they cannot be read back. The paths are the regrade service's too (fleet-regrade-docker.sh); the environment variables replace them only in tests.
# k3s renders its containerd configuration from this template when it is there. The role puts the collection's copy beside this script (tasks/node_files.yml); K3S_CGROUP_WRITABLE (docker-compose.cgroup-writable.yml) has it placed, and without that a copy left by an earlier start, known by its first line, is removed. A template that is not the collection's is never replaced or removed.
containerd_template=${CONTAINERD_TEMPLATE:-/var/lib/rancher/k3s/agent/etc/containerd/config-v3.toml.tmpl}
containerd_template_source=${CONTAINERD_TEMPLATE_SOURCE:-/usr/local/share/github-runner-node/containerd-config-v3.toml.tmpl}
set_containerd_template() {
  template_is_ours=false
  if [ -e "$containerd_template" ] && [ -e "$containerd_template_source" ] && [ "$(head -n 1 "$containerd_template")" = "$(head -n 1 "$containerd_template_source")" ]; then
    template_is_ours=true
  fi
  if [ "${K3S_CGROUP_WRITABLE:-}" != true ]; then
    if [ "$template_is_ours" = true ]; then rm -f "$containerd_template"; fi
    return 0
  fi
  if [ -e "$containerd_template" ] && [ "$template_is_ours" = false ]; then
    echo "github-runner-node: $containerd_template is not this collection's, so it is left as it is" >&2
    exit 1
  fi
  mkdir -p "$(dirname "$containerd_template")"
  cp "$containerd_template_source" "$containerd_template"
}
set_containerd_template

regrade_level_file=${REGRADE_LEVEL_FILE:-/var/lib/rancher/k3s/regrade-level}
regrade_started_file=${REGRADE_STARTED_FILE:-/run/regrade-level}
# Empty unless set_regrade_flags says otherwise, which only the plain server start below calls: a bootstrap server that supervises k3s for an in-cluster Headscale server is never regraded, since etcd-only would stop the kubelet that runs it (the role refuses that combination).
regrade_flags=""

set_regrade_flags() {
  regrade_level=full
  if [ -r "$regrade_level_file" ]; then
    read -r regrade_level < "$regrade_level_file"
  fi
  if [ "$regrade_level" = etcd-only ]; then
    regrade_flags="--disable-apiserver --disable-controller-manager --disable-scheduler --disable-agent"
  fi
  printf '%s\n' "$regrade_level" > "$regrade_started_file"
}

# The host's record of the role it runs, server or agent, and of the server a promoted server joins: the fleet-role volume, which docker-compose.fleet-role.yml mounts read-only, holding the files `role` and `join-url`, each absent until something writes it. Whatever writes them (the role actuator, the role through files/node-volume.sh) replaces each in one rename, so a read finds the old file or the new one. The variables replace the paths only in tests.
fleet_role_dir=${FLEET_ROLE_DIR:-/etc/github-runner}
k3s_server_dir=${K3S_SERVER_DIR:-/var/lib/rancher/k3s/server}

# Runs nothing until the container is stopped, after saying why. Never exits by itself, since restart: unless-stopped starts a container that exits again, and with it this check, for ever. The shell stays PID 1 and waits on a sleep in the background, rather than exec'ing sleep, because the kernel delivers PID 1 only the signals it has a handler for: an exec'd sleep would ignore `docker stop`'s SIGTERM and be killed only once Docker's stop timeout ran out. The loop runs the wait again should the sleep ever end, so nothing after a call of this ever runs.
idle() {
  echo "github-runner-node: $1, so k3s is not started; the container idles until it is stopped" >&2
  trap 'exit 0' TERM INT
  while :; do
    sleep infinity &
    wait $!
  done
}

# Idles when the host is not to run this service's k3s at all: when the role file names another role than this service's (the two services never run together, and a host whose role changed does not start the old one again by its restart policy), or, for a server, when k3s has marked its datastore with a tombstone. k3s writes server/db/etcd/tombstone when etcd tells it this member was removed from the cluster (pkg/daemons/executor/etcd.go at v1.34.1+k3s1), and at its next start moves the datastore aside and joins again as a new learner (Register in pkg/etcd/etcd.go), so a retired server whose container restarted (by its restart policy, a host reboot, a recreate) would become a member again behind the back of whatever removed it; the tombstone is the only record of the removal a host that was down at the time has. A host with no role file runs the service it was started as, as every host did before the file existed.
fleet_role_guard() {
  if [ -e "$fleet_role_dir/role" ]; then
    recorded_role=$(cat "$fleet_role_dir/role" 2>/dev/null) || recorded_role=""
    if [ "$recorded_role" != "$1" ]; then
      idle "$fleet_role_dir/role names '${recorded_role}', not $1"
    fi
  fi
  if [ "$1" = server ] && [ -e "$k3s_server_dir/db/etcd/tombstone" ]; then
    idle "$k3s_server_dir/db/etcd/tombstone says this server's etcd member was removed from the cluster, and k3s started now would join it again as a new member"
  fi
}

# Sets join_url to the URL of the server a server joins: the role directory's join-url when it is not empty, which names a current voter when a promotion has written one, otherwise K3S_JOIN_SERVER_URL from .env, the inventory's bootstrap server, empty on the bootstrap host itself.
set_join_url() {
  join_url=$(cat "$fleet_role_dir/join-url" 2>/dev/null) || join_url=""
  if [ -z "$join_url" ]; then
    join_url=${K3S_JOIN_SERVER_URL:-}
  fi
}

# Exits, without starting k3s, a server that has no server to join and whose datastore a demotion moved aside (server/db.demoted, with no server/db). It was a member of a cluster that still exists, and with nothing to join k3s would bootstrap a second one (--cluster-init, or a fresh SQLite datastore), splitting the fleet. Exits rather than idling, because it can only be wrong: the container restarts and refuses again until a join-url names a current voter. With server/db present k3s reuses the datastore and ignores --cluster-init; with neither, this is a first bootstrap.
refuse_second_cluster() {
  if [ -z "$join_url" ] && [ ! -e "$k3s_server_dir/db" ] && [ -e "$k3s_server_dir/db.demoted" ]; then
    echo "github-runner-node: this host was a member of a cluster ($k3s_server_dir/db.demoted, no $k3s_server_dir/db) and has no server to join, so starting k3s would bootstrap a second cluster; not starting it. Write the URL of a current server (https://<host>:<port>) to join-url in the role directory ($fleet_role_dir on this container, the Compose project's fleet-role volume)." >&2
    exit 1
  fi
}

# Before anything else starts, Tailscale included: a host that is not to run this service must not bring this service's Tailscale device up either.
case "$role" in
  server | agent) fleet_role_guard "$role" ;;
esac
if [ "$role" = server ]; then
  set_join_url
  refuse_second_cluster
fi

# k3s's own vpn-auth integration only runs `tailscale up`; it does not start the daemon itself (without this, k3s fails outright with "tailscale up failed: ... it doesn't appear to be running"). Waits for the control socket before anything talks to it.
mkdir -p /var/run/tailscale /var/lib/tailscale
tailscaled --state=/var/lib/tailscale/tailscaled.state --socket=/var/run/tailscale/tailscaled.sock &
until [ -S /var/run/tailscale/tailscaled.sock ]; do sleep 0.5; done

# Keeps traffic addressed to the mesh on the mesh. Tailscale routes each peer's address through tailscale0 from its own policy table (52), which the kernel consults before the main table, so these routes only catch mesh addresses Tailscale has no route for: every one of them while this node is off the mesh (a self-hosted bootstrap server starting direct, or a node whose control server is down), when etcd, kubelet and flannel keep dialling peers' mesh addresses. Without them those connections take the default route out of the container onto the host's network, where the same range is often the host's own tailnet. Confirmed on a Docker VM whose host ran Tailscale: the hanging connections exhausted the VM's user-mode network proxy and cut the internet off for every container on it until they stopped. The ranges are Headscale's prefixes (templates/headscale/config.yaml.j2) and Tailscale's own, which are the same.
ip route replace unreachable 100.64.0.0/10
ip -6 route replace unreachable fd7a:115c:a1e0::/48

# Only a self-hosted bootstrap server may start without a join key: its first start is what brings up the Headscale server that issues it.
if [ -z "$join_key" ] && [ -z "$self_hosted_health_url" ]; then
  echo "K3S_VPN_AUTH_JOIN_KEY must be set in .env: a reusable, pre-authorised join key for the mesh (see the Tailscale section of docs/architecture.md for how it's provisioned)." >&2
  exit 1
fi

# k3s splits --vpn-auth on commas and each pair on "=", so neither may appear inside the key or the URL. controlServerURL makes k3s's own `tailscale up` register with that server (Headscale) instead of Tailscale's.
vpn_auth="name=tailscale,joinKey=$join_key"
if [ -n "$control_server_url" ]; then
  vpn_auth="$vpn_auth,controlServerURL=$control_server_url"
fi

# --resolv-conf points kubelet at a synthetic file containing only Tailscale's own fixed, well-known MagicDNS resolver IP (100.100.100.100, always this value, regardless of tailnet or control server), with no search domains at all. Without this, kubelet's dnsPolicy: ClusterFirst merges the container's own /etc/resolv.conf search list into every pod's resolv.conf, and that file is owned and overwritten by `tailscale up` itself to include the tailnet's configured search domains. Confirmed live: a personal domain configured as a global Tailscale DNS search path carried a wildcard record pointing at a Netlify-hosted site, and Kubernetes' ndots:5 default made a pod's resolver try every search-suffixed name (e.g. "api.github.com.<that domain>") before the bare hostname, so curl connected to Netlify's edge and TLS hostname verification failed. CoreDNS itself was never affected (it forwards queries verbatim with no ndots/search logic of its own) and still resolves every name through the real Tailscale resolver; this flag only stops kubelet copying the search list into pods.
printf 'nameserver 100.100.100.100\n' > /etc/k3s-resolv.conf

# Brings Tailscale up ourselves, ahead of k3s's own --vpn-auth doing the same thing, to learn this node's Tailscale IP for --node-ip before starting k3s. k3s's own StartVPN (pkg/vpn/vpn.go) skips its `tailscale up` once the backend state is already "Running" from v1.35.0 on, so there its own call becomes a no-op; the pinned v1.34 releases run `tailscale up --authkey ... --reset` on every start whatever the state, which is why the wrapper below waits after it. An already-authenticated daemon keeps its identity through that call, so it does not register a second device, but --reset returns every `tailscale up` or `tailscale set` preference not passed again to its default, and the call adds only --login-server and whatever follows ",extraArgs=" in --vpn-auth. A Tailscale setting this node needs must therefore be a tailscaled daemon flag (as on the tailscaled line above) or go through --vpn-auth's extraArgs, never a separate `tailscale set`.
#
# Only calls `tailscale up` if the daemon isn't already authenticated from its persisted state volume. Confirmed live: calling it unconditionally on every container restart re-registered a brand new device each time under the reusable join key instead of reconnecting the existing one, leaving a growing trail of stale devices on the tailnet. A persisted login needs a moment to reconnect after tailscaled starts (its backend passes through NoState and Starting first), so this waits for the backend to settle before deciding; registering again during that window re-authenticates a node that was about to reconnect by itself.
backend_state() {
  tailscale status --json 2>/dev/null | sed -n 's/^ *"BackendState": *"\([A-Za-z]*\)".*/\1/p'
}

join_mesh() {
  settle=0
  while [ "$settle" -lt 60 ]; do
    case "$(backend_state)" in
      "" | NoState | Starting) settle=$((settle + 1)); sleep 0.5 ;;
      *) break ;;
    esac
  done
  if ! mesh_ip=$(tailscale ip -4 2>/dev/null) || [ -z "$mesh_ip" ]; then
    if [ -n "$control_server_url" ]; then
      tailscale up --auth-key="$join_key" --hostname="$(hostname)" --login-server="$control_server_url"
    else
      tailscale up --auth-key="$join_key" --hostname="$(hostname)"
    fi
    until mesh_ip=$(tailscale ip -4 2>/dev/null) && [ -n "$mesh_ip" ]; do sleep 0.5; done
  fi
}

# The host a joining node dials, from its server URL (https://<host>:<port>): join_url for a server, K3S_URL for an agent. Empty for the bootstrap server, which joins nothing.
join_host_of() {
  join_host=${1#https://}
  join_host=${join_host%%:*}
  printf '%s' "$join_host"
}

# A joining node has to resolve its server URL's hostname (the bootstrap host's MagicDNS name) before k3s can even attempt to bootstrap against it. Confirmed live: k3s failed outright with "dial tcp: lookup <bootstrap host>: no such host" immediately after `tailscale ip -4` had returned a real address, because Tailscale assigns the IP and wires up its MagicDNS resolver as two separate steps. Waits for the host to be a peer in this node's network map (`tailscale ip -4 <name>`) and for MagicDNS itself to answer for it, asking 100.100.100.100 directly: a bare nslookup goes to whatever /etc/resolv.conf names at that moment, which may not yet be Tailscale's resolver. Confirmed in the mesh integration test: a bare nslookup passed, k3s then failed to resolve the same name seconds later and exited, and every restart of the container repeated it before Tailscale had delivered its peers. Only when joining; the bootstrap host has nothing to resolve.
wait_for_mesh_host() {
  if [ -n "$1" ]; then
    until tailscale ip -4 "$1" >/dev/null 2>&1 && nslookup "$1" 100.100.100.100 >/dev/null 2>&1; do sleep 0.5; done
  fi
}

# Writes a `tailscale` into $2, which k3s is started with first on its PATH (tailscale_up_wait_dir below), that runs the real one ($3) for every command unchanged and, after `tailscale up`, waits as wait_for_mesh_host does for $1, the host this node joins, then says so in the container's log. k3s's own --vpn-auth start (StartVPN in k3s's pkg/vpn/vpn.go) runs `tailscale up --authkey ... --timeout=30s --reset` on every start, which restarts the Tailscale backend from its cached network map, and k3s dials the join host as soon as that command returns. Confirmed live on Tailscale's own control plane with Tailscale v1.102.4: the backend reloaded a cached map with no peers ("Start: loaded netmap from disk cache; 0 peers"), so the join host was neither a peer nor a MagicDNS name for about a second, k3s exited with "no such host", and every restart of the container repeated it, so the node never joined. The wait above, before k3s starts, cannot cover it, since the reset comes after it.
#
# $2 is on the image's own filesystem, never under the service's tmpfs mounts: Docker mounts a tmpfs noexec unless told otherwise, and k3s finds the command with Go's exec.LookPath, which passes over a file it may not execute, so a wrapper under /run was never run (confirmed live: the node kept failing as before, with the wrapper in place). The container's filesystem outlives a restart, so the wrapper is written afresh at every start, and removed when the node joins nothing, so a wrapper from an earlier configuration never waits for a host this node no longer joins. Only k3s has $2 on its PATH, so the entrypoint's own tailscale commands run the real one.
tailscale_up_wait_dir=/usr/local/lib/github-runner-node/bin
install_tailscale_up_wait() {
  if [ -z "$1" ]; then
    rm -f "$2/tailscale"
    return 0
  fi
  mkdir -p "$2"
  {
    echo '#!/bin/sh'
    echo '# Written by node-entrypoint.sh (install_tailscale_up_wait) at every start of this container.'
    printf "'%s' \"\$@\" || exit\n" "$3"
    # shellcheck disable=SC2016 # Written into the wrapper unexpanded, for the wrapper to expand.
    echo 'if [ "${1:-}" = up ]; then'
    printf "  until '%s' ip -4 '%s' >/dev/null 2>&1 && nslookup '%s' 100.100.100.100 >/dev/null 2>&1; do sleep 0.5; done\n" "$3" "$1" "$1"
    # The container's log is PID 1's standard error, k3s's own once the entrypoint has exec'd it; k3s keeps this command's output to itself. Best effort: the line is for whoever reads the log (and the mesh integration test), and failing to write it must not fail k3s's tailscale up.
    printf "  echo 'github-runner-node: %s is a peer and resolves after tailscale up' 2>/dev/null > /proc/1/fd/2 || true\n" "$1"
    echo 'fi'
  } > "$2/tailscale"
  chmod 0755 "$2/tailscale"
}

# The admin kubeconfig, in two places. k3s writes it to private_kubeconfig (--write-kubeconfig, at every k3s server invocation below) on every start, by truncating the file and writing it again, and it does so before its API answers. Readers on the host read a copy of published_kubeconfig, which is on the k3s-kubeconfig volume and which the kubeconfig-mirror service copies to the host's kubeconfig directory (github_runner_cluster_kubeconfig_path) the same way, by a rename: the cluster role, and the ARC role on the host that runs it. The mirror, not this script, writes to the host, so that a hang in the host's share stops only the mirror. When k3s wrote there itself and this script removed the file before each start, as Colima's share once required, a host whose k3s restarts often had no whole kubeconfig for most of a minute at a time, and a kubernetes.core task that read it then failed the run with "Invalid kube-config file. No configuration found". The published copy is only ever replaced by a rename, so a reader finds the previous whole file or the next one, never none and never part of one; a server whose k3s is starting, or at the etcd-only regrading level, keeps the last copy its API answered with.
#
# private_kubeconfig is on the k3s-data volume, not the /run tmpfs, so it outlasts a restart too. k3s points /etc/rancher/k3s/k3s.yaml at whichever file it writes, so the kubectl inside the container (the role's docker exec reads, the regrade service) reads the private file through that link.
private_kubeconfig=/var/lib/rancher/k3s/admin-kubeconfig.yaml
published_kubeconfig=/var/lib/github-runner-kubeconfig/kubeconfig.yaml

# Publishes private_kubeconfig as published_kubeconfig when they differ and k3s's API answers /readyz through the copy: the copy is staged beside the published file, on the same file system so that the rename replaces it in one step, and is checked after it is staged, since k3s may truncate the private file again between any check of it and the copy. The staged file's name starts with a dot so that no reader takes it for the kubeconfig. 644, as --write-kubeconfig-mode gives the private file: the mirror keeps the mode, and the role reads the host's copy as the user it connects as (see mesh_server_args).
publish_kubeconfig() {
  [ -s "$private_kubeconfig" ] || return 0
  ! cmp -s "$private_kubeconfig" "$published_kubeconfig" || return 0
  staged=$(mktemp "${published_kubeconfig%/*}/.kubeconfig.yaml.XXXXXX") || return 0
  if cp "$private_kubeconfig" "$staged" && chmod 644 "$staged" \
    && kubectl --kubeconfig "$staged" get --raw /readyz --request-timeout=5s >/dev/null 2>&1; then
    mv -f "$staged" "$published_kubeconfig"
  else
    rm -f "$staged"
  fi
}

# Runs publish_kubeconfig every 2 seconds in the background for the life of the container: k3s rewrites its kubeconfig at every start, whether this script execs it (it stays the publisher's parent) or supervise_self_hosted restarts it. A pass that finds nothing changed costs one cmp.
start_kubeconfig_publisher() {
  while :; do
    publish_kubeconfig
    sleep 2
  done &
}

# Sets server_args to the arguments of `k3s server` on the mesh.
#
# --write-kubeconfig-mode=644: the mode k3s gives private_kubeconfig, and publish_kubeconfig the copy it publishes for the host's kubeconfig directory, where the role reads it as the user it connects as, without become. On a host whose Docker runs containers as root the file is root's, so that user reads it through the permission bits for others; the role creates the directory 0700 for that user, which keeps every other local user out. k3s applies the mode each time it writes the file, at every start.
#
# --disable-network-policy unless K3S_NETWORK_POLICY_ENFORCED is true (github_runner_cluster_network_policy_enforced, through docker-compose.network-policy.yml): with the flag, k3s runs no NetworkPolicy controller, so a NetworkPolicy the API server accepts does nothing; without it, kube-router's enforcement chains sit in the FORWARD path every cross-node pod packet takes. The flag is one of k3s's critical server arguments, which a joining server must share with the cluster (compareConfig in pkg/cluster/bootstrap.go), and each agent copies the server's value when it starts (pkg/agent/config/config.go), so the role checks that every host of the group has the same setting.
#
# --node-ip is K3S_ETCD_PEER_ADDRESS when set (docker-compose.etcd-lan.yml passes it, for a server whose etcd moved onto its LAN address; see "etcd peers over the LAN" in the role README), and otherwise the mesh IP. With --vpn-auth, k3s takes only etcd's address and the certificates' extra names from it: the kubelet's node IP is replaced by the mesh address ("VPN provider overrides configured node-ip parameter", pkg/agent/config/config.go) and so is the API server's advertise address (pkg/cli/server/server.go), which k3s also adds to every certificate's names, so the node, flannel and the API stay on the mesh.
#
# --tls-san K3S_ETCD_LAN_ADDRESS, when set, puts the LAN address into the certificates k3s writes at start, the etcd peer certificate among them (genETCDCerts and fieldsChanged in pkg/daemons/control/deps/deps.go, which regenerate a certificate missing a name). etcd checks a peer's certificate against the address its connection comes from (checkCertSAN in client/pkg/transport/listener_tls.go), and a server that dials a peer's LAN address does so from its own LAN address, so every server needs its own in its certificate before any server's etcd moves onto the LAN.
#
# --node-ip forces etcd's peer-advertise address onto this node's mesh IP. k3s builds etcd's --initial-cluster from config.PrivateIP, which is populated from --node-ip before --vpn-auth's own executor code rebuilds NodeIP from its Tailscale detection (traced through pkg/cli/server/server.go and pkg/executor/embed/embed.go). Without it PrivateIP stays the container's bridge IP, which no other machine can reach, and joining a second server failed with "MemberAdd request timed out". An --etcd-arg override is not a substitute: it also applies to the temporary etcd k3s starts on every restart to reconcile with its datastore, which has no TLS certificates for a 0.0.0.0:2380 listener and failed with "cannot listen on TLS for [::]:2380: KeyFile and CertFile are not presented".
#
# --cluster-init (only when join_url, set by set_join_url above, is empty, and K3S_DATASTORE is not sqlite) bootstraps embedded etcd, or converts an existing single-node SQLite datastore to it, the one migration k3s documents; once initialised, k3s ignores it on restart, so it stays in place permanently. refuse_second_cluster above has already stopped a former member with no join URL, so here it is a first bootstrap or a datastore k3s reuses. A host with a join URL passes --server <url> instead and joins as another control-plane/etcd member.
#
# --https-listen-port is added when K3S_API_PORT is set (set_api_port_flags above), for a second cluster on a Docker host whose default port another cluster already publishes.
#
# --tls-san is added once per entry of K3S_TLS_SAN_LIST: every server's certificate must cover every server's own mesh name, since a client reaching any server directly by that name needs the certificate to match it.
#
# --etcd-arg=heartbeat-interval and --etcd-arg=election-timeout are added when set (set_etcd_timing_flags above), for peers whose traffic goes through a relay and so exceeds etcd's default timing.
#
# regrade_flags (set_regrade_flags above) are added last, and are empty at every level but etcd-only.
mesh_server_args() {
  set -- --disable=traefik
  [ "${K3S_NETWORK_POLICY_ENFORCED:-}" = true ] || set -- "$@" --disable-network-policy
  set -- "$@" --write-kubeconfig-mode=644 \
    --vpn-auth="$vpn_auth" \
    --resolv-conf=/etc/k3s-resolv.conf \
    --node-ip="${K3S_ETCD_PEER_ADDRESS:-$mesh_ip}"
  for flag in $api_port_flags; do set -- "$@" "$flag"; done
  if [ -n "$join_url" ]; then
    set -- "$@" --server "$join_url"
  elif [ "${K3S_DATASTORE:-etcd}" != sqlite ]; then
    set -- "$@" --cluster-init
  fi
  for san in ${K3S_TLS_SAN_LIST:-} ${K3S_ETCD_LAN_ADDRESS:-}; do set -- "$@" --tls-san "$san"; done
  for flag in $etcd_timing_flags; do set -- "$@" "$flag"; done
  for flag in $kube_reserved_flags; do set -- "$@" "$flag"; done
  for flag in $regrade_flags; do set -- "$@" "$flag"; done
  server_args="$*"
}

# Sets server_args to the arguments of `k3s server` off the mesh, for a self-hosted bootstrap server whose Headscale server is not answering yet. No --vpn-auth, no --node-ip and no mesh resolver, so k3s and the Headscale static pod come up on the container's own network. No --cluster-init either: a fresh server starts on SQLite, and restarting it on the mesh with --cluster-init converts that to etcd with the mesh IP as etcd's peer address from the start, while an already-initialised server finds its etcd datastore regardless.
direct_server_args() {
  set -- --disable=traefik
  [ "${K3S_NETWORK_POLICY_ENFORCED:-}" = true ] || set -- "$@" --disable-network-policy
  set -- "$@" --write-kubeconfig-mode=644
  for flag in $api_port_flags; do set -- "$@" "$flag"; done
  for san in ${K3S_TLS_SAN_LIST:-}; do set -- "$@" --tls-san "$san"; done
  for flag in $etcd_timing_flags; do set -- "$@" "$flag"; done
  for flag in $kube_reserved_flags; do set -- "$@" "$flag"; done
  server_args="$*"
}

# Moves every process of the container out of its cgroup v2 root into a child cgroup, init, delegates every controller to the root's children, and gives init the CPU weight K3S_CPU_WEIGHT (github_runner_cluster_k3s_cpu_weight), before k3s starts. k3s then runs in init, beside the kubepods cgroup the kubelet makes for the pods, and with the weight above kubepods' (which the kubelet sets from the node's allocatable CPU, about 157 for 4 CPUs) etcd and the API server get the CPU they ask for before the runner pods on this node do.
#
# The move is what k3s does itself, but only as PID 1 (EvacuateCgroup2 in pkg/cli/cmds/init_linux.go, through rootlesskit's cgrouputil), and cgroup v2 refuses the kubelet's pod cgroups while processes remain in the root: without it a k3s that is not PID 1, as under supervise_self_hosted, fails with "cannot enter cgroupv2 /sys/fs/cgroup/kubepods with domain controllers -- it is in an invalid state". A k3s exec'd as PID 1 after this evacuates again, from init into init/init, and delegates init's controllers to it; the weight stays on init, which holds all of k3s.
#
# Without K3S_CPU_WEIGHT it moves the processes and leaves init at the kernel's default weight, as k3s ran before the setting existed. That is a real state, not a hypothetical one: the role copies this script to every host before it recreates the servers one at a time, so a server whose container predates the setting runs this script with its old environment until its turn, and any restart of it meanwhile (a k3s crash, a regrade, a VM reboot) must start k3s as before rather than not at all. On cgroup v1 (no cgroup.controllers in the root) it changes nothing and says so. The root is /sys/fs/cgroup; K3S_CGROUP_ROOT replaces it only in tests.
enter_k3s_cgroup() {
  cgroup_root=${K3S_CGROUP_ROOT:-/sys/fs/cgroup}
  cpu_weight=${K3S_CPU_WEIGHT:-}
  if [ ! -f "$cgroup_root/cgroup.controllers" ]; then
    echo "github-runner-node: $cgroup_root is not a cgroup v2 root, so k3s starts without a CPU weight over the pods" >&2
    return 0
  fi
  mkdir -p "$cgroup_root/init"
  xargs -n1 < "$cgroup_root/cgroup.procs" > "$cgroup_root/init/cgroup.procs" 2>/dev/null || true
  sed -e 's/ / +/g' -e 's/^/+/' < "$cgroup_root/cgroup.controllers" > "$cgroup_root/cgroup.subtree_control"
  if [ -z "$cpu_weight" ]; then
    echo "github-runner-node: K3S_CPU_WEIGHT is not set (a container created before the setting), so k3s starts at the default CPU weight until the role recreates this container" >&2
    return 0
  fi
  printf '%s\n' "$cpu_weight" > "$cgroup_root/init/cpu.weight"
}

control_server_answers() {
  wget -q -T 5 -O /dev/null "$self_hosted_health_url" 2>/dev/null
}

# The bootstrap server of a cluster whose Headscale server runs inside the cluster, as a static pod on this node. k3s cannot start with --vpn-auth until Headscale answers, and Headscale cannot answer until k3s runs its static pod, so this node always starts off the mesh first: k3s runs directly on the container's network, kubelet starts the Headscale static pod, and once Headscale answers (and there is a join key), k3s is stopped and started again on the mesh. Only the k3s process restarts, never the container, so the Headscale pod keeps running throughout and the mesh has a control server to register with. The same sequence covers the first start, when the join key does not exist yet, and every later cold start (a reboot, a recreated container).
supervise_self_hosted() {
  enter_k3s_cgroup
  start_kubeconfig_publisher
  k3s_pid=""
  watcher_pid=""
  trap 'if [ -n "$k3s_pid" ]; then kill -TERM "$k3s_pid" 2>/dev/null; wait "$k3s_pid"; fi; exit 0' TERM INT
  while :; do
    if [ -n "$join_key" ] && control_server_answers; then
      mode=mesh
      join_mesh
      mesh_server_args
    else
      mode=direct
      direct_server_args
    fi
    echo "Starting k3s server ($mode)"
    # shellcheck disable=SC2086 # Word splitting of server_args, node_taint_flags and node_label_flags is deliberate: every argument is a flag or a value without spaces.
    /bin/k3s server --write-kubeconfig="$private_kubeconfig" $server_args $node_taint_flags $node_label_flags &
    k3s_pid=$!
    watcher_pid=""
    if [ "$mode" = direct ] && [ -n "$join_key" ]; then
      (until control_server_answers; do sleep 2; done; echo "The control server answers; restarting k3s on the mesh"; kill -TERM "$k3s_pid") &
      watcher_pid=$!
    fi
    wait "$k3s_pid" || true
    if [ -n "$watcher_pid" ]; then kill "$watcher_pid" 2>/dev/null || true; fi
    sleep 2
  done
}

case "$role" in
  server)
    if [ -n "$self_hosted_health_url" ]; then
      supervise_self_hosted
    fi
    join_mesh
    server_join_host=$(join_host_of "$join_url")
    wait_for_mesh_host "$server_join_host"
    install_tailscale_up_wait "$server_join_host" "$tailscale_up_wait_dir" /usr/local/bin/tailscale
    set_regrade_flags
    mesh_server_args
    # Before the publisher, as in supervise_self_hosted: a process forked into the root while the move runs would make the subtree_control write fail.
    enter_k3s_cgroup
    start_kubeconfig_publisher
    # shellcheck disable=SC2086 # As above.
    PATH="$tailscale_up_wait_dir:$PATH" exec /bin/k3s server --write-kubeconfig="$private_kubeconfig" $server_args $node_taint_flags $node_label_flags
    ;;
  agent)
    agent_join_host=$(join_host_of "${K3S_URL:-}")
    install_tailscale_up_wait "$agent_join_host" "$tailscale_up_wait_dir" /usr/local/bin/tailscale
    # shellcheck disable=SC2086 # As above.
    PATH="$tailscale_up_wait_dir:$PATH" exec /bin/k3s agent --vpn-auth="$vpn_auth" --resolv-conf=/etc/k3s-resolv.conf $node_taint_flags $node_label_flags
    ;;
  *)
    echo "usage: node-entrypoint.sh server|agent" >&2
    exit 2
    ;;
esac
