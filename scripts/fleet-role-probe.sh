#!/usr/bin/env bash
# The role controller's per-node probe (see roles/github_runner_arc/templates/fleet-role.yaml.j2): the `fleet-role-probe` DaemonSet runs this on every node that is an etcd voter or marked eligible and has a kubelet, with host networking, so it measures the path the node's own etcd and kubelet use. Every REPORT_SECONDS it takes one sample, appends it to the window of the last window_samples samples it keeps in its data directory on the node (FSYNC_DIR, so the window survives this pod being replaced), and publishes the window's summary (window_summary in scripts/fleet-role-stats.jq) as this node's entry in the shared probe ConfigMap, which scripts/fleet-role.sh reads. The window itself is never published: every patch of the ConfigMap rewrites the whole object in the datastore, so an entry is held to probe_entry_limit_bytes, and a summary over it is refused and not published.
#
# Only a node the controller judges is measured: a voter, or a host the owner marks eligible (ELIGIBLE_LABEL, with the value true). The DaemonSet schedules a pod on no other node, and a pod that finds its node is neither (a label removed while it runs) records nothing and removes the entry and the window it has from when it was one, as does a pod that is stopped on a node that is neither any more or is gone, so the ConfigMap, which holds at most a mebibyte, grows with the hosts that decide the cluster's control plane and not with the fleet.
#
# A sample holds, per node: the longest this pod was held up while it asked for pauses of ten milliseconds over one election timeout (late_ms), and over the whole time since the last sample (stall_ms), so that a stall between two samples is not missed: how long the node's processes, etcd among them, go without a processor (a node in a VM cannot see its host's load, only that it is not run); the TCP connect time to the k3s supervisor port (SUPERVISOR_PORT) of every voter but the node itself, at the address its etcd member listens on for peers (a connect that does not complete within the election timeout is recorded as the election timeout, so loss shows as tail latency); on a voter, what etcd's own metrics gained since the last sample (the WAL fsync and backend commit histograms, the round trip to each peer, leader changes) and whether it has a leader, is a learner and is connected to its peers; on a node that is not a voter, an fdatasync probe in the k3s data directory once per window, with the write size etcd's own fio check uses; the memory pressure and MemAvailable the regrade core reads; and the medium of the node's link: the value of its LINK_LABEL Node label when it has one, which the cluster role reads on the host itself (the medium of the interface a Mac's Colima VM is bridged to, or of the interface a Linux host's default route leaves by), and otherwise the medium of the interface this pod's default route leaves by. The label decides when the node has it because a node in a container or a VM sees only its own virtual interface: a k3s container's veth, which reads unknown, or a VM's virtio NIC, which reads wired whatever the Mac beneath it uses.
#
# `fleet-role-probe.sh check link|connect <address>|memory|etcd|fsync|late` takes one of those readings alone, prints it and exits, with no cluster access (connect needs ELECTION_TIMEOUT_MS and SUPERVISOR_PORT, late ELECTION_TIMEOUT_MS; the others need nothing but the settings below), so that each can be compared with a reading taken by hand on the host it runs on.
#
# Env:
# - NODE_NAME: the node this pod runs on (the downward API's spec.nodeName). Required.
# - NAMESPACE: the namespace of the ConfigMap. Required.
# - ELECTION_TIMEOUT_MS: the cluster's etcd election timeout, which is how long a peer connect may take before it counts as lost. Required.
# - SUPERVISOR_PORT: the port every k3s server's supervisor listens on (github_runner_cluster_api_port, which the cluster role holds the same on every host), which the connect time is measured to. Required.
# - ELIGIBLE_LABEL: the Node label, with the value true, that marks a host the controller may promote or demote. Required.
# - LINK_LABEL: the Node label the cluster role publishes the host's link medium in, wired, wifi or unknown. Required.
# - PROBE_CONFIGMAP: the shared ConfigMap, created by the role, that every probe patches its own key of (default fleet-role-probe).
# - REPORT_SECONDS: seconds between samples (default 15, the node recovery watcher's poll).
# - REPORT_ONCE: when "true", take one sample and exit, for tests.
# - VOTER_LABEL: the Node label that marks an etcd member (default node-role.kubernetes.io/etcd=true).
# - ETCD_METRICS_URL: where a voter's etcd serves its metrics (default http://127.0.0.1:2381/metrics, the listener k3s keeps).
# - PRESSURE_THRESHOLD, AVAILABLE_FLOOR_PERCENT: the regrade core's limit (the controller's FLEET_ROLE_PRESSURE_THRESHOLD and FLEET_ROLE_AVAILABLE_FLOOR_PERCENT), which the summary counts the samples over. Required.
# - FSYNC_DIR: a directory on the filesystem k3s keeps its data on, which the fdatasync probe writes in and the window is kept in, as window.json (default /var/lib/rancher/k3s/fleet-role-probe).
# - NODE_LINK: the link reader the cluster role runs on the host too (roles/github_runner_cluster/files/node-link.sh), whose default_route_interface and link_type read this pod's own (default /app/node-link.sh). SYS_CLASS_NET and PROC_NET_ROUTE, which it reads, are where the host's /sys/class/net and /proc/net/route are (the defaults).
# - FLEET_REGRADE_CORE: the regrade core (roles/github_runner_cluster/files/regrade/fleet-regrade-core.sh), whose own psi_avg300 and meminfo_kb read the memory signals (default /app/fleet-regrade-core.sh). PSI_FILE and MEMINFO_FILE, which it reads, default here to /proc/pressure/memory and /proc/meminfo, which a pod's own procfs serves for the whole node as it does /proc/meminfo, so nothing is mounted for them. A kernel without pressure stall information (built or booted without it) has no /proc/pressure or, on older kernels, has the files and refuses to read them (EOPNOTSUPP); the sample then has no pressure reading and the memory figures from /proc/meminfo alone, which the controller judges by MemAvailable alone and reports with the pressure unknown.
set -euo pipefail

PROBE_CONFIGMAP="${PROBE_CONFIGMAP:-fleet-role-probe}"
REPORT_SECONDS="${REPORT_SECONDS:-15}"
REPORT_ONCE="${REPORT_ONCE:-false}"
VOTER_LABEL="${VOTER_LABEL:-node-role.kubernetes.io/etcd=true}"
ETCD_METRICS_URL="${ETCD_METRICS_URL:-http://127.0.0.1:2381/metrics}"
FSYNC_DIR="${FSYNC_DIR:-/var/lib/rancher/k3s/fleet-role-probe}"
WINDOW_FILE="${FSYNC_DIR}/window.json"
NODE_LINK="${NODE_LINK:-/app/node-link.sh}"
FLEET_REGRADE_CORE="${FLEET_REGRADE_CORE:-/app/fleet-regrade-core.sh}"
PSI_FILE="${PSI_FILE:-/proc/pressure/memory}"
MEMINFO_FILE="${MEMINFO_FILE:-/proc/meminfo}"
# The core reads its settings from an environment file when there is one; the probe has none, and must not pick up another by the core's default path.
# shellcheck disable=SC2034 # read by the sourced core
FLEET_REGRADE_ENV=/nonexistent
MODULES="$(dirname "$0")"

# The size of one write of etcd's own disk check (fio --bs=2300), the size of a typical WAL entry.
readonly etcd_fio_write_bytes=2300

# shellcheck source=/dev/null
. "$FLEET_REGRADE_CORE"
# A pod is a Linux process whatever the host beneath its node runs, so the reader reads Linux's files.
# shellcheck disable=SC2034 # read by the sourced reader
NODE_LINK_SYSTEM=Linux
# shellcheck source=/dev/null
. "$NODE_LINK"

log() { echo "[$(date -u +%Y-%m-%dT%H:%M:%SZ)] $*" >&2; }

# The memory pressure the regrade core reads, or nothing on a kernel without pressure stall information: one built or booted without it has no PSI_FILE or, on older kernels, has it and refuses to read it (EOPNOTSUPP), so a read that fails gives the same answer as a file that is not there.
pressure_reading() {
  [ -e "$PSI_FILE" ] || return 0
  psi_avg300 2> /dev/null || true
}

# The tail percentile and the samples a window holds are defined once, in the module the controller reads them from too.
read -r tail_percentile window_samples < <(jq -nr -L "$MODULES" 'include "fleet-role-stats"; "\(tail_percentile) \(window_samples)"')
window_seconds=$((REPORT_SECONDS * window_samples))

# Whether the process has been asked to stop, which the trap set below notes.
stopping=false

# The longest this process was held up beyond a pause it asked for, over $1 milliseconds of pauses of $2 milliseconds, left in held_up_ms. Nothing is started for a pause (it is a read, with a time limit, of a pipe nobody writes to), so the reading is of the scheduler and not of starting processes, and it costs next to no processor time. It ends early when the process is asked to stop. EPOCHREALTIME has no option to use a dot whatever the locale, so its last six digits are taken as microseconds.
measure_held_up() {
  local duration_us=$(($1 * 1000)) pause_us=$(($2 * 1000)) pause directory pipe started before after longest=0
  printf -v pause '%d.%03d' $(($2 / 1000)) $(($2 % 1000))
  directory="$(mktemp -d)"
  mkfifo "$directory/pipe"
  exec {pipe}<> "$directory/pipe"
  rm -r "$directory"
  started="${EPOCHREALTIME//[!0-9]/}"
  after="$started"
  while [ "$stopping" = false ] && [ $((after - started)) -lt "$duration_us" ]; do
    # From the end of the last pause, not from a clock read anew, so that no moment of the loop is left out of every reading.
    before="$after"
    read -r -t "$pause" -u "$pipe" || true
    after="${EPOCHREALTIME//[!0-9]/}"
    if [ $((after - before - pause_us)) -gt "$longest" ]; then longest=$((after - before - pause_us)); fi
  done
  exec {pipe}>&-
  printf -v held_up_ms '%d.%03d' $((longest / 1000)) $((longest % 1000))
}

# How long the process is held up while it asks for pauses of a tenth of a heartbeat at k3s's default election timeout, over one election timeout: the reading a sample takes, fine enough to tell a heartbeat.
late_ms() {
  : "${ELECTION_TIMEOUT_MS:?ELECTION_TIMEOUT_MS is required}"
  measure_held_up "$ELECTION_TIMEOUT_MS" 10
}

# The pause of the watch kept between samples, in milliseconds: it is there to see stalls of an election timeout, which a tenth of k3s's default is fine enough for, and wakes the processor ten times a second and no more.
readonly watch_pause_ms=100

# The larger of two decimal numbers.
larger() { awk -v a="$1" -v b="$2" 'BEGIN { print (a + 0 > b + 0) ? a : b }'; }

# The time curl took to connect to a peer's k3s supervisor port, in milliseconds. The request itself is not the point (the port speaks TLS, and curl's HTTP is refused), only the connection: curl reports a connect time of zero when it never completed, and then the reading is the election timeout. Never etcd's own peer port, although that is the path the reading stands for: etcd logs every connection that does not complete a TLS handshake there ("rejected connection on peer endpoint", which acceptLoop in client/pkg/transport/listener_tls.go reports and server/embed/config_logging.go logs at v3.6), so a probe of it puts a line in every voter's log every period. The supervisor listens on every address of the node, the one k3s records for the etcd member included, on a voter regraded to etcd-only too (ListenAndServe in pkg/daemons/control/server.go runs whatever is disabled), and discards its own server's errors unless k3s logs at debug (initClusterAndHTTPS in pkg/cluster/https.go at v1.34.1+k3s1). etcd's own round trip histogram, which a voter also reads, cannot stand in for this: its prober records its smoothed round trip whether or not the last probes succeeded (monitorProbingStatus in server/etcdserver/api/rafthttp/probing_status.go), so a peer that is cut off keeps its last good figure there.
connect_ms() {
  local host=$1 seconds
  : "${ELECTION_TIMEOUT_MS:?ELECTION_TIMEOUT_MS is required}"
  [[ "$host" != *:* ]] || host="[${host}]"
  : "${SUPERVISOR_PORT:?SUPERVISOR_PORT is required}"
  seconds="$(curl --silent --output /dev/null --connect-timeout "$(awk -v ms="$ELECTION_TIMEOUT_MS" 'BEGIN { printf "%.3f", ms / 1000 }')" \
    --write-out '%{time_connect}' "http://${host}:${SUPERVISOR_PORT}/" 2> /dev/null || true)"
  awk -v s="$seconds" -v timeout="$ELECTION_TIMEOUT_MS" 'BEGIN { if (s + 0 == 0) printf "%d\n", timeout; else printf "%.3f\n", s * 1000 }'
}

# The tail of fdatasync latency in this directory's filesystem, in milliseconds, from etcd's own fio check (--rw=write --ioengine=sync --fdatasync=1 --bs=2300) at the fewest writes that give the tail a sample of its own.
fsync_ms() {
  fio --rw=write --ioengine=sync --fdatasync=1 --directory="$FSYNC_DIR" --size=$((etcd_fio_write_bytes * window_samples)) --bs="$etcd_fio_write_bytes" \
    --name=fleet-role-probe --unlink=1 --output-format=json \
    | jq -r --arg percentile "${tail_percentile}.000000" '.jobs[0].sync.lat_ns.percentile[$percentile] / 1000000'
}

# The nodes JSON's voters, as a JSON array of name and the address their etcd member listens on for peers: the etcd.k3s.cattle.io/node-address annotation, which k3s's etcd metadata controller keeps on every etcd server's Node at the address it builds the member's peer URL from (pkg/etcd/metadata_controller.go at v1.34.1+k3s1). That is the node's InternalIP while etcd uses the mesh address, and its LAN address once github_runner_cluster_etcd_peers_over_lan has moved it; the connect is made there, so it crosses the path etcd's peer traffic takes.
voters_of() {
  jq -c --arg label "${VOTER_LABEL%%=*}" --arg value "${VOTER_LABEL#*=}" '[.items[] | select((.metadata.labels // {})[$label] == $value) | {name: .metadata.name, ip: .metadata.annotations["etcd.k3s.cattle.io/node-address"]}]' <<< "$1"
}

# Whether this node is among the voters (a JSON array from voters_of).
is_voter_in() {
  jq --arg node "$NODE_NAME" 'any(.[]; .name == $node)' <<< "$1"
}

# Whether this node is marked eligible in the nodes JSON. A node the JSON does not list is not.
is_eligible_in() {
  jq --arg node "$NODE_NAME" --arg label "$ELIGIBLE_LABEL" 'any(.items[]; .metadata.name == $node and (.metadata.labels // {})[$label] == "true")' <<< "$1"
}

# The value of this node's LINK_LABEL in the nodes JSON, empty when the node has no such label.
labelled_link_in() {
  jq -r --arg node "$NODE_NAME" --arg label "$LINK_LABEL" '[.items[] | select(.metadata.name == $node) | (.metadata.labels // {})[$label] | strings] | first // ""' <<< "$1"
}

# Removes this node's entry from the ConfigMap, and then its window, which a node measured again starts afresh. A key set to null in a merge patch is removed.
remove_entry() {
  local patch
  patch="$(mktemp)"
  jq -n --arg node "$NODE_NAME" '{data: {($node): null}}' > "$patch"
  kubectl patch configmap "$PROBE_CONFIGMAP" -n "$NAMESPACE" --type merge --patch-file "$patch" > /dev/null || { rm -f "$patch"; return 1; }
  rm -f "$patch" "$WINDOW_FILE"
}

# What the pod does when it is stopped: if its node is neither a voter nor eligible any more (the DaemonSet stops the pod of a node that has lost both labels) or is gone, its entry is removed, so the ConfigMap holds only the hosts that decide the control plane; a pod stopped for any other reason (a new image, the node shutting down) leaves the entry for the pod that follows it to extend. The API can fail here, and a pod that is going away has nothing to retry it with.
retire() {
  local nodes_json
  if nodes_json="$(kubectl get nodes -o json)" && [ "$(is_voter_in "$(voters_of "$nodes_json")")" != true ] && [ "$(is_eligible_in "$nodes_json")" != true ]; then
    remove_entry || log "could not remove this node's entry"
  fi
  exit 0
}

# Takes one sample and publishes it. $1 is "true" on the first pass of this process, which for a node that is not a voter is the only sign this probe has of k3s having restarted (a voter sees it in etcd's counters going backwards).
report() {
  local first=$1 now entry voters is_voter eligible tcp='{}' peer_name peer_ip ms etcd='null' restarted=false cumulative='null' etcd_id='null'
  local iface link link_source fsync='null' fsync_at patch metrics reading change psi='' late new_entry summary size limit_bytes
  # First, straight after the wait between samples: the pod's own processor limit holds back what has just used its share, which the rest of a sample does.
  late_ms
  late="$held_up_ms"
  stalled_ms="$(larger "$stalled_ms" "$late")"
  now="$(date +%s)"
  # This node's window is read from its data directory once, when the process starts, and kept from then on, so a sample costs two API calls (the nodes, then the patch), which are all a probe on a poor path can be asked to make in a period.
  if [ "$entry_loaded" != true ]; then
    if [ -e "$WINDOW_FILE" ]; then entry="$(jq -c . "$WINDOW_FILE")" || return 1; else entry=null; fi
    # Kept as read, so that a pass that publishes nothing loses none of the window.
    kept_entry="$entry"
    entry_loaded=true
  else
    entry="$kept_entry"
  fi
  nodes_json="$(kubectl get nodes -o json)" || return 1
  voters="$(voters_of "$nodes_json")"
  is_voter="$(is_voter_in "$voters")"
  eligible="$(is_eligible_in "$nodes_json")"
  if [ "$is_voter" != true ] && [ "$eligible" != true ]; then
    if [ "$entry" != null ] || [ -e "$WINDOW_FILE" ]; then
      remove_entry
      kept_entry=null
    fi
    return 0
  fi

  while IFS=$'\t' read -r peer_name peer_ip; do
    ms="$(connect_ms "$peer_ip")"
    tcp="$(jq -c --arg peer "$peer_name" --argjson ms "$ms" '. + {($peer): $ms}' <<< "$tcp")"
  done < <(jq -r --arg node "$NODE_NAME" '.[] | select(.name != $node) | [.name, .ip] | @tsv' <<< "$voters")

  if [ "$is_voter" = true ]; then
    if metrics="$(curl --silent --show-error --fail --max-time "$REPORT_SECONDS" "$ETCD_METRICS_URL")"; then
      reading="$(jq -Rs -L "$MODULES" 'include "fleet-role-stats"; etcd_reading' <<< "$metrics")"
      change="$(jq -c -L "$MODULES" --argjson previous "$(jq -c '.last' <<< "$entry")" --argjson now "$reading" 'include "fleet-role-stats"; etcd_sample($previous; $now)' <<< null)"
      etcd="$(jq -c '.sample' <<< "$change")"
      restarted="$(jq -c '.restarted' <<< "$change")"
      cumulative="$(jq -c '.cumulative' <<< "$change")"
      etcd_id="$(jq -c '.id' <<< "$reading")"
    else
      log "could not read ${ETCD_METRICS_URL}; this sample has no etcd reading"
      cumulative="$(jq -c '.last' <<< "$entry")"
      etcd_id="$(jq -c '.etcd_id' <<< "$entry")"
    fi
  else
    restarted="$first"
  fi

  iface="$(default_route_interface)"
  link="$(labelled_link_in "$nodes_json")"
  link_source=label
  if [ -z "$link" ]; then
    link="$(link_type "$iface")"
    link_source=interface
  fi
  fsync_at="$(jq -c '.fsync_at' <<< "$entry")"
  if [ "$is_voter" != true ] && { [ "$fsync_at" = null ] || [ $((now - fsync_at)) -ge "$window_seconds" ]; }; then
    fsync="$(fsync_ms)"
    fsync_at="$now"
  fi

  psi="$(pressure_reading)"

  # The window goes in on standard input, never as an argument: it holds a window of samples, and one argument is limited to a fraction of the argument space (128 KiB on Linux).
  new_entry="$(jq -c -L "$MODULES" --argjson now "$now" --argjson tcp "$tcp" --argjson etcd "$etcd" \
    --argjson restarted "$restarted" --argjson cumulative "$cumulative" --argjson etcd_id "$etcd_id" --argjson fsync "$fsync" --argjson fsync_at "$fsync_at" --argjson late "$late" --argjson stalled "$stalled_ms" \
    --arg psi "$psi" --arg avail "$(meminfo_kb MemAvailable)" --arg total "$(meminfo_kb MemTotal)" --arg iface "$iface" --arg link "$link" --arg link_source "$link_source" '
    include "fleet-role-stats";
    def number: if . == "" then null else tonumber end;
    . as $entry
    | {t: $now, tcp: $tcp, etcd: $etcd, restarted: $restarted, psi: ($psi | number), avail_kb: ($avail | number), total_kb: ($total | number),
     link: $link, link_source: $link_source, iface: (if $iface == "" then null else $iface end), fsync_ms: $fsync, late_ms: $late, stall_ms: $stalled} as $sample
    | {etcd_id: $etcd_id, last: $cumulative, fsync_at: $fsync_at, samples: ((($entry.samples // []) + [$sample]) | .[-window_samples:])}' <<< "$entry")" || return 1
  summary="$(jq -c -L "$MODULES" --argjson limit "$summary_config" --arg node "$NODE_NAME" --argjson ready "$(jq -c -L "$MODULES" 'include "fleet-role-stats"; ready_times' <<< "$nodes_json")" 'include "fleet-role-stats"; window_summary($limit; $node; $ready)' <<< "$new_entry")" || return 1
  size="$(printf '%s' "$summary" | wc -c | tr -d ' ')"
  limit_bytes="$(jq -n -L "$MODULES" 'include "fleet-role-stats"; probe_entry_limit_bytes')"
  if [ "$size" -gt "$limit_bytes" ]; then
    log "this node's summary is ${size} bytes, over the limit of ${limit_bytes} bytes for an entry; it is not published"
    return 1
  fi
  patch="$(mktemp)"
  jq --arg node "$NODE_NAME" '{data: {($node): tojson}}' <<< "$summary" > "$patch"
  kubectl patch configmap "$PROBE_CONFIGMAP" -n "$NAMESPACE" --type merge --patch-file "$patch" > /dev/null || { rm -f "$patch"; return 1; }
  rm -f "$patch"
  # Kept only once its summary is published, so a sample whose patch failed is not in the window; the file is replaced whole by a rename, so a reader never sees half of it.
  printf '%s\n' "$new_entry" > "${WINDOW_FILE}.new" && mv "${WINDOW_FILE}.new" "$WINDOW_FILE" || return 1
  kept_entry="$new_entry"
}

# One reading alone, for comparing with a reading taken by hand.
if [ "${1:-}" = check ]; then
  case "${2:-}" in
    link)
      iface="$(default_route_interface)"
      jq -nc --arg interface "$iface" --arg link "$(link_type "$iface")" '{interface: $interface, link: $link}'
      ;;
    connect) connect_ms "${3:?usage: check connect <address>}" ;;
    memory)
      # No pressure reading on a kernel without pressure stall information, as in a sample.
      psi="$(pressure_reading)"
      jq -nc --arg psi "$psi" --arg avail "$(meminfo_kb MemAvailable)" --arg total "$(meminfo_kb MemTotal)" '{psi_avg300: (if $psi == "" then null else $psi | tonumber end), mem_available_kb: ($avail | tonumber), mem_total_kb: ($total | tonumber)}'
      ;;
    etcd) curl --silent --show-error --fail --max-time "$REPORT_SECONDS" "$ETCD_METRICS_URL" | jq -Rsc -L "$MODULES" 'include "fleet-role-stats"; etcd_reading | {id, has_leader, is_learner, known_members, active_peers, quota_bytes, leader_changes, wal_fsync_p99_ms: (.wal | per_bucket | histogram_quantile(tail_percentile) * 1000), backend_commit_p99_ms: (.commit | per_bucket | histogram_quantile(tail_percentile) * 1000)}' ;;
    fsync) fsync_ms ;;
    late)
      late_ms
      echo "$held_up_ms"
      ;;
    *) echo "usage: $0 check link|connect <address>|memory|etcd|fsync|late" >&2; exit 2 ;;
  esac
  exit 0
fi

: "${NODE_NAME:?NODE_NAME is required}"
: "${NAMESPACE:?NAMESPACE is required}"
: "${ELECTION_TIMEOUT_MS:?ELECTION_TIMEOUT_MS is required}"
: "${SUPERVISOR_PORT:?SUPERVISOR_PORT is required}"
: "${ELIGIBLE_LABEL:?ELIGIBLE_LABEL is required}"
: "${LINK_LABEL:?LINK_LABEL is required}"
: "${PRESSURE_THRESHOLD:?PRESSURE_THRESHOLD is required}"
: "${AVAILABLE_FLOOR_PERCENT:?AVAILABLE_FLOOR_PERCENT is required}"
summary_config="$(jq -nc --argjson pressure_threshold "$PRESSURE_THRESHOLD" --argjson available_floor_percent "$AVAILABLE_FLOOR_PERCENT" --argjson election_timeout_ms "$ELECTION_TIMEOUT_MS" '$ARGS.named')"

# The trap only notes the signal, and the loops act on it: one that runs commands from inside a timed read can leave bash waiting for ever.
trap 'stopping=true' TERM INT

# This node's window as its data directory holds it, read once and then kept (see report).
entry_loaded=false
kept_entry=null
first=true
# The longest the process has been held up since the last sample it recorded.
stalled_ms=0
while [ "$stopping" = false ]; do
  # A sample the API would not take is not recorded, and the next period tries again: a probe on a poor path is the case the controller exists for, and a process that exited on it would be started again as a restart. "First" stays until a sample is recorded, since it is the only sign a node that is not a voter has of its k3s having restarted.
  if report "$first"; then
    first=false
    stalled_ms=0
  else
    [ "$REPORT_ONCE" != true ] || exit 1
    log "could not record a sample; trying again in ${REPORT_SECONDS}s"
  fi
  [ "$REPORT_ONCE" = true ] && exit 0
  # The wait is the watch for stalls, which ends at once when the process is asked to stop.
  measure_held_up $((REPORT_SECONDS * 1000)) "$watch_pause_ms"
  stalled_ms="$(larger "$stalled_ms" "$held_up_ms")"
done
retire
