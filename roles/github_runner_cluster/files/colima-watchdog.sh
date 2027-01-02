#!/bin/bash
# Restarts a Colima VM whose container runtime has stopped answering, and starts one that is stopped although nobody stopped it on purpose. One launchd tick runs it once (templates/colima-watchdog-launchd.plist.j2), and a tick that finds the runtime healthy only checks that the node has its service rules, its network address, the node's storage and the VM's mount of the host's directories (check_service_rules, report_missing_address, bound_storage and check_host_mount below), printing nothing unless it has something to say or do.
#
# A VZ-backed VM can stop with no crash report while its process still runs, so Colima still counts it as running: the Docker socket then never answers and the node's containers die with it. tasks/runtime_wedged.yml deals with that, but only when the playbook runs, so a VM that wedges between runs stays down. This script applies the same evidence continuously: it acts only when every one of these holds, so a loaded host, a restarting daemon and a VM that is still booting are left alone.
#
# 1. `docker info` failed on WATCHDOG_FAILURES consecutive runs (the count is kept in the state directory, and any answer resets it);
# 2. the profile's VM is stopped, or running and wedged. Which of the two is read by colima_vm.pl (beside this script) from its Lima instance files, never through `colima list`, which hangs while the VM's Lima host agent does not answer although the VM runs. It is wedged when all of these hold: a command in the guest (`limactl shell --workdir / <instance> true`, which does not enter the host's mount) fails within WATCHDOG_PROBE_TIMEOUT seconds; the VM's host agent (limactl hostagent, named by the pid file in the profile's Lima directory) has been running for more than WATCHDOG_BOOT_GRACE seconds, so a VM that was just restarted is never restarted again at once; and the Docker context the probe used points at this profile's socket, so a failing probe of another runtime never restarts this VM;
# 3. the restart log allows it: at most WATCHDOG_MAX_RESTARTS in the last hour, and the gap since the previous one is at least WATCHDOG_MIN_GAP seconds doubled for every further restart in that hour.
#
# A stop on purpose is one announced beforehand: the file stopped-until in the state directory holds the time, in seconds since the epoch, until which the profile is to be left alone, whatever its state. The role writes it before every stop it makes and removes it after the start, and a person does the same (the cluster role's README says how). It carries a time so that a run cut off between the two cannot switch the watchdog off for good. A file that gives no time does not count. A profile that a `colima start` is already bringing up is left to it, since launchd's start job runs at boot or login beside this one.
#
# A stopped VM is only started, and its Docker context is not looked at, because a stop can have removed it. Otherwise a restart is `colima stop` (then `colima stop --force` when that fails or times out) and colima-start.sh, which runs `colima start --activate=false` after ending a network bridge the stopped VM left behind, each bounded by run_bounded.pl; both scripts sit beside this one; those are the only colima calls, and they and the guest commands need the host agent where a reading does not. A restart stops every container on the host, which then come back with the VM (restart: unless-stopped). A VM that runs without the network address its profile is set to have is reported, once until it has it again, and never restarted for it: Colima starts a VM whose network bridge failed with a warning only. Every decision that is not "healthy" is one line on standard output, which launchd writes to the job's log.
#
# Settings come from the environment: WATCHDOG_PROFILE and WATCHDOG_STATE_DIR (required), COLIMA_HOME, DOCKER_CONTEXT, and the WATCHDOG_* numbers below, each with the default shown. Exit status: 0 healthy or nothing to do yet, 1 a restart was needed and refused or failed, or brought the VM up without its address, 2 misuse, a supervisor that could not run or instance files that could not be read.
set -u

: "${WATCHDOG_PROFILE:?WATCHDOG_PROFILE is required}"
: "${WATCHDOG_STATE_DIR:?WATCHDOG_STATE_DIR is required}"
FAILURES="${WATCHDOG_FAILURES:-3}"
PROBE_TIMEOUT="${WATCHDOG_PROBE_TIMEOUT:-20}"
KILL_GRACE="${WATCHDOG_KILL_GRACE:-5}"
BOOT_GRACE="${WATCHDOG_BOOT_GRACE:-600}"
CLEAN_STOP_TIMEOUT="${WATCHDOG_CLEAN_STOP_TIMEOUT:-120}"
START_TIMEOUT="${WATCHDOG_START_TIMEOUT:-900}"
MAX_RESTARTS="${WATCHDOG_MAX_RESTARTS:-3}"
MIN_GAP="${WATCHDOG_MIN_GAP:-600}"
WINDOW=3600
# The settings of the storage check, all three or none: the reserve the host keeps free (GiB), the profile's data disk and the Compose project the node's container belongs to.
STORAGE_RESERVE_GIB="${WATCHDOG_STORAGE_RESERVE_GIB:-}"
DATADISK="${WATCHDOG_DATADISK:-}"
COMPOSE_PROJECT="${WATCHDOG_COMPOSE_PROJECT:-}"
# The kubelet's own imageGCHighThresholdPercent (KUBELET_IMAGE_GC_HIGH_PERCENT in plugins/filter/cluster_colima.py), applied to what the host can back now.
KUBELET_HIGH_PERCENT=85
# The seconds one removal of unused images may take before it is killed; the next run carries on with what is left.
PRUNE_TIMEOUT="${WATCHDOG_PRUNE_TIMEOUT:-120}"
# The least seconds between two removals: the VM's trim interval, since freed blocks reach the host only at the next trim, and a host that stays over the bound for another reason must not have each image removed as soon as a job has pulled it.
PRUNE_INTERVAL="${WATCHDOG_PRUNE_INTERVAL:-300}"

here="$(cd "$(dirname "$0")" && pwd)"
bounded="$here/run_bounded.pl"
vm_reader="$here/colima_vm.pl"
failures_file="$WATCHDOG_STATE_DIR/failures"
restarts_file="$WATCHDOG_STATE_DIR/restarts"
hold_file="$WATCHDOG_STATE_DIR/stopped-until"
no_address_file="$WATCHDOG_STATE_DIR/no-address"
colima_home="${COLIMA_HOME:-$HOME/.colima}"
over_file="$WATCHDOG_STATE_DIR/storage-over"
pruned_file="$WATCHDOG_STATE_DIR/storage-pruned-at"
rules_file="$WATCHDOG_STATE_DIR/service-rules-missing"
rules_restart_file="$WATCHDOG_STATE_DIR/service-rules-restarted-at"
mount_file="$WATCHDOG_STATE_DIR/mount-failures"
unchecked_file="$WATCHDOG_STATE_DIR/mount-unchecked"
drill_file="$WATCHDOG_STATE_DIR/drill-until"
report_file="$WATCHDOG_STATE_DIR/reported"
unreported_file="$WATCHDOG_STATE_DIR/report-failed"
# The directories the mount check may read, separated by colons: small ones the role makes for it, never the home itself. It reads the first one the VM mounts (see check_host_mount).
MOUNT_PROBES="${WATCHDOG_MOUNT_PROBES:-}"
# The report on the node's own Node (report_on_node below): the Node's name, empty for no report, the annotation it goes in, and the most seconds between two reports of the same thing.
NODE_NAME="${WATCHDOG_NODE_NAME:-}"
REPORT_ANNOTATION="${WATCHDOG_REPORT_ANNOTATION:-github-runner.exadev.com/colima-watchdog}"
REPORT_INTERVAL="${WATCHDOG_REPORT_INTERVAL:-300}"
# Held in the guest while that directory is read, so that a read still blocked there is not joined by another each run.
MOUNT_LOCK=/tmp/colima-watchdog-mount.lock
# flock's exit status when the lock is held, chosen apart from ls's and ssh's.
MOUNT_LOCK_HELD=75

log() {
  printf '%s colima-watchdog[%s]: %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$WATCHDOG_PROFILE" "$*"
}

# Runs a command with a deadline (seconds) that holds whatever the command does with signals.
bounded_run() {
  local deadline="$1"
  shift
  perl "$bounded" "$deadline" "$KILL_GRACE" "$@"
}

# True when a status from bounded_run says the supervisor, not the command, failed (127 could not start, 255 misused).
supervisor_failed() {
  [ "$1" -eq 127 ] || [ "$1" -eq 255 ]
}

# The profile's VM from its instance files: one JSON line, none when the profile has no instance.
read_vm() {
  COLIMA_HOME="$colima_home" perl "$vm_reader" "$WATCHDOG_PROFILE" 2>&1
}

# True while the profile is stopped, or about to be, on purpose.
held() {
  local until
  until="$(cat "$hold_file" 2>/dev/null)"
  is_number "$until" && [ "$until" -gt "$(date +%s)" ]
}

# Exits when the profile is stopped, or about to be, on purpose. The failures counted so far say nothing of the VM that comes back.
leave_a_held_profile() {
  local until now
  [ -f "$hold_file" ] || return 0
  until="$(cat "$hold_file")"
  case "$until" in
    '' | *[!0-9]*)
      log "$hold_file does not give a time in seconds since the epoch, so it does not count as a stop on purpose"
      return 0
      ;;
  esac
  now="$(date +%s)"
  if [ "$until" -gt "$now" ]; then
    rm -f "$failures_file"
    log "docker info failed, and the profile is stopped on purpose for another $((until - now)) seconds ($hold_file); leaving the VM alone"
    exit 0
  fi
}

# Reports a running VM that has no network address although its profile is set to have one, and then returns 1. Reported once, until the VM has the address again. A reading that fails says nothing here; it is reported where the VM's state decides something.
report_missing_address() {
  local vm
  vm="$(read_vm)" || return 0
  case "$vm" in
    *'"status":"Running"'*'"address":false'*)
      if [ ! -f "$no_address_file" ]; then
        log "the VM runs without the network address its profile is set to have: its network bridge did not start ($colima_home/$WATCHDOG_PROFILE/daemon/daemon.log says why), most often because the socket_vmnet of an earlier VM still runs and holds its pid file. Nothing is restarted for it; the cluster role's README says how to recover"
        touch "$no_address_file"
      fi
      return 1
      ;;
    *) rm -f "$no_address_file" ;;
  esac
}

# A whole number of KiB read from a command, or failure.
is_number() {
  case "$1" in '' | *[!0-9]*) return 1 ;; esac
}

# The id of the running k3s container, server or agent; nothing when there is none.
node_container() {
  local service node
  for service in k3s k3s-agent; do
    node="$(bounded_run "$PROBE_TIMEOUT" docker ps -q --filter "label=com.docker.compose.project=$COMPOSE_PROJECT" --filter "label=com.docker.compose.service=$service" 2>/dev/null)"
    [ -n "$node" ] && break
  done
  printf '%s' "$node"
}

# A node can come back from a VM restart Ready but without kube-proxy's service rules, when its first sync fails and no later one repairs it: pods there then cannot reach the API or any other Service, while work keeps being scheduled onto it. The API's own Service always exists, so a nat table without one KUBE-SVC chain, on WATCHDOG_FAILURES consecutive runs, means the rules are missing, and restarting the node's container writes them afresh. A table that cannot be read says nothing. Restarts are at least WATCHDOG_MIN_GAP apart. Returns 1 when the restart failed.
check_service_rules() {
  [ -n "$COMPOSE_PROJECT" ] || return 0
  local node rules missing=0 now last=''
  node="$(node_container)"
  [ -n "$node" ] || return 0
  rules="$(bounded_run "$PROBE_TIMEOUT" docker exec "$node" iptables -t nat -S 2>/dev/null)" || return 0
  case "$rules" in
    *KUBE-SVC-*) rm -f "$rules_file"; return 0 ;;
  esac
  [ -f "$rules_file" ] && missing="$(cat "$rules_file")"
  is_number "$missing" || missing=0
  missing=$((missing + 1))
  printf '%s\n' "$missing" >"$rules_file"
  [ "$missing" -ge "$FAILURES" ] || return 0
  now="$(date +%s)"
  [ -f "$rules_restart_file" ] && last="$(cat "$rules_restart_file")"
  if is_number "$last" && [ $((now - last)) -lt "$MIN_GAP" ]; then
    return 0
  fi
  printf '%s\n' "$now" >"$rules_restart_file"
  rm -f "$rules_file"
  log "the node has had no service rules for $missing consecutive runs, so its pods cannot reach any Service; restarting its container"
  if ! bounded_run "$CLEAN_STOP_TIMEOUT" docker restart "$node" >/dev/null 2>&1; then
    log "restarting the node's container failed"
    return 1
  fi
  return 0
}

# The kubelet's GC and eviction thresholds are fixed when the node starts, from what the host could back when the cluster role last ran, so a host that fills afterwards is not bounded by them. This applies the same bound to the host as it is now, without restarting anything: the node may hold the data disk's blocks plus the host's free space less the reserve, and once it holds more than the kubelet's high threshold of that, the images no container uses are removed (the VM's trim timer returns the blocks to the host). It bounds images only, not what running pods write. Returns 1 when a figure could not be read or the removal failed.
bound_storage() {
  [ -n "$STORAGE_RESERVE_GIB" ] && [ -n "$DATADISK" ] && [ -n "$COMPOSE_PROJECT" ] || return 0
  local node allocated free used removed status count
  node="$(node_container)"
  [ -n "$node" ] || return 0
  allocated="$(du -k "$DATADISK" 2>/dev/null | awk '{print $1}')"
  free="$(df -P -k "$(dirname "$DATADISK")" 2>/dev/null | awk 'NR == 2 {print $4}')"
  used="$(bounded_run "$PROBE_TIMEOUT" docker exec "$node" df -P -k /var/lib/rancher/k3s 2>/dev/null | awk 'NR == 2 {print $3}')"
  if ! is_number "$allocated" || ! is_number "$free" || ! is_number "$used"; then
    log "the node's storage could not be read (data disk '$allocated' KiB, host free '$free' KiB, node used '$used' KiB); no image is removed"
    return 1
  fi
  if awk -v used="$used" -v allocated="$allocated" -v free="$free" -v reserve="$STORAGE_RESERVE_GIB" -v high="$KUBELET_HIGH_PERCENT" \
    'BEGIN { exit !(free >= reserve * 1048576 && used * 100 <= (allocated + free - reserve * 1048576) * high) }'; then
    rm -f "$over_file"
    return 0
  fi
  local last=''
  [ -f "$pruned_file" ] && last="$(cat "$pruned_file")"
  if is_number "$last" && [ $(($(date +%s) - last)) -lt "$PRUNE_INTERVAL" ]; then
    return 0
  fi
  date +%s >"$pruned_file"
  removed="$(bounded_run "$PRUNE_TIMEOUT" docker exec "$node" crictl rmi --prune 2>&1)"
  status=$?
  if [ "$status" -ne 0 ]; then
    log "the node holds more than the host can back, and removing its unused images exited $status: $(printf '%s' "$removed" | tail -n 1)"
    return 1
  fi
  count="$(printf '%s\n' "$removed" | grep -c '^Deleted:')"
  if [ "$count" -gt 0 ]; then
    rm -f "$over_file"
    log "the node holds $((used / 1048576)) GiB, more than the host can back now ($((free / 1048576)) GiB free, reserve $STORAGE_RESERVE_GIB GiB): removed $count unused image(s)"
  elif [ ! -f "$over_file" ]; then
    touch "$over_file"
    log "the node holds $((used / 1048576)) GiB, more than the host can back now ($((free / 1048576)) GiB free, reserve $STORAGE_RESERVE_GIB GiB), and has no unused image to remove; free space on the host"
  fi
  return 0
}

# A command in the profile's VM, bounded. Through limactl with the guest's / as the working directory: colima ssh and colima status enter the host's current directory in the guest, which is inside the mount this script has to judge.
guest() {
  local instance=colima
  [ "$WATCHDOG_PROFILE" = default ] || instance="colima-$WATCHDOG_PROFILE"
  LIMA_HOME="$colima_home/_lima" bounded_run "$PROBE_TIMEOUT" limactl shell --workdir / "$instance" "$@" </dev/null
}

# Reports, once until the mount is checked again, why it cannot be. The failures counted so far were another directory's.
mount_unchecked() {
  rm -f "$mount_file"
  [ ! -f "$unchecked_file" ] || return 0
  touch "$unchecked_file"
  log "$1"
}

# A mount of the host's directories that hangs inside the VM leaves `docker info` answering while everything that touches the mount blocks, `colima stop` included. This reads one of MOUNT_PROBES through the mount in the guest and, once that has failed on WATCHDOG_FAILURES consecutive runs, reports the host unhealthy and returns 1 until it reads again, or 2 while it cannot be checked. It only reports: it restarts nothing, since a restart of an etcd voter needs a person and the stop can hang on this fault too. A guest that cannot be entered says nothing. A mount that cannot be checked, because the job names no directory, the VM shares none of them from the host or the one it shares is missing there, is reported as that, once until it can be checked again, and never as a hang.
# The home itself is never listed or read: on macOS a listing of it can wait on a privacy-protected folder for a dialog nobody answers, and virtiofs serves a share from one queue, so the check would hang the mount it judges.
check_host_mount() {
  local vm probe status count=0
  if [ -z "$MOUNT_PROBES" ]; then
    mount_unchecked "this job names no directory to check the VM's mount of the host with, as one loaded by an earlier version of the cluster role does, so a hang of that mount would go unseen. Run the cluster role"
    return 2
  fi
  vm="$(read_vm)" || return 0
  case "$vm" in *'"status":"Running"'*) ;; *) return 0 ;; esac
  # The first of the directories that reaches the host: the mount over it, the deepest one and of two at one place the later, is a share of the host (virtiofs, 9p or Lima's sshfs) and not a mount of the guest's own. Reading the mount table touches no mount. The table writes a blank, a tab, a newline and a backslash in a path in octal, and -v reads a backslash as an escape.
  # shellcheck disable=SC2016 # $2 and the rest are awk's, not shell expansions.
  probe="$(guest awk -v "probes=${MOUNT_PROBES//\\/\\\\}" '
    { gsub(/\\040/, " ", $2); gsub(/\\011/, "\t", $2); gsub(/\\012/, "\n", $2); gsub(/\\134/, "\\", $2); point[NR] = $2 == "/" ? "" : $2; kind[NR] = $3 }
    END {
      count = split(probes, probe, ":")
      for (i = 1; i <= count; i++) {
        over = 0
        for (n = 1; n <= NR; n++) if (index(probe[i] "/", point[n] "/") == 1 && (!over || length(point[n]) >= length(point[over]))) over = n
        if (over && kind[over] ~ /^(virtiofs|9p|fuse\.sshfs)$/) { print probe[i]; exit }
      }
    }' /proc/mounts 2>/dev/null)" || return 0
  if [ -z "$probe" ]; then
    mount_unchecked "the VM does not mount any of the directories its mount of the host is checked with ($MOUNT_PROBES), so a hang of that mount would go unseen; the folders the VM shares must hold one of them"
    return 2
  fi
  if [ ! -d "$probe" ]; then
    mount_unchecked "$probe is missing on the host, so the VM's mount of the host is not checked; nothing says that the mount hangs. Run the cluster role, or make the directory again"
    return 2
  fi
  rm -f "$unchecked_file"
  local drill='' drill_until=''
  drill_until="$(cat "$drill_file" 2>/dev/null)"
  if is_number "$drill_until" && [ "$drill_until" -gt "$(date +%s)" ]; then
    # A made-up failure, to prove the alert without hanging a share: the read is skipped and counts as one that timed out, until the time (seconds since the epoch) in drill-until.
    drill='DRILL, no read was made: '
    status=124
  else
    # ls -f lists the directory itself, which a cached stat of it would not.
    guest flock -n -E "$MOUNT_LOCK_HELD" "$MOUNT_LOCK" ls -f -- "$probe" >/dev/null 2>&1
    status=$?
  fi
  # 255 is ssh's own failure, which says nothing of the mount.
  [ "$status" -ne 255 ] || return 0
  [ -f "$mount_file" ] && count="$(cat "$mount_file")"
  is_number "$count" || count=0
  if [ "$status" -eq 0 ]; then
    [ "$count" -lt "$FAILURES" ] || log "the VM's mount of the host reads again ($probe)"
    rm -f "$mount_file"
    return 0
  fi
  count=$((count + 1))
  printf '%s\n' "$count" >"$mount_file"
  [ "$count" -ge "$FAILURES" ] || return 0
  if [ "$count" -eq "$FAILURES" ]; then
    log "${drill}UNHEALTHY: $probe could not be read through the VM's mount of the host on $count consecutive runs (exit $status: 124 timed out, $MOUNT_LOCK_HELD an earlier read is still blocked), although docker info answers. nothing is restarted for it. colima stop and stop --force can hang on this; after draining the node, and for an etcd server after checking that the others keep quorum, power the VM off from inside (LIMA_HOME=$colima_home/_lima limactl shell --workdir / <instance> sudo poweroff), and the next runs start it"
  fi
  return 1
}

# Records on the node's own Node when this ran and which checks failed, for the heartbeat (scripts/heartbeat.sh) to publish to where the fleet's notifier reads it, and to notice when it stops. Through the node's container with the node's own kubelet credential, which the API lets change its own Node only and an agent has too. Written at once when what failed differs from the last report, and otherwise every WATCHDOG_REPORT_INTERVAL seconds, so a quiet node costs the API one small write in that time. Only names of checks: the heartbeat publishes them where anyone with the link can read them. A report that cannot be written is logged once and tried again on the next run; the heartbeat then sees the silence. A run that finds Docker not answering writes none, for the same reason.
report_on_node() {
  [ -n "$NODE_NAME" ] && [ -n "$COMPOSE_PROJECT" ] || return 0
  local node now last='' said='' names='' name
  node="$(node_container)"
  [ -n "$node" ] || return 0
  now="$(date +%s)"
  [ -f "$report_file" ] && { read -r last; read -r said; } <"$report_file"
  if is_number "$last" && [ "$said" = "${problems# }" ] && [ $((now - last)) -lt "$REPORT_INTERVAL" ]; then
    return 0
  fi
  for name in $problems; do
    names="$names${names:+,}\"$name\""
  done
  if bounded_run "$PROBE_TIMEOUT" docker exec "$node" kubectl --kubeconfig=/var/lib/rancher/k3s/agent/kubelet.kubeconfig annotate node "$NODE_NAME" \
    "$REPORT_ANNOTATION={\"at\":\"$(date -u +%Y-%m-%dT%H:%M:%SZ)\",\"problems\":[$names]}" --overwrite >/dev/null 2>&1; then
    printf '%s\n%s\n' "$now" "${problems# }" >"$report_file"
    rm -f "$unreported_file"
  elif [ ! -f "$unreported_file" ]; then
    touch "$unreported_file"
    log "what this run found could not be recorded on the Node $NODE_NAME, so nothing off this host hears of it; trying again on each run"
  fi
}

mkdir -p "$WATCHDOG_STATE_DIR" || exit 2
touch "$restarts_file" || exit 2

bounded_run "$PROBE_TIMEOUT" docker info --format '{{.ServerVersion}}' >/dev/null 2>&1
probe=$?
if supervisor_failed "$probe"; then
  log "run_bounded.pl could not run docker info (exit $probe); this says nothing about the VM"
  exit 2
fi
if [ "$probe" -eq 0 ]; then
  rm -f "$failures_file"
  healthy=0
  # The checks that failed, each after a blank.
  problems=''
  # A node that comes back from a stop on purpose writes its rules in its own time, and whoever stopped it waits for it.
  held || check_service_rules || problems="$problems node_restart_failed"
  bound_storage || problems="$problems storage_unreadable"
  check_host_mount
  case $? in
    0) ;;
    2) problems="$problems mount_unchecked" ;;
    *) problems="$problems mount_unreadable" ;;
  esac
  [ -z "$problems" ] || healthy=1
  # Recorded, but no failure of this job: the VM runs, and the log says it once.
  report_missing_address || problems="$problems no_address"
  report_on_node
  exit "$healthy"
fi

leave_a_held_profile

count=0
if [ -f "$failures_file" ]; then
  count="$(cat "$failures_file")"
fi
case "$count" in '' | *[!0-9]*) count=0 ;; esac
count=$((count + 1))
printf '%s\n' "$count" >"$failures_file"
if [ "$count" -lt "$FAILURES" ]; then
  log "docker info failed ($count of $FAILURES consecutive runs before acting)"
  exit 0
fi

if ! vm="$(read_vm)"; then
  log "colima_vm.pl could not read the profile's Lima instance ($vm); this says nothing about the VM"
  exit 2
fi
status="$(printf '%s\n' "$vm" | sed -n 's/.*"status":"\([^"]*\)".*/\1/p')"

case "$status" in
  Running)
    # Outside the mount (see guest), so that a hung mount never makes a working guest look wedged.
    guest true >/dev/null 2>&1
    guest=$?
    # Not supervisor_failed: 255 here is ssh failing to reach the guest, which is a guest that does not answer.
    if [ "$guest" -eq 127 ]; then
      log "run_bounded.pl could not run a command in the guest (exit $guest); this says nothing about the VM"
      exit 2
    fi
    if [ "$guest" -eq 0 ]; then
      log "docker info failed on $count consecutive runs but a command in the guest works; leaving the VM alone"
      exit 0
    fi

    instance="colima"
    [ "$WATCHDOG_PROFILE" = "default" ] || instance="colima-$WATCHDOG_PROFILE"
    pid="$(tr -d '[:space:]' <"$colima_home/_lima/$instance/ha.pid" 2>/dev/null)"
    case "$pid" in '' | *[!0-9]*) pid=0 ;; esac
    # ps prints [[days-]hours:]minutes:seconds and then the command. A dead pid, another program or an unreadable time leaves the age unknown (-1), which never counts as old.
    age=-1
    read -r etime cmdline <<EOF
$(ps -o etime= -o command= -p "$pid" 2>/dev/null)
EOF
    program="${cmdline%% *}"
    case "$cmdline" in
      *" hostagent"*) is_agent=1 ;;
      *) is_agent=0 ;;
    esac
    if [ -n "${etime:-}" ] && [ "${program##*/}" = "limactl" ] && [ "$is_agent" -eq 1 ]; then
      days=0
      clock="$etime"
      case "$etime" in *-*) days="${etime%%-*}" clock="${etime#*-}" ;; esac
      seconds=0
      valid=1
      old_ifs="$IFS"
      IFS=:
      for part in $clock; do
        case "$part" in '' | *[!0-9]*) valid=0 ;; esac
        [ "$valid" -eq 1 ] && seconds=$((seconds * 60 + 10#$part))
      done
      IFS="$old_ifs"
      case "$days" in '' | *[!0-9]*) valid=0 ;; esac
      [ "$valid" -eq 1 ] && age=$((10#$days * 86400 + seconds))
    fi
    if [ "$age" -le "$BOOT_GRACE" ]; then
      log "docker info failed on $count consecutive runs and the guest does not answer, but the VM's host agent has run for $([ "$age" -lt 0 ] && echo 'a time that could not be read' || echo "$age seconds") (not more than $BOOT_GRACE); leaving the VM alone"
      exit 0
    fi

    context="${DOCKER_CONTEXT:-$(docker context show 2>/dev/null)}"
    endpoint="$(docker context inspect --format '{{.Endpoints.docker.Host}}' "$context" 2>/dev/null)"
    if [ "$endpoint" != "unix://$colima_home/$WATCHDOG_PROFILE/docker.sock" ]; then
      log "docker info failed on $count consecutive runs, but the Docker context '$context' does not point at the socket of this profile; leaving the VM alone"
      exit 0
    fi
    report="docker info failed on $count consecutive runs, the guest does not answer and the VM's host agent has run for $age seconds"
    ;;
  Stopped)
    if bash "$here/colima-start.sh" --being-started "$WATCHDOG_PROFILE"; then
      log "docker info failed on $count consecutive runs and the profile's VM is stopped, but it is already being started; leaving it to that"
      exit 0
    fi
    report="docker info failed on $count consecutive runs and the profile's VM is stopped, with no stop on purpose recorded"
    ;;
  *)
    log "docker info failed on $count consecutive runs and the profile has no Lima instance under $colima_home; there is no VM to start"
    exit 0
    ;;
esac

# Again, since the probes above take a while and the role may have begun a stop meanwhile.
leave_a_held_profile

now="$(date +%s)"
recent=0
last=0
kept="$(mktemp "$WATCHDOG_STATE_DIR/restarts.XXXXXX")" || exit 2
while read -r stamp; do
  case "$stamp" in '' | *[!0-9]*) continue ;; esac
  if [ $((now - stamp)) -lt "$WINDOW" ]; then
    printf '%s\n' "$stamp" >>"$kept"
    recent=$((recent + 1))
    [ "$stamp" -gt "$last" ] && last="$stamp"
  fi
done <"$restarts_file"
mv "$kept" "$restarts_file"

if [ "$recent" -ge "$MAX_RESTARTS" ]; then
  log "$report; not restarting, because $recent restarts already ran in the last hour (the cap is $MAX_RESTARTS). Recover by hand: DOCKER_CONFIG=/var/empty colima stop --profile $WATCHDOG_PROFILE --force && colima start --profile $WATCHDOG_PROFILE --activate=false"
  exit 1
fi
if [ "$recent" -gt 0 ]; then
  gap=$((MIN_GAP << (recent - 1)))
  if [ $((now - last)) -lt "$gap" ]; then
    log "$report; not restarting yet, because the previous restart was $((now - last)) seconds ago and $gap are required after $recent in the last hour"
    exit 0
  fi
fi

# Recorded before the restart, so that a restart that fails still counts against the cap.
printf '%s\n' "$now" >>"$restarts_file"
rm -f "$failures_file"

if [ "$status" = Running ]; then
  log "$report; restarting: colima stop, then start"
  # colima stop removes the profile's Docker context, through the docker CLI and only when the CLI finds it, which would make `default` the user's current context when it was the current one, and the start below does not make it current again. /var/empty is a directory macOS keeps empty: with it as the CLI's configuration the stop finds no context, and the user's stays as it is, whether or not the start succeeds.
  DOCKER_CONFIG=/var/empty bounded_run "$CLEAN_STOP_TIMEOUT" colima stop --profile "$WATCHDOG_PROFILE" >/dev/null 2>&1
  stop=$?
  if supervisor_failed "$stop"; then
    log "run_bounded.pl could not run colima stop (exit $stop)"
    exit 2
  fi
  if [ "$stop" -ne 0 ]; then
    log "colima stop exited $stop; stopping without a graceful shutdown"
    DOCKER_CONFIG=/var/empty bounded_run "$CLEAN_STOP_TIMEOUT" colima stop --profile "$WATCHDOG_PROFILE" --force >/dev/null 2>&1
    forced=$?
    if [ "$forced" -eq 124 ]; then
      log "colima stop --force did not stop within $CLEAN_STOP_TIMEOUT seconds; not starting a VM that did not stop. Power it off from inside the guest"
      exit 1
    fi
  fi
else
  log "$report; starting it"
fi

bounded_run "$START_TIMEOUT" bash "$here/colima-start.sh" "$WATCHDOG_PROFILE" >/dev/null 2>&1
start=$?
if [ "$start" -ne 0 ]; then
  log "colima start exited $start; the next run decides again, within the restart cap"
  exit 1
fi
# Reported whatever was reported before, since this is another start.
rm -f "$no_address_file"
report_missing_address || exit 1
log "$([ "$status" = Running ] && echo restarted || echo started)"
exit 0
