# The platform-neutral core of fleet-regrade: it steps a k3s server down through levels of reduced function when memory runs short, and back up: by hand, or by itself once memory has been calm for long enough (STEP_UP, below). Nothing here knows how a level is entered; that is the actuator's job, so the same core drives a NixOS node (modules/fleet-regrade-nix.sh) and, later, a server that runs in Docker. It has no Nix store paths and no NixOS assumptions, so it can move to another repository unchanged.
#
# THE ACTUATOR CONTRACT. The file that is concatenated after this one, or sources it, defines exactly three functions and then calls `regrade_main "$@"`:
#
# levels           prints the level names, one per line, from the most capable to the most reduced. The first is the level the node starts in and is restored to; a reboot returns to it.
#
# current_level    prints the name of the level the node is running at now, read from the system itself; "unknown" if what it read is none of them; or "unreadable", having said why on stderr, if the system could not be asked (k3s not running, or its runtime not answering, as a Docker daemon starved of memory does). A probe that may hang is bounded with `bounded`, below, so a sample never waits on it for long (the k3s actuators bound theirs by one sample interval).
#
# apply_level NAME makes the node run at NAME, by whatever means the platform has, and returns non-zero if it could not. It is called with the node's workloads already drained when stepping down, and it is the actuator's business to restart whatever has to restart.
#
# The core owns the coordination between servers too: a step starts only while the node holds a Lease and every other etcd-voting node is Ready, so two servers never step at once and a step never starts while a peer is down.
#
# The core owns the signals (memory pressure and available memory), the decision (over the limit for long enough, one step at a time, a cooldown between steps, and, when STEP_UP is automatic, calm for long enough to go back up one level), shedding and restoring workloads with kubectl, waiting for the API server, and the command line. The sustain period is the hysteresis: a reading under the limit ends a streak, so a node has to be over for the whole period, with nothing under it, before a step down, and calm for the whole period, with nothing over it, before a step up. Calm is stricter than not being over: pressure under the threshold and MemAvailable at or above the floor, both, where over needs both to be bad, so a reading between the two states ends both streaks and a node does not step down and up on the same noise. The cooldown after a step, in either direction, is longer than the pressure window, so a node that cannot hold a higher level cycles no faster than once per cooldown and sustain period.
#
# STEP_UP is optional: `automatic` lets the watcher step up one level at a time, `manual` (the default when it is unset, which is what the core did before it existed) leaves stepping up to `fleet-regrade up`. Giving up an etcd vote is not a level, and nothing here ever does it.
#
# It needs bash, awk, jq, pgrep and kubectl. Configuration comes from the environment file named by FLEET_REGRADE_ENV; the paths below default to the real system and are overridden only by tests.

FLEET_REGRADE_ENV=${FLEET_REGRADE_ENV:-/etc/fleet-regrade.env}
PSI_FILE=${PSI_FILE:-/proc/pressure/memory}
MEMINFO_FILE=${MEMINFO_FILE:-/proc/meminfo}
UPTIME_FILE=${UPTIME_FILE:-/proc/uptime}

# Where the cluster keeps its own leases, and the name that identifies this protocol among them.
LEASE_NAMESPACE=${LEASE_NAMESPACE:-kube-system}
LEASE_NAME=${LEASE_NAME:-fleet-regrade}

# The label k3s puts on the nodes that are etcd members, which are the nodes whose health a step must not stack on top of.
VOTER_LABEL=${VOTER_LABEL:-node-role.kubernetes.io/etcd=true}

# shellcheck source=/dev/null
[ -f "$FLEET_REGRADE_ENV" ] && . "$FLEET_REGRADE_ENV"

# Everything goes to stdout, which the service manager keeps as the log.
log() {
  printf '%s\n' "$*"
}

die() {
  printf '%s\n' "$*" >&2
  exit 1
}

# The 300-second average of the share of time some task was stalled on memory, in percent.
psi_avg300() {
  awk '$1 == "some" { for (i = 2; i <= NF; i++) if ($i ~ /^avg300=/) { sub(/^avg300=/, "", $i); print $i } }' "$PSI_FILE"
}

meminfo_kb() {
  awk -v key="$1:" '$1 == key { print $2 }' "$MEMINFO_FILE"
}

# Runs a command for at most $1 seconds. A command still running then is stopped with everything it started (SIGTERM, then SIGKILL after KILL_GRACE_SECONDS), "no answer within $1s" goes to stderr and the status is 124; otherwise the status is the command's own. Written in bash rather than with timeout(1) so it behaves the same in the service's Alpine image, on a native server and on a developer's Mac.
bounded() {
  local seconds=$1 pid watcher status=0 watched=0
  shift
  "$@" &
  pid=$!
  # The watcher sleeps out the bound, cancellable by SIGTERM until then. Once the bound has passed it ignores SIGTERM, stops the command's whole tree (SIGTERM, then SIGKILL after KILL_GRACE_SECONDS for whatever is left, as files/run_bounded.pl does for the role's own probes) and exits 124, so its exit status, not the timing of a kill, says the bound was reached.
  (
    trap 'kill "$sleeper" 2> /dev/null; exit 0' TERM
    sleep "$seconds" &
    sleeper=$!
    wait "$sleeper"
    trap '' TERM
    # The tree is read once, before anything is signalled: a process whose parent the SIGTERM ends is reparented out of the tree, and a second walk would miss it.
    tree="$(descendants "$pid") $pid"
    # shellcheck disable=SC2086 # One process id per word, on purpose.
    kill -TERM $tree
    sleep "$KILL_GRACE_SECONDS"
    # shellcheck disable=SC2086 # As above.
    kill -KILL $tree
    exit 124
  ) > /dev/null 2>&1 &
  watcher=$!
  wait "$pid" || status=$?
  kill "$watcher" 2> /dev/null || true
  wait "$watcher" 2> /dev/null || watched=$?
  # A command that succeeded answered, even if the bound passed as it did.
  if [ "$watched" -eq 124 ] && [ "$status" -ne 0 ]; then
    echo "no answer within ${seconds}s" >&2
    status=124
  fi
  return "$status"
}

# How long a command that bounded stopped with SIGTERM is given before SIGKILL, in seconds: files/run_bounded.pl's default grace.
KILL_GRACE_SECONDS=${KILL_GRACE_SECONDS:-5}

# The process ids below $1, deepest first. bounded walks the tree because a background job of a non-interactive shell shares the shell's process group, so the job cannot be signalled as a group of its own.
descendants() {
  local child
  for child in $(pgrep -P "$1"); do
    descendants "$child"
    echo "$child"
  done
}

uptime_seconds() {
  awk '{ print int($1) }' "$UPTIME_FILE"
}

# Succeeds when pressure is at or above the threshold and MemAvailable is below the floor, a share of MemTotal. Both are needed: pressure alone also rises on reclaim while plenty is available, and a low MemAvailable alone is normal once the page cache has filled.
is_over() {
  local pressure=$1 available_kb=$2 total_kb=$3
  awk -v p="$pressure" -v t="$PRESSURE_THRESHOLD" -v a="$available_kb" -v m="$total_kb" -v f="$AVAILABLE_FLOOR_PERCENT" \
    'BEGIN { exit !(p + 0 >= t + 0 && a * 100 < m * f) }'
}

# Succeeds when the reading is calm: pressure under the threshold and MemAvailable at or above the floor. It is not the opposite of is_over, which needs both signals to be bad: a node between the two states is neither, and a streak of either ends there.
is_calm() {
  local pressure=$1 available_kb=$2 total_kb=$3
  awk -v p="$pressure" -v t="$PRESSURE_THRESHOLD" -v a="$available_kb" -v m="$total_kb" -v f="$AVAILABLE_FLOOR_PERCENT" \
    'BEGIN { exit !(p + 0 < t + 0 && a * 100 >= m * f) }'
}

# Succeeds when the reading has held (over, to step down; calm, to step up) for the sustain period and the cooldown since the last step has passed. since and last_step are uptime seconds, empty when unset.
may_step() {
  local now=$1 since=$2 last_step=$3
  [ -n "$since" ] || return 1
  [ $((now - since)) -ge "$SUSTAIN_SECONDS" ] || return 1
  [ -z "$last_step" ] || [ $((now - last_step)) -ge "$COOLDOWN_SECONDS" ]
}

# The actuator's levels as an array, most capable first.
load_levels() {
  local level
  LEVELS=()
  while IFS= read -r level; do
    [ -z "$level" ] || LEVELS+=("$level")
  done < <(levels)
  [ "${#LEVELS[@]}" -gt 0 ] || die "The actuator reports no levels."
}

level_position() {
  local i
  for i in "${!LEVELS[@]}"; do
    if [ "${LEVELS[$i]}" = "$1" ]; then
      echo "$i"
      return 0
    fi
  done
  return 1
}

next_level_down() {
  local position
  position=$(level_position "$1") || return 1
  [ $((position + 1)) -lt "${#LEVELS[@]}" ] || return 1
  echo "${LEVELS[$((position + 1))]}"
}

next_level_up() {
  local position
  position=$(level_position "$1") || return 1
  [ "$position" -gt 0 ] || return 1
  echo "${LEVELS[$((position - 1))]}"
}

# kubectl against the cluster, as an administrator. KUBECTL may be more than one word (`k3s kubectl`). KUBE_SERVER, when set, names the API server to use instead of the one in the kubeconfig: select_api_server sets it from KUBE_SERVERS, since a node that has switched its own API server off still has to reach the cluster's.
kubectl_() {
  # shellcheck disable=SC2086 # KUBECTL is a command that may take a subcommand, so it is split on purpose.
  $KUBECTL --kubeconfig "$KUBECONFIG_PATH" ${KUBE_SERVER:+--server "$KUBE_SERVER"} "$@"
}

# How long one candidate API server is given to answer /readyz, in seconds. A serving API server answers it from memory, so one that takes longer is not one to drive a step through; the bound is what a candidate that drops packets (a host off the mesh) costs before the next is asked, instead of the connection's own retry time.
READYZ_TIMEOUT_SECONDS=5

# Succeeds when the API server $1 (a URL, or empty for the kubeconfig's own) answers /readyz.
api_ready() {
  local KUBE_SERVER=$1
  kubectl_ get --raw=/readyz --request-timeout="${READYZ_TIMEOUT_SECONDS}s" > /dev/null 2>&1
}

# Sets KUBE_SERVER to the first of KUBE_SERVERS whose /readyz answers, and fails, leaving it as it was, when none does. KUBE_SERVERS is a list of API server URLs separated by spaces, every other server and every host that may become one, by the names their certificates carry and never this node's own: the servers change at run time, so the first of the inventory may be an agent by now, and the next that serves is used. Unset or empty, the kubeconfig's own server is the only candidate. Called before every coordinated step and again whenever a step waits for the API, so each step goes through a server that is serving at the time.
select_api_server() {
  local candidate
  if [ -z "${KUBE_SERVERS:-}" ]; then
    api_ready '' || return 1
    KUBE_SERVER=''
    return 0
  fi
  for candidate in $KUBE_SERVERS; do
    if api_ready "$candidate"; then
      KUBE_SERVER=$candidate
      return 0
    fi
  done
  return 1
}

# The candidates select_api_server tries, as a refusal names them.
api_candidates_text() {
  if [ -n "${KUBE_SERVERS:-}" ]; then
    echo "$KUBE_SERVERS"
  else
    echo "the kubeconfig's own server"
  fi
}

# Taints, cordons and evicts everything but daemonsets, while the API server is still up. Both steps are idempotent, so each step down runs it again before anything is switched off. The taint is applied here and not left to the node's own configuration, which takes effect only when a node registers. --force evicts pods that no controller owns too: the node is shedding load, and a pod that blocks the drain would stop the step.
shed_workloads() {
  kubectl_ taint nodes "$NODE_NAME" "$CONTROL_PLANE_TAINT" --overwrite
  kubectl_ drain "$NODE_NAME" --ignore-daemonsets --delete-emptydir-data --force --timeout="${OPERATION_TIMEOUT_SECONDS}s"
}

restore_workloads() {
  kubectl_ taint nodes "$NODE_NAME" "${CONTROL_PLANE_TAINT%%=*}:NoSchedule-" || true
  kubectl_ uncordon "$NODE_NAME"
}

wait_for_api() {
  local deadline=$((SECONDS + OPERATION_TIMEOUT_SECONDS))
  until select_api_server; do
    [ "$SECONDS" -lt "$deadline" ] || die "No API server became ready within ${OPERATION_TIMEOUT_SECONDS}s (tried: $(api_candidates_text))."
    sleep 2
  done
}

# The time as epoch seconds, replaced by tests.
now_epoch() {
  date +%s
}

# A Lease timestamp (RFC 3339 with microseconds) for an epoch time, built by jq so that it is the same on every platform.
micro_time() {
  jq -nr --argjson t "$1" '$t | todate | sub("Z$"; ".000000Z")'
}

# The Lease as the API server stores it: held by $1, acquired at epoch $2, last renewed at epoch $3, for LEASE_DURATION_SECONDS. A fourth argument is the resourceVersion of the Lease being replaced, which makes the replacement fail if anyone else has changed it since it was read, and a fifth the annotations the Lease carries, as a JSON object (none when omitted).
build_lease() {
  local annotations=${5:-}
  jq -n --arg name "$LEASE_NAME" --arg namespace "$LEASE_NAMESPACE" --arg holder "$1" \
    --arg acquired "$(micro_time "$2")" --arg renewed "$(micro_time "$3")" \
    --argjson duration "$LEASE_DURATION_SECONDS" --arg version "${4:-}" --argjson annotations "${annotations:-null}" '
    {
      apiVersion: "coordination.k8s.io/v1",
      kind: "Lease",
      metadata: ({ name: $name, namespace: $namespace }
        + (if $version == "" then {} else { resourceVersion: $version } end)
        + (if $annotations == null then {} else { annotations: $annotations } end)),
      spec: { holderIdentity: $holder, leaseDurationSeconds: $duration, acquireTime: $acquired, renewTime: $renewed }
    }'
}

# What a Lease, given as JSON, means to node $2 at epoch time $3: free (nobody holds it), expired (a holder whose time has run out), mine (unexpired and held by $2) or held (unexpired and held by another). A Lease lasts until its renew time plus its duration, and is expired from that moment.
lease_state() {
  jq -r --arg me "$2" --argjson now "$3" '
    (.spec.holderIdentity // "") as $holder
    | (.spec.renewTime // .spec.acquireTime // null) as $renewed
    | (.spec.leaseDurationSeconds // 0) as $duration
    | if $holder == "" then "free"
      elif $renewed == null then "expired"
      elif (($renewed | sub("\\.[0-9]+Z$"; "Z") | fromdateiso8601) + $duration) <= $now then "expired"
      elif $holder == $me then "mine"
      else "held" end' <<< "$1"
}

# Takes the Lease for the holder $1 (this node by default), or fails; the annotations $2, a JSON object, are written with it (none by default). Created when there is none, replaced when it is free, expired or already the holder's, refused when another holds it, and refused when the API server cannot be asked, since a step must not start on a guess. Both writes fail if someone else got there first.
acquire_lease() {
  : "${LEASE_DURATION_SECONDS:?LEASE_DURATION_SECONDS must be set}"
  local holder=${1:-$NODE_NAME} annotations=${2:-} current now state other version
  now=$(now_epoch)
  if ! current=$(kubectl_ get lease "$LEASE_NAME" --namespace "$LEASE_NAMESPACE" --output json 2>&1); then
    case $current in
      *"(NotFound)"*)
        if build_lease "$holder" "$now" "$now" "" "$annotations" | kubectl_ create -f - > /dev/null; then
          return 0
        fi
        log "cannot step: another node created the lease first"
        return 1
        ;;
      *)
        log "cannot step: the lease cannot be read: $current"
        return 1
        ;;
    esac
  fi
  state=$(lease_state "$current" "$holder" "$now")
  if [ "$state" = held ]; then
    other=$(jq -r '.spec.holderIdentity' <<< "$current")
    log "cannot step: the lease is held by $other"
    return 1
  fi
  version=$(jq -r '.metadata.resourceVersion' <<< "$current")
  if build_lease "$holder" "$now" "$now" "$version" "$annotations" | kubectl_ replace -f - > /dev/null; then
    return 0
  fi
  log "cannot step: the lease changed while it was being taken"
  return 1
}

# Gives the Lease back, if it is still the holder's ($1, this node by default): the holder and the annotations are cleared, so the next node does not wait for it to expire. If it has meanwhile passed to another node it is left alone.
release_lease() {
  local holder=${1:-$NODE_NAME} current
  current=$(kubectl_ get lease "$LEASE_NAME" --namespace "$LEASE_NAMESPACE" --output json) || return 1
  [ "$(jq -r '.spec.holderIdentity // ""' <<< "$current")" = "$holder" ] || return 0
  jq '.spec.holderIdentity = "" | del(.metadata.annotations)' <<< "$current" | kubectl_ replace -f - > /dev/null
}

# Extends the Lease its holder $1 already has, or fails. The holder, acquire time, duration and annotations are kept and the renew time becomes now, and the replacement fails if anyone has changed the Lease since it was read, so a Lease that has passed to another holder, been released or never existed is refused and left as it was. A holder whose Lease has run out but that nobody has taken since may still renew it. Used by a holder that works for longer than one duration, such as the role controller; a step of the regrade core keeps its sized duration and never renews.
renew_lease() {
  local holder=${1:?renew_lease needs the holder} current now
  now=$(now_epoch)
  if ! current=$(kubectl_ get lease "$LEASE_NAME" --namespace "$LEASE_NAMESPACE" --output json 2>&1); then
    log "cannot renew the lease: it cannot be read: $current"
    return 1
  fi
  if [ "$(jq -r '.spec.holderIdentity // ""' <<< "$current")" != "$holder" ]; then
    log "cannot renew the lease: it is not held by $holder"
    return 1
  fi
  if jq --arg renewed "$(micro_time "$now")" '.spec.renewTime = $renewed' <<< "$current" | kubectl_ replace -f - > /dev/null; then
    return 0
  fi
  log "cannot renew the lease: it changed while it was being renewed"
  return 1
}

# Succeeds when every other etcd-voting node is Ready. A node whose state is unknown, that has no Ready condition, or that cannot be listed counts as not ready: a step never starts while a peer might be down.
peers_ready() {
  local nodes not_ready
  if ! nodes=$(kubectl_ get nodes --selector "$VOTER_LABEL" --output json); then
    log "cannot step: the etcd-voting nodes cannot be listed"
    return 1
  fi
  not_ready=$(jq -r --arg me "$NODE_NAME" '
    [ .items[] | select(.metadata.name != $me)
      | select(([.status.conditions[]? | select(.type == "Ready") | .status] | first // "Unknown") != "True")
      | .metadata.name ] | join(" ")' <<< "$nodes") || return 1
  if [ -n "$not_ready" ]; then
    log "cannot step: etcd-voting nodes not ready: $not_ready"
    return 1
  fi
}

# Runs a command only while this node may transition: an API server answers, its peers are Ready and it holds the Lease. The Lease is released afterwards whether or not the command succeeded, through an API server that answers then (the one the step started with may have gone away meanwhile), and the command's status is the result.
coordinated() {
  local status=0
  if ! select_api_server; then
    log "cannot step: no API server answers (tried: $(api_candidates_text))"
    return 1
  fi
  peers_ready || return 1
  acquire_lease || return 1
  "$@" || status=$?
  { select_api_server && release_lease; } || log "the lease could not be released; it expires on its own"
  return "$status"
}

# One step down. Workloads are drained before the level is applied, and a failed drain stops the step, so nothing that needs the API server is switched off with pods still on the node.
step_down() {
  local from=$1 to=$2 reading=$3
  log "step down $from -> $to: $reading"
  if ! shed_workloads; then
    log "drain failed, staying at $from"
    return 1
  fi
  if ! apply_level "$to"; then
    log "applying $to failed, level is now $(current_level)"
    return 1
  fi
  log "now at $to"
}

# One step up, by hand or by the watcher. Returning to the first level also lifts the taint and uncordons the node, once the API server answers.
step_up() {
  local from=$1 to=$2
  log "step up $from -> $to"
  if ! apply_level "$to"; then
    log "applying $to failed, level is now $(current_level)"
    return 1
  fi
  if [ "$to" = "${LEVELS[0]}" ]; then
    wait_for_api
    restore_workloads
  fi
  log "now at $to"
}

reading_text() {
  printf 'memory some avg300=%s%% (threshold %s%%), MemAvailable %s kB of %s kB (floor %s%%)' \
    "$1" "$PRESSURE_THRESHOLD" "$2" "$3" "$AVAILABLE_FLOOR_PERCENT"
}

# Succeeds when $1 is one of the actuator's levels: not "unknown", and not "unreadable".
is_level() {
  level_position "$1" > /dev/null
}

# One look at the signals. The streaks, the time of the last step and the level the last sample saw are kept in WATCH_ABOVE_SINCE, WATCH_CALM_SINCE, WATCH_LAST_STEP and WATCH_LEVEL, which a loop (or a test) carries from one sample to the next. A level that is not the one the last sample saw, and that this watcher did not step to, was changed by someone else (a step by hand, another watcher, a restart): the streaks end and the cooldown starts, so the watcher does not undo it on a streak that began before it.
#
# The signals come from the kernel (PSI_FILE, MEMINFO_FILE), never through the actuator, so they are read and the streaks kept on every sample, whatever the level reads as. A step needs a level, so none is taken while the level is unknown or unreadable: a blind step would drain the node and then fail to apply anything, leaving it cordoned at the first level, where nothing uncordons it. A level that cannot be read is the common case under memory starvation (a starved Docker daemon stops answering `docker exec`), so the streak it kept means the first sample that reads the level again steps at once if the sustain period has passed. WATCH_WARNED holds the kind of the episode being reported (unknown or unreadable), so each is logged once.
WATCH_ABOVE_SINCE=''
WATCH_CALM_SINCE=''
WATCH_LAST_STEP=''
WATCH_LEVEL=''
WATCH_WARNED=''
watch_sample() {
  local probe level reason next previous pressure available total now text
  # current_level prints the level as its last line; anything before it is its stderr, the reason a level is unreadable.
  probe=$(current_level 2>&1)
  level=${probe##*$'\n'}
  reason=''
  [ "$probe" = "$level" ] || reason=${probe%$'\n'*}
  pressure=$(psi_avg300)
  available=$(meminfo_kb MemAvailable)
  total=$(meminfo_kb MemTotal)
  now=$(uptime_seconds)
  text=$(reading_text "$pressure" "$available" "$total")
  if [ "$level" = unreadable ]; then
    [ "$WATCH_WARNED" = unreadable ] || log "cannot read the level: ${reason:-the actuator gave no reason}; sampling on, and not stepping until the level reads again"
    WATCH_WARNED=unreadable
  elif ! is_level "$level"; then
    [ "$WATCH_WARNED" = unknown ] || log "the running system is not one of the levels; not stepping"
    WATCH_WARNED=unknown
  else
    WATCH_WARNED=''
    if [ -n "$WATCH_LEVEL" ] && [ "$level" != "$WATCH_LEVEL" ]; then
      log "level $level: changed from $WATCH_LEVEL by something other than this watcher; waiting out the cooldown"
      WATCH_ABOVE_SINCE=''
      WATCH_CALM_SINCE=''
      WATCH_LAST_STEP=$now
    fi
    WATCH_LEVEL=$level
  fi
  if is_over "$pressure" "$available" "$total"; then
    if [ -z "$WATCH_ABOVE_SINCE" ]; then
      WATCH_ABOVE_SINCE=$now
      log "level $level: over the limit: $text"
    fi
  elif [ -n "$WATCH_ABOVE_SINCE" ]; then
    WATCH_ABOVE_SINCE=''
    log "level $level: back under the limit: $text"
  fi
  if is_calm "$pressure" "$available" "$total"; then
    if [ -z "$WATCH_CALM_SINCE" ]; then
      WATCH_CALM_SINCE=$now
      if [ "${STEP_UP:-manual}" = automatic ] && next_level_up "$level" > /dev/null; then
        log "level $level: calm: $text"
      fi
    fi
  else
    WATCH_CALM_SINCE=''
  fi
  is_level "$level" || return 0
  if next=$(next_level_down "$level") && may_step "$now" "$WATCH_ABOVE_SINCE" "$WATCH_LAST_STEP"; then
    coordinated step_down "$level" "$next" "$text" || true
    WATCH_LAST_STEP=$(uptime_seconds)
    WATCH_LEVEL=$(current_level 2> /dev/null)
    is_level "$WATCH_LEVEL" || WATCH_LEVEL=''
    WATCH_ABOVE_SINCE=''
    WATCH_CALM_SINCE=''
  elif [ "${STEP_UP:-manual}" = automatic ] && previous=$(next_level_up "$level") && may_step "$now" "$WATCH_CALM_SINCE" "$WATCH_LAST_STEP"; then
    coordinated step_up "$level" "$previous" || true
    WATCH_LAST_STEP=$(uptime_seconds)
    WATCH_LEVEL=$(current_level 2> /dev/null)
    is_level "$WATCH_LEVEL" || WATCH_LEVEL=''
    WATCH_CALM_SINCE=''
  fi
}

cmd_watch() {
  load_levels
  while true; do
    sleep "$SAMPLE_SECONDS"
    watch_sample
  done
}

cmd_status() {
  load_levels
  log "level: $(current_level) (of: ${LEVELS[*]})"
  log "$(reading_text "$(psi_avg300)" "$(meminfo_kb MemAvailable)" "$(meminfo_kb MemTotal)")"
  log "sample ${SAMPLE_SECONDS}s, sustained for ${SUSTAIN_SECONDS}s, cooldown ${COOLDOWN_SECONDS}s, step up ${STEP_UP:-manual}"
}

# One step down by hand, for trying a level without waiting for pressure.
cmd_down() {
  local level next
  load_levels
  level=$(current_level)
  is_level "$level" || die "The running system is not at one of the levels (it reads as $level)."
  next=$(next_level_down "$level") || die "Already at $level, the most reduced level."
  coordinated step_down "$level" "$next" "by hand"
}

# One step up by hand.
cmd_up() {
  local level next
  load_levels
  level=$(current_level)
  is_level "$level" || die "The running system is not at one of the levels (it reads as $level)."
  next=$(next_level_up "$level") || die "Already at $level, the first level."
  coordinated step_up "$level" "$next"
}

regrade_main() {
  case ${1:-} in
    watch) cmd_watch ;;
    status) cmd_status ;;
    up) cmd_up ;;
    down) cmd_down ;;
    *) die "Usage: fleet-regrade watch|status|up|down" ;;
  esac
}
