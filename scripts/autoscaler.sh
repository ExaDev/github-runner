#!/usr/bin/env bash
# Usage-driven maxRunners autoscaler. Runs inside the `autoscaler` in-cluster Deployment (see autoscaler/loop.sh for the poll loop). Never inspects job identity or the GitHub Actions queue: it only watches real, current memory usage and pressure, and adjusts spec.maxRunners across every AutoscalingRunnerSet named in AUTOSCALER_TARGETS, pooling them against one combined memory budget rather than budgeting each separately. See docs/autoscaler.md for the full algorithm and rationale.
#
# Environment (provided by the Deployment - see roles/github_runner_arc/tasks/install_platform.yml):
# - kubectl needs no KUBECONFIG here: running as a pod with a mounted ServiceAccount token, client-go auto-detects in-cluster config.
# - AUTOSCALER_DRY_RUN: "true" computes and logs only, never patches
# - AUTOSCALER_USABLE_BUDGET_GI: an optional upper bound, in GiB, on the memory budget for every pooled target's runner pods combined; empty means none. The budget itself is worked out every poll from the nodes (see USABLE_BUDGET_MIB below), and this only lowers it
# - AUTOSCALER_NODE_MEMORY_RESERVE_MI: the memory, in MiB, kept back on each node from that budget for what runs outside its pods (default 1536)
# - AUTOSCALER_MAX_CEILING: an optional upper bound on the pooled maxRunners total; empty means none. The ceiling itself is worked out every poll from the nodes (scripts/autoscaler-ceiling.jq), and this only lowers it
# - AUTOSCALER_FLOOR: the combined floor every poll reverts the pooled total to under pressure; each Helm upgrade separately reverts its own target's maxRunners to that target's own values-file floor, which need not equal this combined figure divided evenly
# - AUTOSCALER_RAISE_CONFIRM_POLLS: consecutive polls of confirmed headroom before raising
# - AUTOSCALER_MEM_AVAILABLE_PRESSURE_PCT: MemAvailable-of-MemTotal percentage treated as real pressure, evaluated as the worst case across the nodes runner pods may use (see the kubectl top nodes block below) - no swap-pressure equivalent, see that block's own comment for why
# - AUTOSCALER_NODE_SELECTOR: a label selector (key=value) naming the nodes runner pods may be placed on, the role's node eligibility label; empty means every node. Only those nodes' memory is read, so a node that runs no runner pod, and whose metrics go missing when it drops out, never lowers the pool
# - AUTOSCALER_NODE_PRESSURE_CONFIGMAP: the ConfigMap the psi-reporter DaemonSet (scripts/psi-reporter.sh) keeps each node's own pressure stall figures in, in AUTOSCALER_STATE_NAMESPACE. Empty means no node-pressure signal, as before. With it set, a node over AUTOSCALER_IO_PRESSURE_PCT (the "full" avg10 of /proc/pressure/io, default 10) or over AUTOSCALER_CPU_PRESSURE_PCT (the "some" avg10 of /proc/pressure/cpu, default 0, which turns the cpu signal off) lowers the pooled total by one each poll, never below the running count, and a node with no report newer than three polls is not a reason to raise.
# - AUTOSCALER_TARGETS: the AutoscalingRunnerSets to pool, as whitespace-separated namespace/release tokens (one per scale-set profile with autoscale: true; see plugins/filter/arc.py's own target field, which is exactly this namespace/release form)
# - AUTOSCALER_STATE_NAMESPACE, AUTOSCALER_STATUS_CONFIGMAP: the ConfigMap this pod's own status/raise-confirm-count state lives in (shared with scripts/heartbeat.sh, which reads status.json back out to republish in the heartbeat gist)
set -euo pipefail

# The targets and the pool-specific figures have no defaults: they depend on the cluster, and the role always sets them.
TARGETS_RAW="${AUTOSCALER_TARGETS:?AUTOSCALER_TARGETS must be set}"
DRY_RUN="${AUTOSCALER_DRY_RUN:-true}"
BUDGET_BOUND_GI="${AUTOSCALER_USABLE_BUDGET_GI:-}"
case "$BUDGET_BOUND_GI" in *[!0-9]*) echo "AUTOSCALER_USABLE_BUDGET_GI must be empty or a whole number (got '$BUDGET_BOUND_GI')" >&2; exit 1 ;; esac
# A k3s node's allocatable memory reserves nothing for k3s itself, containerd or the operating system, which take about 1.5GiB on the fleet's nodes beside their pods.
NODE_MEMORY_RESERVE_MI="${AUTOSCALER_NODE_MEMORY_RESERVE_MI:-1536}"
case "$NODE_MEMORY_RESERVE_MI" in ''|*[!0-9]*) echo "AUTOSCALER_NODE_MEMORY_RESERVE_MI must be a whole number (got '$NODE_MEMORY_RESERVE_MI')" >&2; exit 1 ;; esac
CEILING_BOUND="${AUTOSCALER_MAX_CEILING:-}"
case "$CEILING_BOUND" in *[!0-9]*) echo "AUTOSCALER_MAX_CEILING must be empty or a whole number (got '$CEILING_BOUND')" >&2; exit 1 ;; esac
FLOOR="${AUTOSCALER_FLOOR:?AUTOSCALER_FLOOR must be set}"
RAISE_CONFIRM_POLLS="${AUTOSCALER_RAISE_CONFIRM_POLLS:-2}"
MEM_AVAILABLE_PRESSURE_PCT="${AUTOSCALER_MEM_AVAILABLE_PRESSURE_PCT:-15}"
NODE_SELECTOR="${AUTOSCALER_NODE_SELECTOR:-}"
NODE_PRESSURE_CONFIGMAP="${AUTOSCALER_NODE_PRESSURE_CONFIGMAP:-}"
# Linux's own reading of "full" stall for I/O: the share of the last ten seconds in which every task on the node was waiting on I/O. A node doing its work shows well under a percent; the ones that made jobs miss their timeouts showed 20 to 50. Ten is where a disk is the limit, not a moment.
IO_PRESSURE_PCT="${AUTOSCALER_IO_PRESSURE_PCT:-10}"
# Off by default: a busy node's "some" for cpu is normally high, and there is no figure here yet for where it starts to cost jobs.
CPU_PRESSURE_PCT="${AUTOSCALER_CPU_PRESSURE_PCT:-0}"
# A report older than this many polls counts as no report, since a reporter that has stopped says nothing about the node.
NODE_PRESSURE_MAX_AGE_POLLS=3
POLL_SECONDS="${AUTOSCALER_POLL_SECONDS:-45}"
STATE_NAMESPACE="${AUTOSCALER_STATE_NAMESPACE:-github-runner-platform}"
CONFIGMAP="${AUTOSCALER_STATUS_CONFIGMAP:-autoscaler-status}"
# Where each job's observed peak memory is kept, in the same ConfigMap. Entries unseen for 30 days are dropped, since a job that has not run for that long no longer informs sizing, and each record is held to JOB_RECORDS_MAX_BYTES (see there).
JOB_MEMORY_KEY="job-memory"
# The peaks the runners' own job-completed hook measured (runner-hooks/job-completed.sh), kept apart from the sampled ones above because they are keyed by the job's id, not its display name, and are exact, not a lower bound.
JOB_PEAK_KEY="job-peak"
# The ConfigMap key counting consecutive polls in which one pooled target was saturated while another held spare slots (see rebalance_one), kept apart from the raise path's own `raise-confirm-count`.
REBALANCE_CONFIRM_KEY="rebalance-confirm-count"
# The last ceiling worked out from the nodes, which a poll that cannot work it out keeps to (see measure_ceiling).
CEILING_KEY="ceiling"
# The program that works the ceiling out, beside this script both in the repository and in the image.
CEILING_PROGRAM="$(dirname "$0")/autoscaler-ceiling.jq"
# The program that works out each pooled namespace's memory usage from the metrics API, and the module both programs take quantities from, all beside this script; jq finds the module through -L.
USAGE_PROGRAM="$(dirname "$0")/autoscaler-usage.jq"
QUANTITY_MODULE="$(dirname "$0")/autoscaler-quantity.jq"
JQ_MODULES="$(dirname "$QUANTITY_MODULE")"
# Files the poll keeps between its phases, such as each target's runner pods, which can be more than one argument may hold.
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
# No pooled target is ever lowered or rebalanced below this many runners. A scale set at 0 asks for no runner, so a job queued for it waits with nothing to start it, and the cluster keeps no record of a queued job the autoscaler could see to bring it back; one slot each is the least that lets every set start a job.
MIN_MAX_PER_TARGET=1
# Kubernetes' limit on a ConfigMap's data, in bytes (MaxSecretSize in k8s.io/apimachinery, which ConfigMap validation applies).
CONFIGMAP_LIMIT_BYTES=1048576
# The most bytes each per-job record (JOB_MEMORY_KEY, JOB_PEAK_KEY) may hold, newest entries first. Every patch rewrites the whole ConfigMap in the datastore and a poll patches it several times, so the records, which inform sizing and nothing a poll decides, are each held to a thirty-second of the limit: the two together and the status stay inside an eighth of it.
JOB_RECORDS_MAX_BYTES=$(( CONFIGMAP_LIMIT_BYTES / 32 ))
JOB_MEMORY_RETENTION_SECONDS=$(( 30 * 24 * 60 * 60 ))

# Splits on whitespace: one token or several, however the Deployment env's own spacing renders.
read -ra TARGETS <<< "$TARGETS_RAW"
[ "${#TARGETS[@]}" -gt 0 ] || { echo "AUTOSCALER_TARGETS named no targets" >&2; exit 1; }
NAMESPACES=()
RELEASES=()
for target in "${TARGETS[@]}"; do
  NAMESPACES+=("${target%%/*}")
  RELEASES+=("${target#*/}")
done

# Kubernetes memory quantities as reported by `kubectl get -o jsonpath` and `kubectl top pod` use binary suffixes (Ki/Mi/Gi). Convert to whole MiB so every comparison below is plain integer arithmetic — bash has no floats, and shelling out to `bc`/`python3` for this is unnecessary weight in a tiny Alpine image.
to_mib() {
  local qty="$1"
  case "$qty" in
    *Gi) echo $(( ${qty%Gi} * 1024 )) ;;
    *Mi) echo "${qty%Mi}" ;;
    *Ki) echo $(( ${qty%Ki} / 1024 )) ;;
    *)   echo "unexpected memory quantity format: '$qty'" >&2; return 1 ;;
  esac
}

# Reads and writes go through this ConfigMap (pre-created empty by install_platform.yml, so the autoscaler's own RBAC only ever needs get/patch, never create) rather than a shared bind-mounted directory - the two containers can now land on different nodes, so there's no shared filesystem to write to.
configmap_get() {
  kubectl get configmap "$CONFIGMAP" -n "$STATE_NAMESPACE" -o jsonpath="{.data.$1}" 2>/dev/null || true
}

# The value is passed through stdin and the patch through a file, never as a command-line argument: a stored record can reach hundreds of KiB, and a single argument over the kernel's limit (128 KiB on Linux, MAX_ARG_STRLEN) fails the exec with "Argument list too long". printf is a shell builtin, so it is not subject to that limit either.
configmap_set() {
  local patch_file status=0
  patch_file="$(mktemp)" || return 1
  printf '%s' "$2" | jq -Rs --arg k "$1" '{data: {($k): .}}' > "$patch_file" \
    && kubectl patch configmap "$CONFIGMAP" -n "$STATE_NAMESPACE" --type merge --patch-file "$patch_file" || status=$?
  rm -f "$patch_file"
  return "$status"
}

# targets_json: a compact JSON array, one object per target, built from the parallel NAMESPACES/RELEASES/MAX arrays - so the status ConfigMap (and the heartbeat gist it feeds) shows each pooled target's own current maxRunners, not just the combined total.
targets_json() {
  local i out="[]"
  for ((i = 0; i < ${#TARGETS[@]}; i++)); do
    out="$(jq -c --argjson acc "$out" --arg namespace "${NAMESPACES[$i]}" --arg release "${RELEASES[$i]}" --argjson max_runners "${MAX[$i]}" --argjson current_runners "${R[$i]}" \
      '$acc + [{namespace: $namespace, release: $release, max_runners: $max_runners, current_runners: $current_runners}]' <<< null)"
  done
  echo "$out"
}

write_status() {
  local current_max_total="$1" mode="$2" headroom_mib="${3:-null}" headroom_gi="null"
  if [ "$headroom_mib" != "null" ]; then
    headroom_gi="$(awk -v m="$headroom_mib" 'BEGIN{printf "%.1f", m/1024}')"
  fi
  local status_json
  status_json="$(jq -n \
    --arg last_run "$(date -u +%Y-%m-%dT%H:%M:%SZ)" \
    --argjson current_max_runners "$current_max_total" \
    --arg headroom_gi "$headroom_gi" \
    --arg mode "$mode" \
    --argjson pod_limit_mib "$WH_MIB" \
    --argjson targets "$(targets_json)" \
    --argjson ceiling "${CEILING:-null}" \
    --argjson counted "${COUNTED:-null}" \
    --argjson ceiling_bound "${CEILING_BOUND:-null}" \
    --argjson ceiling_measured "$CEILING_FRESH" \
    --argjson ceiling_nodes "$CEILING_NODES" \
    --argjson skipped_targets "$SKIPPED_TARGETS" \
    --argjson budget_mib "${USABLE_BUDGET_MIB:-null}" \
    --argjson derived_budget_mib "${DERIVED_BUDGET_MIB:-null}" \
    --argjson budget_bound_gi "${BUDGET_BOUND_GI:-null}" \
    '{last_run: $last_run, current_max_runners: $current_max_runners, headroom_gi: ($headroom_gi | tonumber? // null), mode: $mode, pod_limit_mib: $pod_limit_mib, targets: $targets, skipped_targets: $skipped_targets, budget_mib: $budget_mib, derived_budget_mib: $derived_budget_mib, budget_bound_gi: $budget_bound_gi, ceiling: $ceiling, counted: $counted, ceiling_bound: $ceiling_bound, ceiling_measured: $ceiling_measured, ceiling_nodes: $ceiling_nodes}')"
  configmap_set "status.json" "$status_json"
}

# Patches every target whose NEW_MAX differs from its live MAX (set by the caller before calling this), skipping the rest: an unchanged target needs no API call. Updates MAX in place afterwards so targets_json (via write_status) reports what was actually applied.
apply_new_max() {
  local reason="$1" headroom_mib="${2:-null}" i total=0
  for ((i = 0; i < ${#TARGETS[@]}; i++)); do
    total=$(( total + NEW_MAX[i] ))
    [ "${NEW_MAX[$i]}" -eq "${MAX[$i]}" ] && continue
    if [ "$DRY_RUN" = "true" ]; then
      echo "DRY RUN: would patch ${TARGETS[$i]}'s maxRunners to ${NEW_MAX[$i]} (${reason})"
    else
      kubectl patch autoscalingrunnerset "${RELEASES[$i]}" -n "${NAMESPACES[$i]}" \
        --type merge -p "{\"spec\":{\"maxRunners\": ${NEW_MAX[$i]}}}"
      echo "Patched ${TARGETS[$i]}'s maxRunners to ${NEW_MAX[$i]} (${reason})"
    fi
    MAX[i]=${NEW_MAX[$i]}
  done
  write_status "$total" "$reason" "$headroom_mib"
}

# Lowers the combined total toward $1 by taking slack (a target's own MAX above the larger of its own R and MIN_MAX_PER_TARGET) from whichever pooled target currently has the most of it, one runner at a time, so the target closest to actually using its allotment keeps the most of what it has. Never takes a target below its own R, since a currently-running job must never be orphaned by its own scale set shrinking under it, nor below MIN_MAX_PER_TARGET, since a set at 0 cannot start a job queued for it; the combined result can stay above $1 when those alone already exceed it.
lower_to() {
  local combined_target=$1 i combined=0
  for ((i = 0; i < ${#TARGETS[@]}; i++)); do
    NEW_MAX[i]=${MAX[$i]}
    combined=$(( combined + NEW_MAX[i] ))
  done
  while [ "$combined" -gt "$combined_target" ]; do
    local best=-1 best_slack=0
    for ((i = 0; i < ${#TARGETS[@]}; i++)); do
      local keep=$(( R[i] > MIN_MAX_PER_TARGET ? R[i] : MIN_MAX_PER_TARGET ))
      local slack=$(( NEW_MAX[i] - keep ))
      if [ "$slack" -gt "$best_slack" ]; then
        best_slack=$slack
        best=$i
      fi
    done
    [ "$best" -ge 0 ] || break # every target is already down at its own R or MIN_MAX_PER_TARGET; lowering further would orphan a running job or leave a set unable to start one
    NEW_MAX[best]=$(( NEW_MAX[best] - 1 ))
    combined=$(( combined - 1 ))
  done
}

# Raises the combined total by exactly one runner, handed to whichever pooled target currently has the least slack (its own MAX minus its own R): the one closest to fully using what it already has, so the extra capacity goes where it is actually needed rather than to whichever target happens to be first.
raise_by_one() {
  local i best=0 best_slack=$(( MAX[0] - R[0] ))
  for ((i = 1; i < ${#TARGETS[@]}; i++)); do
    local slack=$(( MAX[i] - R[i] ))
    if [ "$slack" -lt "$best_slack" ]; then
      best_slack=$slack
      best=$i
    fi
  done
  for ((i = 0; i < ${#TARGETS[@]}; i++)); do NEW_MAX[i]=${MAX[$i]}; done
  NEW_MAX[best]=$(( NEW_MAX[best] + 1 ))
}

# Moves one slot from the pooled target with the most spare slots to a target that has used all of its own, without changing the combined total, so a pool at its ceiling is not stuck with an idle target's share while another queues. Sets NEW_MAX and returns 0 when a move applies, 1 when none does. A target counts as saturated when its running count has reached its own maxRunners; a donor must keep at least its running count and at least MIN_MAX_PER_TARGET runners after giving one up. Ties go to the first target, so a poll's choice is stable.
rebalance_one() {
  local i saturated=-1 donor=-1 donor_slack=0 slack
  for ((i = 0; i < ${#TARGETS[@]}; i++)); do
    NEW_MAX[i]=${MAX[$i]}
    if [ "$saturated" -lt 0 ] && [ "${R[$i]}" -ge "${MAX[$i]}" ]; then
      saturated=$i
    fi
  done
  [ "$saturated" -ge 0 ] || return 1
  for ((i = 0; i < ${#TARGETS[@]}; i++)); do
    [ "$i" -ne "$saturated" ] || continue
    slack=$(( MAX[i] - R[i] ))
    [ "$(( MAX[i] - 1 ))" -ge "$MIN_MAX_PER_TARGET" ] || continue
    if [ "$slack" -gt "$donor_slack" ]; then
      donor_slack=$slack
      donor=$i
    fi
  done
  [ "$donor" -ge 0 ] || return 1
  NEW_MAX[donor]=$(( MAX[donor] - 1 ))
  NEW_MAX[saturated]=$(( MAX[saturated] + 1 ))
  REBALANCE_FROM=$donor
  REBALANCE_TO=$saturated
}

# Merges {repo, workflow, job, mib} entries into the JSON object kept under a ConfigMap key, one entry per repository, workflow ref and job, holding the highest figure seen and when it was last seen. $3 is true when each merge counts as an observation (the sampled record, where one job is seen many times); the measured record is re-read from Events that stay around, so counting there would count the same job again. Entries unseen for the retention are dropped, and past JOB_RECORDS_MAX_BYTES the oldest go first: the record keeps the newest entries whose serialised object fits, counted in UTF-8 bytes as the ConfigMap stores them.
store_job_entries() {
  local key="$1" jobs="$2" count="$3" existing updated
  existing="$(configmap_get "$key")"
  [ -n "$existing" ] || existing="{}"
  updated="$(jq -c --slurpfile jobs <(printf '%s' "$jobs") --argjson count "$count" --argjson now "$(date +%s)" --argjson retention "$JOB_MEMORY_RETENTION_SECONDS" --argjson max_bytes "$JOB_RECORDS_MAX_BYTES" '
    reduce $jobs[0][] as $o (.;
      ($o.repo + "|" + $o.workflow + "|" + $o.job) as $k
      | .[$k] = ({repo: $o.repo, workflow: $o.workflow, job: $o.job, peak_mib: ([$o.mib, (.[$k].peak_mib // 0)] | max), last_seen: $now}
        + (if $count then {samples: ((.[$k].samples // 0) + 1)} else {} end)))
    | with_entries(select(.value.last_seen >= ($now - $retention)))
    # The braces (2 bytes) and, per entry, its key and value as {"k":v} serialises them less those braces, with one comma between entries.
    | to_entries | sort_by(-.value.last_seen)
    # The first entry that does not fit ends the record, so no older entry outlasts a newer one.
    | reduce .[] as $e ({bytes: 2, kept: [], full: false};
        (({($e.key): $e.value} | tojson | utf8bytelength) - 2 + (if .kept == [] then 0 else 1 end)) as $size
        | if .full then . elif .bytes + $size <= $max_bytes then .bytes += $size | .kept += [$e] else .full = true end)
    | .kept | from_entries' <<< "$existing")"
  configmap_set "$key" "$updated"
}

# Records, per job, the highest memory a runner pod running it has been seen at. This is a lower bound, not the true peak: it is sampled once per poll from the metrics server, so a spike shorter than the poll can pass unseen. It exists to show how far below a pod's request jobs actually sit, which decides whether an accurate in-pod measurement is worth building. The pod running a job is an EphemeralRunner of the same name, whose status names the job's repository, workflow and display name. $1 is a JSON array of {namespace, pod, mib} observations.
record_job_peaks() {
  local observations="$1" jobs="[]" obs namespace pod mib identity
  while IFS= read -r obs; do
    namespace="$(jq -r .namespace <<< "$obs")"
    pod="$(jq -r .pod <<< "$obs")"
    mib="$(jq -r .mib <<< "$obs")"
    identity="$(kubectl get ephemeralrunner "$pod" -n "$namespace" -o json 2>/dev/null \
      | jq -c --argjson mib "$mib" '{repo: .status.jobRepositoryName, workflow: .status.jobWorkflowRef, job: .status.jobDisplayName, mib: $mib} | select(.repo and .workflow and .job)')" || continue
    [ -n "$identity" ] && jobs="$(jq -c --argjson one "$identity" '. + [$one]' <<< "$jobs")"
  done < <(jq -c '.[]' <<< "$observations")
  [ "$jobs" != "[]" ] || return 0
  store_job_entries "$JOB_MEMORY_KEY" "$jobs" true
}

# The runners' own job-completed hook posts each job's cgroup peak as an Event in the pod's namespace (runner-hooks/job-completed.sh). The Events outlive the pod for the cluster's event TTL, so reading them each poll catches every job, and keeping the maximum per job makes re-reading one harmless and a forged low figure unable to lower a job's size. A message that is not the expected JSON is ignored.
record_measured_peaks() {
  local namespace jobs="[]" found
  for namespace in "${NAMESPACES[@]}"; do
    found="$(kubectl get events -n "$namespace" --field-selector reason=JobMemoryPeak -o json 2>/dev/null \
      | jq -c '[.items[] | (.message | fromjson?) // empty
        | select((.repo | type) == "string" and (.workflow | type) == "string" and (.job | type) == "string" and (.peak_bytes | type) == "number")
        | {repo, workflow, job, mib: (((.peak_bytes + 1048575) / 1048576) | floor)}]')" || return 1
    jobs="$(jq -c --argjson found "$found" '. + $found' <<< "$jobs")"
  done
  [ "$jobs" != "[]" ] || return 0
  store_job_entries "$JOB_PEAK_KEY" "$jobs" false
}

# Works out how many pooled runner pods the nodes can place now (scripts/autoscaler-ceiling.jq has the rule) and prints the program's result. Each pooled scale set's runner pod spec is read from its live AutoscalingRunnerSet, as its memory limit is above, so a change to the pod's request moves the ceiling with it. The nodes are the poll's one read of them (NODES_FILE, taken before the memory check), so the ceiling and the memory check agree on which nodes are Ready. The lists go through files, never arguments: every pod in the cluster is more than one argument may hold (see configmap_set). Any failed read, or a figure the program cannot use, prints why on stderr and returns non-zero. A subshell, so the files go with it whichever way it ends; errexit does not apply inside a function called as a condition, so each step checks its own status.
measure_ceiling() (
  work="$(mktemp -d)" || exit 1
  trap 'rm -rf "$work"' EXIT
  for i in "${!TARGETS[@]}"; do
    kubectl get autoscalingrunnerset "${RELEASES[$i]}" -n "${NAMESPACES[$i]}" -o json | jq -c '.spec.template.spec' >> "$work/templates" \
      || { echo "could not read ${TARGETS[$i]}'s runner pod template" >&2; exit 1; }
  done
  kubectl get pods --all-namespaces --field-selector=status.phase!=Succeeded,status.phase!=Failed -o json > "$work/pods" \
    || { echo "could not list the pods that hold requests" >&2; exit 1; }
  jq -c --slurpfile templates "$work/templates" --slurpfile nodes "$NODES_FILE" --argjson pooled "$(printf '%s\n' "${NAMESPACES[@]}" | jq -Rsc 'split("\n") | map(select(length > 0))')" \
    -L "$JQ_MODULES" -f "$CEILING_PROGRAM" "$work/pods"
)

# For a poll in which no pooled target could be read: fail_safe patches from the targets' own state, so with none of it the only honest outcome is to stop loudly (usually the API server is unreachable, so nothing could be patched anyway).
die() {
  echo "ERROR: $1" >&2
  exit 1
}

fail_safe() {
  echo "FAIL-SAFE: $1 — lowering the pooled total toward the combined floor (${FLOOR})" >&2
  configmap_set "raise-confirm-count" "0"
  lower_to "$FLOOR"
  apply_new_max "fail-safe: $1"
  exit 0
}

# ---- Gather signals ---------------------------------------------------------

declare -a R MAX
UNSCHEDULABLE_TOTAL=0
# Set once the ceiling is worked out below; write_status reports them, and a fail-safe exit before then reports no ceiling.
CEILING=""
# What the ceiling bounds, worked out once the ceiling is known (see COUNTED below); write_status reports it.
COUNTED=""
CEILING_FRESH=false
CEILING_NODES="null"

# Phase 1: every target's own running count, maxRunners and unschedulable runner pods. Each target is read on its own: one that cannot be read is left out of this poll (never patched, and named in the status), and the rest are still scaled, since one broken or half-deployed scale set stopping every poll leaves every other set wherever it last was. How a left-out target counts in the pool is set below by why it could not be read. fail_safe needs this state for every target it patches, so a poll in which no target can be read dies instead.
READ_TARGETS=()
READ_NAMESPACES=()
READ_RELEASES=()
READ_R=()
READ_MAX=()
# The runners still left in the namespaces of targets whose AutoscalingRunnerSet does not exist. They are not added to the pooled totals: once a target is left out, the ceiling counts its namespace's pods as another workload's, so they already lower it. Their memory is not in the usage, though, which is read for the pooled namespaces only, so while any remain the pool is not raised.
ABSENT_R=0
# How many targets could not be read for a reason other than their AutoscalingRunnerSet not existing.
UNREAD_TARGETS=0
SKIPPED_TARGETS="[]"
skip_target() {
  SKIPPED_TARGETS="$(jq -c --arg namespace "$1" --arg release "$2" --arg reason "$3" '. + [{namespace: $namespace, release: $release, reason: $reason}]' <<< "$SKIPPED_TARGETS")"
}
for i in "${!TARGETS[@]}"; do
  namespace=${NAMESPACES[$i]}
  release=${RELEASES[$i]}
  target=${TARGETS[$i]}

  # R: how many runner slots the target holds right now, counted from its EphemeralRunners (an EphemeralRunner is one runner pod, from creation until it finishes), not from the AutoscalingRunnerSet's status: that object's status carries only `phase` and `observedGeneration` in the ARC release this role pins (0.15), so a count read from it is always empty. A runner that has finished (`Succeeded`) or given up (`Failed`) no longer holds a slot; a `Pending` one does, because its pod already counts against the pool. The role gives every scale-set profile its own namespace, so each target namespace holds exactly this one scale set's runners. A failed read leaves the target out instead of counting zero: a guessed zero would let every rule below that depends on a running count (never lower below it, slack per target) act on a number that is not real.
  r="$(kubectl get ephemeralrunners -n "$namespace" -o json 2>/dev/null \
    | jq '[.items[] | select((.status.phase // "") != "Succeeded" and (.status.phase // "") != "Failed")] | length')" || r=""
  case "$r" in ''|*[!0-9]*)
    echo "ERROR: could not read ${target}: its ephemeral runners could not be counted ('$r'); leaving it out of this poll and not raising the pool" >&2
    UNREAD_TARGETS=$(( UNREAD_TARGETS + 1 ))
    skip_target "$namespace" "$release" "its ephemeral runners could not be counted"
    continue ;;
  esac

  # --ignore-not-found makes a scale set that does not exist an empty answer with success, so it is told apart from a failed read without parsing kubectl's error text.
  if scale_set="$(kubectl get autoscalingrunnerset "$release" -n "$namespace" --ignore-not-found -o json 2>/dev/null)"; then
    if [ -z "$scale_set" ]; then
      # No AutoscalingRunnerSet, as when a deploy has created the namespace and not yet the scale set: it asks for no runner, so it adds nothing to the pooled maxRunners. Whatever runners its namespace still holds, read above, count against the nodes in the ceiling as another workload's pods; while any remain the pool is not raised (see ABSENT_R). With none, as in a fresh deploy, nothing about it is unknown, so it holds nothing back.
      echo "WARN: ${target} has no AutoscalingRunnerSet; leaving it and its ${r} remaining runner(s) out of this poll" >&2
      ABSENT_R=$(( ABSENT_R + r ))
      skip_target "$namespace" "$release" "no AutoscalingRunnerSet"
      continue
    fi
    max="$(jq -r '.spec.maxRunners // ""' <<< "$scale_set")" || max=""
  else
    max=""
  fi
  case "$max" in ''|*[!0-9]*)
    echo "ERROR: could not read ${target}: its current spec.maxRunners was not a plain integer ('$max'); leaving it out of this poll and not raising the pool" >&2
    UNREAD_TARGETS=$(( UNREAD_TARGETS + 1 ))
    skip_target "$namespace" "$release" "its spec.maxRunners could not be read"
    continue ;;
  esac

  # Runner pods the scheduler has found no node for. The memory budget below sums every node's capacity, so it cannot see that a node is cordoned or tainted (disk pressure, for one) or that a pod's request fits no single node; a pod stuck Unschedulable is the direct evidence that the budgeted capacity is not real.
  # The list is kept for phase 2, which counts a placed runner pod with no metrics yet at its limit, under the index the target has once the left-out targets are dropped.
  n=${#READ_TARGETS[@]}
  unschedulable=""
  if kubectl get pods -n "$namespace" -l actions-ephemeral-runner=True -o json > "$WORK/runner-pods-$n" 2>/dev/null; then
    unschedulable="$(jq '[.items[] | select(any(.status.conditions[]?; .type == "PodScheduled" and .status == "False" and .reason == "Unschedulable"))] | length' "$WORK/runner-pods-$n")" || unschedulable=""
  fi
  case "$unschedulable" in ''|*[!0-9]*)
    echo "ERROR: could not read ${target}: its runner pods could not be listed ('$unschedulable'); leaving it out of this poll and not raising the pool" >&2
    UNREAD_TARGETS=$(( UNREAD_TARGETS + 1 ))
    skip_target "$namespace" "$release" "its runner pods could not be listed"
    continue ;;
  esac
  UNSCHEDULABLE_TOTAL=$(( UNSCHEDULABLE_TOTAL + unschedulable ))
  READ_TARGETS+=("$target")
  READ_NAMESPACES+=("$namespace")
  READ_RELEASES+=("$release")
  READ_R+=("$r")
  READ_MAX+=("$max")
done
[ "${#READ_TARGETS[@]}" -gt 0 ] || die "no pooled scale set could be read ($(jq -r 'map("\(.namespace)/\(.release): \(.reason)") | join("; ")' <<< "$SKIPPED_TARGETS"))"
# From here on the pool is the targets that were read: every rule below, and every patch, works on these alone.
TARGETS=("${READ_TARGETS[@]}")
NAMESPACES=("${READ_NAMESPACES[@]}")
RELEASES=("${READ_RELEASES[@]}")
R=("${READ_R[@]}")
MAX=("${READ_MAX[@]}")

# Phase 2: memory measurements. Any failure fails safe, which can now lower every target because phase 1 read them all.
USAGE_MIB=0
# Memory assumed for the runner pods that have no metrics yet, each at its own limit, and how many there are.
ASSUMED_MIB=0
UNMEASURED_PODS=0
JOB_OBSERVATIONS="[]"
WH_MIB=0 # the largest pooled target's own pod memory limit, used as the headroom threshold: raising or lowering must leave room for whichever pooled target's next pod would be the largest.
for i in "${!TARGETS[@]}"; do
  namespace=${NAMESPACES[$i]}
  release=${RELEASES[$i]}
  target=${TARGETS[$i]}

  # Wh: the pod's own hard memory limit, read from the live deployed spec, not re-parsed from values/*.yaml, so this always matches what is actually running even after a manual --set override.
  wh_raw="$(kubectl get autoscalingrunnerset "$release" -n "$namespace" \
    -o jsonpath='{.spec.template.spec.containers[0].resources.limits.memory}' 2>/dev/null)" \
    || fail_safe "could not read ${target}'s runner pod memory limit"
  [ -n "$wh_raw" ] || fail_safe "${target}'s runner pod memory limit was empty"
  wh_mib="$(to_mib "$wh_raw")" || fail_safe "could not parse ${target}'s runner pod memory limit ('$wh_raw')"
  [ "$wh_mib" -gt "$WH_MIB" ] && WH_MIB=$wh_mib

  # Actual current memory usage of running runner pods, summed: this, not a static per-pod request/limit, is the entire point of "usage-driven". Read from the metrics API's list for the namespace, not `kubectl top pod`, which fails the whole namespace when one pod has no metrics yet, as every new runner pod has none until metrics-server first samples it. The list fails only when the metrics API itself does, which fails safe; a pod missing from it is unmeasured (scripts/autoscaler-usage.jq). Requires metrics-server; k3s bundles it by default unless explicitly disabled with --disable metrics-server (this repo's docker-compose.yml only disables traefik).
  kubectl get --raw "/apis/metrics.k8s.io/v1beta1/namespaces/${namespace}/pods" > "$WORK/metrics-$i" 2>"$WORK/metrics-error" \
    || fail_safe "the metrics API failed for ${namespace} ($(tr '\n' ' ' < "$WORK/metrics-error"| sed 's/ $//'))"
  usage="$(jq -c -L "$JQ_MODULES" --slurpfile pods "$WORK/runner-pods-$i" --argjson fallback_mib "$wh_mib" -f "$USAGE_PROGRAM" "$WORK/metrics-$i")" \
    || fail_safe "could not work out the runner pods' memory usage in ${namespace}"
  USAGE_MIB=$(( USAGE_MIB + $(jq '.usage_mib' <<< "$usage") ))
  ASSUMED_MIB=$(( ASSUMED_MIB + $(jq '.assumed_mib' <<< "$usage") ))
  UNMEASURED_PODS=$(( UNMEASURED_PODS + $(jq '.unmeasured | length' <<< "$usage") ))
  JOB_OBSERVATIONS="$(jq -c --arg namespace "$namespace" --argjson usage "$usage" '. + [$usage.observations[] | {namespace: $namespace, pod, mib}]' <<< "$JOB_OBSERVATIONS")"
done

# Capacity decisions never depend on this record, so a failure to keep it is reported and the poll carries on.
record_job_peaks "$JOB_OBSERVATIONS" || echo "WARN: could not record the jobs' observed memory" >&2
record_measured_peaks || echo "WARN: could not record the jobs' measured peak memory" >&2

# Only the targets that were read: a left-out target's running pods count against the nodes in the ceiling instead (see ABSENT_R), and the algorithm below never raises while one is unreadable or still holds runners.
R_TOTAL=0
MAX_TOTAL=0
# The floor slots no runner is using: each set's slots up to MIN_MAX_PER_TARGET less its running count, never below zero. Only the floors-bound reading of the ceiling below uses it.
IDLE_FLOOR_SLOTS=0
for i in "${!TARGETS[@]}"; do
  R_TOTAL=$(( R_TOTAL + R[i] ))
  MAX_TOTAL=$(( MAX_TOTAL + MAX[i] ))
  floor_held=$(( MAX[i] < MIN_MAX_PER_TARGET ? MAX[i] : MIN_MAX_PER_TARGET ))
  [ "${R[$i]}" -ge "$floor_held" ] || IDLE_FLOOR_SLOTS=$(( IDLE_FLOOR_SLOTS + floor_held - R[i] ))
done

# Cluster-wide memory-availability pressure via `kubectl top nodes` (metrics-server), not a single node's own /proc/meminfo - the autoscaler pod is tied to no particular host, so a single-node reading would only ever reflect wherever the scheduler happened to place THIS pod, not the pool as a whole. Takes the WORST-CASE (minimum) available-memory percentage across the nodes it reads (those matching AUTOSCALER_NODE_SELECTOR, or every node when it is empty), not an average: a pool average can look healthy while the specific node a new runner pod would actually land on is not - consistent with the algorithm's own existing bias toward lowering eagerly, since lowering never disrupts in-flight jobs. No swap-pressure signal: metrics-server's API has no swap field at all (confirmed against its type, not just "probably not"), and the only alternative (the kubelet's own Summary API) needs a materially broader RBAC grant - node/proxy, effectively "reach anything a kubelet exposes" - for a signal most kubelet versions don't even surface unless the off-by-default NodeSwap feature gate is on. Real cluster-wide swap visibility needs Prometheus/node-exporter, which this fleet doesn't run and which would be genuine scope creep to add here - dropping swap detection is a deliberate, documented trade-off, not an oversight.
# Only the nodes runner pods may be placed on, when the role restricts them by label: a node they cannot use says nothing about where the next one lands, and one whose kubelet is unreachable reports no metrics, which would otherwise fail safe on every poll it is down. The same holds inside the label for a node that is not Ready: `kubectl top nodes` prints it with <unknown> figures, and it places no runner pod, which the ceiling already leaves out of its count. The poll reads every node once into NODES_FILE (the ceiling reads the same file below), and a figure counts only when its node is Ready by the one definition both share (scripts/autoscaler-node.jq); a Ready node whose figure cannot be read still fails safe.
NODES_FILE="$WORK/nodes"
kubectl get nodes -o json > "$NODES_FILE" 2>/dev/null || fail_safe "could not list the nodes"
READY_NODES="$(jq -r -L "$JQ_MODULES" 'include "autoscaler-node"; .items[] | select(is_ready) | .metadata.name' "$NODES_FILE")" || fail_safe "could not work out which nodes are Ready"

# The memory budget: on each Ready node runner pods may use (AUTOSCALER_NODE_SELECTOR, every node when empty), its allocatable memory less NODE_MEMORY_RESERVE_MI, summed, and never above the bound when one is set. It is worked out from the nodes every poll, not set by hand, because a hand-set figure stays at whatever nodes were labelled when it was set: one counting a retired and an offline node let the pool's usage grow past what the nodes now hold. A node that is cordoned or tainted still counts, because the runner pods already on it use its memory and are in the usage below; whether a new pod can be placed is the ceiling's question. A node that is not Ready counts nothing: it places no pod, and metrics-server reports none of its pods' usage either. A node whose allocatable memory is missing or is not a quantity also counts nothing and is named: a smaller budget only ever lowers the pool, and the same figure stops the ceiling being worked out, which holds raises. The figure comes from the poll's one node list, so it adds no read that can fail.
BUDGET_RESULT="$(jq -c -L "$JQ_MODULES" --arg selector "$NODE_SELECTOR" --argjson reserve_mib "$NODE_MEMORY_RESERVE_MI" '
  include "autoscaler-node"; include "autoscaler-quantity";
  ($selector | index("=")) as $at
  | [.items[] | select(is_ready)
     | select($selector == "" or (.metadata.labels // {})[$selector[:$at]] == $selector[$at + 1:])
     | {name: .metadata.name, mib: (try (.status.allocatable.memory | amount("memory") / 1048576 | floor - $reserve_mib | if . < 0 then 0 else . end) catch null)}]
  | {mib: ([.[].mib // 0] | add // 0), unreadable: [.[] | select(.mib == null) | .name]}' "$NODES_FILE")" \
  || fail_safe "could not work out the memory budget from the nodes"
DERIVED_BUDGET_MIB="$(jq '.mib' <<< "$BUDGET_RESULT")"
BUDGET_UNREADABLE_NODES="$(jq -r '.unreadable | join(", ")' <<< "$BUDGET_RESULT")"
[ -z "$BUDGET_UNREADABLE_NODES" ] || echo "WARN: counting no memory for ${BUDGET_UNREADABLE_NODES} in the budget, since its allocatable memory is missing or is not a Kubernetes quantity" >&2
USABLE_BUDGET_MIB=$DERIVED_BUDGET_MIB
if [ -n "$BUDGET_BOUND_GI" ] && [ $(( BUDGET_BOUND_GI * 1024 )) -lt "$USABLE_BUDGET_MIB" ]; then
  USABLE_BUDGET_MIB=$(( BUDGET_BOUND_GI * 1024 ))
fi
TOP_NODES_ARGS=(top nodes --no-headers)
[ -n "$NODE_SELECTOR" ] && TOP_NODES_ARGS+=(-l "$NODE_SELECTOR")
# kubectl's own error is kept for the message, since its exit status alone does not say which failure it was: "Metrics API not available" when API discovery lists no usable metrics.k8s.io version (not registered, or registered but marked unavailable), the API server's own error when the list request itself fails, and "metrics not available yet" when the list succeeds with no node in it, which is what a selector matching no node, or matching only nodes whose kubelets are down, comes to.
TOP_NODES_ERR_FILE="$(mktemp)" || fail_safe "could not create a file for kubectl top nodes' errors"
top_nodes_status=0
TOP_NODES_OUTPUT="$(kubectl "${TOP_NODES_ARGS[@]}" 2>"$TOP_NODES_ERR_FILE")" || top_nodes_status=$?
TOP_NODES_ERR="$(tr '\n' ' ' < "$TOP_NODES_ERR_FILE")"
rm -f "$TOP_NODES_ERR_FILE"
[ "$top_nodes_status" -eq 0 ] \
  || fail_safe "kubectl top nodes${NODE_SELECTOR:+ -l ${NODE_SELECTOR}} failed (${TOP_NODES_ERR% }): the metrics API is missing or unreachable, or no node${NODE_SELECTOR:+ matching the selector} reports metrics"
[ -n "$TOP_NODES_OUTPUT" ] || fail_safe "kubectl top nodes${NODE_SELECTOR:+ -l ${NODE_SELECTOR}} returned no nodes"
mem_available_pct=100
measured_nodes=0
while read -r top_node _cpu _cpu_pct _mem mem_pct; do
  case $'\n'"$READY_NODES"$'\n' in *$'\n'"$top_node"$'\n'*) ;; *) continue ;; esac
  measured_nodes=$(( measured_nodes + 1 ))
  mem_pct="${mem_pct%\%}"
  case "$mem_pct" in ''|*[!0-9]*) fail_safe "could not parse a node's own MEMORY% from kubectl top nodes ('$mem_pct')" ;; esac
  node_available_pct=$(( 100 - mem_pct ))
  [ "$node_available_pct" -lt "$mem_available_pct" ] && mem_available_pct=$node_available_pct
done <<< "$TOP_NODES_OUTPUT"
# With every listed node left out as not Ready, no figure was read and the 100 above is only its starting value, not a measurement of free memory.
[ "$measured_nodes" -gt 0 ] || fail_safe "no Ready node${NODE_SELECTOR:+ matching ${NODE_SELECTOR}} has a memory reading in kubectl top nodes"

pressure=false
if [ "$mem_available_pct" -lt "$MEM_AVAILABLE_PRESSURE_PCT" ]; then
  pressure=true
fi

# Per-node pressure from the reporters, when there are any. The eligible nodes are read from the cluster and each one's entry from the shared ConfigMap, so a node whose reporter is missing or stopped is seen as unmeasured instead of being left out.
node_pressure=false
node_pressure_reason=""
unmeasured_nodes=0
if [ -n "$NODE_PRESSURE_CONFIGMAP" ]; then
  NODES_ARGS=(get nodes -o name)
  [ -n "$NODE_SELECTOR" ] && NODES_ARGS+=(-l "$NODE_SELECTOR")
  ELIGIBLE_NODES="$(kubectl "${NODES_ARGS[@]}" 2>/dev/null)" || fail_safe "could not list the nodes runner pods may use"
  PRESSURE_DATA="$(kubectl get configmap "$NODE_PRESSURE_CONFIGMAP" -n "$STATE_NAMESPACE" -o json 2>/dev/null | jq -c '.data // {}')" \
    || fail_safe "could not read the node pressure ConfigMap ${NODE_PRESSURE_CONFIGMAP}"
  now="$(date +%s)"
  max_age=$(( NODE_PRESSURE_MAX_AGE_POLLS * POLL_SECONDS ))
  while read -r node_ref; do
    [ -n "$node_ref" ] || continue
    node="${node_ref#node/}"
    entry="$(jq -r --arg n "$node" '.[$n] // empty' <<< "$PRESSURE_DATA")"
    reported_at="$(jq -r '.at // empty' <<< "${entry:-null}" 2>/dev/null || true)"
    case "$reported_at" in ''|*[!0-9]*) unmeasured_nodes=$(( unmeasured_nodes + 1 )); continue ;; esac
    if [ $(( now - reported_at )) -gt "$max_age" ]; then
      unmeasured_nodes=$(( unmeasured_nodes + 1 ))
      continue
    fi
    io_full="$(jq -r '.io_full_avg10 // 0' <<< "$entry")"
    cpu_some="$(jq -r '.cpu_some_avg10 // 0' <<< "$entry")"
    # Percentages come as decimals ("19.41"); the comparison is awk's, not bash's integers.
    if awk -v v="$io_full" -v t="$IO_PRESSURE_PCT" 'BEGIN { exit !(v >= t) }'; then
      node_pressure=true
      node_pressure_reason="${node} io stall ${io_full}% >= ${IO_PRESSURE_PCT}%"
    elif [ "$CPU_PRESSURE_PCT" != "0" ] && awk -v v="$cpu_some" -v t="$CPU_PRESSURE_PCT" 'BEGIN { exit !(v >= t) }'; then
      node_pressure=true
      node_pressure_reason="${node} cpu stall ${cpu_some}% >= ${CPU_PRESSURE_PCT}%"
    fi
  done <<< "$ELIGIBLE_NODES"
fi

# The ceiling: how many pooled runner pods the nodes place now, never above CEILING_BOUND when one is set. When it cannot be worked out, the poll says why, keeps the last ceiling it did work out (or the bound, before there is one) for lowering and rebalancing, and does not raise the pool, since a ceiling it cannot see may have fallen.
LAST_CEILING="$(configmap_get "$CEILING_KEY")"
case "$LAST_CEILING" in *[!0-9]*) LAST_CEILING="" ;; esac
if CEILING_RESULT="$(measure_ceiling)"; then
  MEASURED_CEILING="$(jq -r '.ceiling' <<< "$CEILING_RESULT")"
  # Per node, the runners it places or why it is not counted, for the status ConfigMap.
  CEILING_NODES="$(jq -c '[.nodes[] | {name, runners}] + [.skipped[] | {name, not_counted: .reason}]' <<< "$CEILING_RESULT")"
  CEILING_FRESH=true
  if [ "$MEASURED_CEILING" != "$LAST_CEILING" ]; then
    configmap_set "$CEILING_KEY" "$MEASURED_CEILING" || echo "WARN: could not keep the ceiling worked out this poll" >&2
  fi
else
  MEASURED_CEILING="$LAST_CEILING"
  echo "ERROR: could not work out the ceiling from the nodes; ${LAST_CEILING:+keeping the last one (${LAST_CEILING}) and }not raising the pool this poll" >&2
fi
CEILING="$MEASURED_CEILING"
if [ -n "$CEILING_BOUND" ] && { [ -z "$CEILING" ] || [ "$CEILING" -gt "$CEILING_BOUND" ]; }; then
  CEILING="$CEILING_BOUND"
fi

# What the ceiling bounds. While the sets' floors fit under it, that is the pooled maxRunners: every slot, used or not, so the runner pods the pool could start at once never outnumber the ones the nodes place. When the floors alone reach the ceiling (one slot per read set, which no rule lowers, at or above it), that bound can never hold, and holding the pooled maxRunners to it locks the pool: every poll would be above the ceiling, nothing would be raised or rebalanced, and a set that has used its one slot would wait for capacity the nodes have. There the ceiling bounds the running runners plus every spare slot beyond each set's floor: an unused floor slot is the overcommit the floors already make, kept so a quiet set can always start a job, and is left out; every other slot counts. A raise is then granted only while that figure is below the ceiling, so the pool never asks for a runner pod beyond the nodes' room except through a set's own floor slot, and a burst of quiet sets starting at once that the nodes cannot place leaves pods unschedulable, which lowers the pool to its running count. At equality the floors alone fill the ceiling, and a set at its one slot has no donor to rebalance from (no rule takes a floor slot), so equality is in this reading too.
COUNTED=$MAX_TOTAL
if [ -n "$CEILING" ] && [ $(( ${#TARGETS[@]} * MIN_MAX_PER_TARGET )) -ge "$CEILING" ]; then
  COUNTED=$(( MAX_TOTAL - IDLE_FLOOR_SLOTS ))
fi

# ---- Algorithm ---------------------------------------------------------

HEADROOM_MIB=$(( USABLE_BUDGET_MIB - USAGE_MIB ))
# The headroom left if every runner pod with no metrics yet were at its limit. Lowering is decided on what is measured, so a new pod never lowers the pool by itself; raising needs this worst case to leave room too, so it never counts on memory a new pod may yet take.
WORST_HEADROOM_MIB=$(( HEADROOM_MIB - ASSUMED_MIB ))

echo "R_total=${R_TOTAL} maxRunners_total=${MAX_TOTAL} counted=${COUNTED} Wh=${WH_MIB}MiB budget=${USABLE_BUDGET_MIB}MiB derived_budget=${DERIVED_BUDGET_MIB}MiB budget_bound=${BUDGET_BOUND_GI:+${BUDGET_BOUND_GI}Gi}${BUDGET_BOUND_GI:-none} usage=${USAGE_MIB}MiB headroom=${HEADROOM_MIB}MiB mem_available=${mem_available_pct}% pressure=${pressure} node_pressure=${node_pressure} unmeasured_nodes=${unmeasured_nodes} unmeasured_pods=${UNMEASURED_PODS} assumed=${ASSUMED_MIB}MiB unschedulable=${UNSCHEDULABLE_TOTAL} ceiling=${CEILING:-none} measured_ceiling=${CEILING_FRESH} ceiling_bound=${CEILING_BOUND:-none} targets=${TARGETS[*]} skipped=$(jq -r 'map("\(.namespace)/\(.release)") | join(",") | if . == "" then "none" else . end' <<< "$SKIPPED_TARGETS")"

# The ceiling is a hard cap on what it bounds (COUNTED), so a figure above it (each profile's own static maxRunners can sum to more, every Helm upgrade restores those, and the ceiling falls when a node goes) is lowered to it even when nothing else is wrong. With no ceiling known at all there is nothing to compare with.
over_ceiling=false
[ -n "$CEILING" ] && [ "$COUNTED" -gt "$CEILING" ] && over_ceiling=true

if [ "$pressure" = "true" ] || [ "$HEADROOM_MIB" -lt "$WH_MIB" ] || [ "$UNSCHEDULABLE_TOTAL" -gt 0 ] || [ "$over_ceiling" = "true" ] || [ "$node_pressure" = "true" ]; then
  # Lower immediately, no delay or averaging — lowering never disrupts in-flight jobs (ARC only gates new claims), so there is no cost to being trigger-happy in this direction. Can drop below FLOOR (even to 0, spread across targets by lower_to) if pressure is severe enough.
  configmap_set "raise-confirm-count" "0"
  configmap_set "$REBALANCE_CONFIRM_KEY" "0"
  target_total=$FLOOR
  # Only the ceiling is exceeded: the pool is otherwise healthy, so it comes down to the ceiling, not to the floor. lower_to takes only slots above a set's running count and its floor, each of which COUNTED counts, so taking the excess brings COUNTED to the ceiling.
  if [ "$over_ceiling" = "true" ] && [ "$pressure" != "true" ] && [ "$HEADROOM_MIB" -ge "$WH_MIB" ] && [ "$UNSCHEDULABLE_TOTAL" -eq 0 ]; then
    target_total=$(( MAX_TOTAL - (COUNTED - CEILING) ))
  fi
  # Only a node's own pressure: the pool has the memory, so it steps down by one a poll, not to the floor, and stops at the running count.
  if [ "$node_pressure" = "true" ] && [ "$pressure" != "true" ] && [ "$HEADROOM_MIB" -ge "$WH_MIB" ] && [ "$UNSCHEDULABLE_TOTAL" -eq 0 ] && [ "$over_ceiling" != "true" ]; then
    target_total=$(( MAX_TOTAL - 1 ))
  fi
  [ "$pressure" = "true" ] && target_total=1
  [ "$UNSCHEDULABLE_TOTAL" -gt 0 ] && target_total=0 # clamped to R_TOTAL below: stop asking for runners no node can host, never orphan a running job
  [ "$target_total" -lt "$R_TOTAL" ] && target_total=$R_TOTAL
  if [ "$target_total" -lt "$MAX_TOTAL" ]; then
    reason="lower: headroom=${HEADROOM_MIB}MiB < Wh=${WH_MIB}MiB"
    if [ "$over_ceiling" = "true" ]; then
      reason="lower: pooled maxRunners ${MAX_TOTAL} is above the ceiling ${CEILING}"
      [ "$COUNTED" -eq "$MAX_TOTAL" ] || reason="lower: ${COUNTED} running runners and spare slots beyond each set's floor slot are above the ceiling ${CEILING}"
    fi
    [ "$node_pressure" = "true" ] && reason="lower: node pressure (${node_pressure_reason})"
    [ "$pressure" = "true" ] && reason="lower: host pressure (mem_available=${mem_available_pct}%)"
    [ "$UNSCHEDULABLE_TOTAL" -gt 0 ] && reason="lower: ${UNSCHEDULABLE_TOTAL} runner pod(s) unschedulable, so the budgeted capacity is not all schedulable"
    lower_to "$target_total"
    apply_new_max "$reason" "$HEADROOM_MIB"
  else
    write_status "$MAX_TOTAL" "steady: already at or below the safe target" "$HEADROOM_MIB"
  fi
elif [ "$UNREAD_TARGETS" -gt 0 ] || [ "$ABSENT_R" -gt 0 ]; then
  # A left-out target's running pods already count against the nodes in the ceiling, but its memory is not in the usage, and an unreadable one's maxRunners is unknown, so it may start more pods than the ceiling has yet seen. Lowering the readable sets is always safe and is done above; a raise or a rebalance could hand them room those pods take, so the pool holds until every set reads again and no missing set's runners remain.
  configmap_set "raise-confirm-count" "0"
  configmap_set "$REBALANCE_CONFIRM_KEY" "0"
  hold_reason="${UNREAD_TARGETS} pooled scale set(s) could not be read"
  [ "$UNREAD_TARGETS" -gt 0 ] || hold_reason="${ABSENT_R} runner(s) remain in the namespace of a pooled scale set that no longer exists"
  write_status "$MAX_TOTAL" "steady: ${hold_reason}, so the pool is not raised or rebalanced" "$HEADROOM_MIB"
elif [ "$WORST_HEADROOM_MIB" -ge "$WH_MIB" ] && [ "$CEILING_FRESH" = "true" ] && [ "$COUNTED" -lt "$CEILING" ] && [ "$unmeasured_nodes" -eq 0 ]; then
  configmap_set "$REBALANCE_CONFIRM_KEY" "0"
  confirm_count="$(configmap_get 'raise-confirm-count')"
  [ -n "$confirm_count" ] || confirm_count=0
  confirm_count=$(( confirm_count + 1 ))
  configmap_set "raise-confirm-count" "$confirm_count"
  if [ "$confirm_count" -ge "$RAISE_CONFIRM_POLLS" ]; then
    configmap_set "raise-confirm-count" "0"
    raise_by_one
    apply_new_max "raise: headroom=${HEADROOM_MIB}MiB confirmed for ${confirm_count} polls" "$HEADROOM_MIB"
  else
    write_status "$MAX_TOTAL" "watching: headroom confirmed for ${confirm_count}/${RAISE_CONFIRM_POLLS} polls" "$HEADROOM_MIB"
  fi
elif [ "$CEILING_FRESH" != "true" ] && [ "$HEADROOM_MIB" -ge "$WH_MIB" ] && { [ -z "$CEILING" ] || [ "$COUNTED" -lt "$CEILING" ]; }; then
  # Headroom would raise the pool, but the ceiling could not be worked out this poll, so whether the nodes place another runner is not known. Hold, as for an unmeasured node below.
  configmap_set "raise-confirm-count" "0"
  configmap_set "$REBALANCE_CONFIRM_KEY" "0"
  write_status "$MAX_TOTAL" "steady: the ceiling could not be worked out from the nodes, so the pool is not raised" "$HEADROOM_MIB"
elif [ "$WORST_HEADROOM_MIB" -lt "$WH_MIB" ] && [ "$HEADROOM_MIB" -ge "$WH_MIB" ] && [ "$COUNTED" -lt "$CEILING" ]; then
  # The measured headroom would raise the pool, but not with the runner pods that have no metrics yet at their limits. Hold until they are measured; nothing says there is pressure, so this does not lower either.
  configmap_set "raise-confirm-count" "0"
  configmap_set "$REBALANCE_CONFIRM_KEY" "0"
  write_status "$MAX_TOTAL" "steady: ${UNMEASURED_PODS} runner pod(s) have no metrics yet, and at their limits (${ASSUMED_MIB}MiB) they would leave less than a pod's room, so the pool is not raised" "$HEADROOM_MIB"
elif [ "$unmeasured_nodes" -gt 0 ] && [ "$HEADROOM_MIB" -ge "$WH_MIB" ] && [ "$COUNTED" -lt "$CEILING" ]; then
  # Headroom would raise the pool, but a node has no fresh pressure report, so whether it can take more is not known. Holding is the safe reading, and it is not lowering, since nothing says there is pressure.
  configmap_set "raise-confirm-count" "0"
  configmap_set "$REBALANCE_CONFIRM_KEY" "0"
  write_status "$MAX_TOTAL" "steady: ${unmeasured_nodes} node(s) have no fresh pressure report, so the pool is not raised" "$HEADROOM_MIB"
else
  # Here the pool is healthy and holds as many runners as it may (below the ceiling with enough headroom is the raise branch above, or a hold when the ceiling or a node is unmeasured; pressure, an unschedulable pod and a total over the ceiling are the lower branch). Slots are fixed per target, so a target that has used all of its own while another sits idle would queue for capacity the pool has. Move one slot at a time, and only once the same imbalance has been seen for as many polls as a raise needs, so a burst that ends within a poll or two moves nothing.
  configmap_set "raise-confirm-count" "0"
  if rebalance_one; then
    rebalance_count="$(configmap_get "$REBALANCE_CONFIRM_KEY")"
    case "$rebalance_count" in ''|*[!0-9]*) rebalance_count=0 ;; esac
    rebalance_count=$(( rebalance_count + 1 ))
    if [ "$rebalance_count" -ge "$RAISE_CONFIRM_POLLS" ]; then
      configmap_set "$REBALANCE_CONFIRM_KEY" "0"
      apply_new_max "rebalance: ${TARGETS[$REBALANCE_TO]} has used all ${MAX[$REBALANCE_TO]} of its runners while ${TARGETS[$REBALANCE_FROM]} runs ${R[$REBALANCE_FROM]} of ${MAX[$REBALANCE_FROM]}; moving one slot" "$HEADROOM_MIB"
    else
      configmap_set "$REBALANCE_CONFIRM_KEY" "$rebalance_count"
      write_status "$MAX_TOTAL" "steady: ${TARGETS[$REBALANCE_TO]} is saturated, imbalance confirmed for ${rebalance_count}/${RAISE_CONFIRM_POLLS} polls" "$HEADROOM_MIB"
    fi
  else
    configmap_set "$REBALANCE_CONFIRM_KEY" "0"
    write_status "$MAX_TOTAL" "steady" "$HEADROOM_MIB"
  fi
fi
