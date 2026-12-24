#!/usr/bin/env bash
# Records runner pods killed for running out of memory, in a ConfigMap that outlives them: ARC deletes a failed runner pod within seconds and GitHub reports only a lost runner. Runs beside the heartbeat in its Deployment, over every scale set's runner pods, pooled or not, and watches rather than polls, since a pod deleted between two polls would never be seen. Recorded: a container terminated with reason OOMKilled (the runner container, a sidecar, or one that has since restarted) and a pod the kubelet evicted for node memory. The heartbeat publishes the figures (scripts/heartbeat.sh) and scripts/fleet-alert.sh announces them.
#
# Not caught: a pod deleted while the watch is reconnecting or this pod is down, a node that dies before its kubelet posts the status, and a process the kernel kills inside a nested container (Docker in the runner's sidecar) without ending a container of the pod.
#
# The repository and job are on the EphemeralRunner, which ARC deletes as soon as the pod of a runner with a job fails, so they are kept from a watch on the runners while the job runs.
#
# Environment:
# - OOM_WATCH_NAMESPACE: namespace of the record ConfigMap (default github-runner-platform)
# - OOM_WATCH_CONFIGMAP: its name; it must exist, and holds a JSON array in data.records (default oom-kills)
# - OOM_WATCH_MAX_RECORDS: the newest entries kept (default 100, which keeps the ConfigMap far below its 1 MiB limit)
# - OOM_WATCH_TIMEOUT_SECONDS: how long one watch runs before it is reopened and relists, so a connection that has silently died cannot stay unnoticed (default 300)
# - OOM_WATCH_RETRY_SECONDS: how long before a failed write is tried again (default 30)
# - OOM_WATCH_ONCE: true runs each watch once, then exits, non-zero if a kill could not be recorded (for tests)
set -euo pipefail

namespace="${OOM_WATCH_NAMESPACE:-github-runner-platform}"
configmap="${OOM_WATCH_CONFIGMAP:-oom-kills}"
max_records="${OOM_WATCH_MAX_RECORDS:-100}"
timeout_seconds="${OOM_WATCH_TIMEOUT_SECONDS:-300}"
retry_seconds="${OOM_WATCH_RETRY_SECONDS:-30}"
once="${OOM_WATCH_ONCE:-false}"

work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
# The script is its container's first process, which ignores a signal it does not trap.
trap 'exit 0' TERM INT
mkdir "$work/runners"
: > "$work/pending"

# Each watch event becomes one short line, so the two watches can share a pipe without their output interleaving.
# shellcheck disable=SC2016 # a jq program
RUNNER_LINES='select(.type == "ADDED" or .type == "MODIFIED") | .object
  | select(.status.jobRepositoryName)
  | {kind: "runner", id: "\(.metadata.namespace)_\(.metadata.name)",
     identity: {repository: .status.jobRepositoryName, workflow: .status.jobWorkflowRef, job: .status.jobDisplayName, run_id: .status.workflowRunId}}'

# shellcheck disable=SC2016 # a jq program
KILL_LINES='select(.type == "ADDED" or .type == "MODIFIED" or .type == "DELETED") | .object
  | . as $pod
  | (reduce (.spec.initContainers[]?, .spec.containers[]?) as $c ({}; .[$c.name] = $c.resources.limits.memory)) as $limits
  | {kind: "kill", pod: .metadata.name, namespace: .metadata.namespace, scale_set: "\(.metadata.namespace)/\(.metadata.labels["actions.github.com/scale-set-name"])"} as $base
  | (
      ((.status.initContainerStatuses[]?, .status.containerStatuses[]?)
        | . as $s | (.state.terminated, .lastState.terminated)
        | select(.reason? == "OOMKilled")
        | $base + {key: "\($pod.metadata.uid)/\($s.name)/\(.finishedAt)", at: .finishedAt, cause: "OOMKilled", container: $s.name, limit: $limits[$s.name], exit_code: .exitCode}),
      (select(.status.reason == "Evicted" and ((.status.message // "") | test("resource: memory")))
        | $base + {key: "\($pod.metadata.uid)/Evicted", at: (first(.status.conditions[]? | select(.type == "DisruptionTarget") | .lastTransitionTime) // (now | todate)), cause: "Evicted", container: null, limit: $limits.runner, exit_code: null})
    )'

# Usage: watch RESOURCE FILTER [kubectl args...]. One watch, which starts by listing what exists.
watch() {
  local resource="$1" filter="$2"
  shift 2
  # Bounded by timeout, not --request-timeout: given that flag kubectl no longer takes its in-cluster credentials and dials localhost.
  timeout "$timeout_seconds" kubectl get "$resource" -A "$@" --watch --output-watch-events -o json \
    | jq --unbuffered -c "$filter"
}

watch_runners() { watch ephemeralrunners.actions.github.com "$RUNNER_LINES"; }
watch_pods() { watch pods "$KILL_LINES" -l actions-ephemeral-runner=True; }

forever() {
  while true; do
    "$1" || true
    sleep 1
  done
}

events() {
  if [ "$once" = true ]; then
    watch_runners || true
    watch_pods || true
  else
    forever watch_runners &
    forever watch_pods &
    wait
  fi
}

# Takes one line from a watch: keeps a runner's job, or queues a kill, with its job, to be recorded.
take() {
  local line="$1" kind id identity
  kind="$(jq -r .kind <<< "$line")"
  if [ "$kind" = runner ]; then
    id="$(jq -r .id <<< "$line")"
    jq -c .identity <<< "$line" > "$work/runners/$id"
    return
  fi
  id="$(jq -r '"\(.namespace)_\(.pod)"' <<< "$line")"
  if [ -s "$work/runners/$id" ]; then
    identity="$(cat "$work/runners/$id")"
  else
    identity="$(kubectl get ephemeralrunners.actions.github.com "$(jq -r .pod <<< "$line")" -n "$(jq -r .namespace <<< "$line")" -o json 2>/dev/null \
      | jq -c '{repository: .status.jobRepositoryName, workflow: .status.jobWorkflowRef, job: .status.jobDisplayName, run_id: .status.workflowRunId}')" || identity=""
  fi
  jq -c --argjson identity "${identity:-null}" 'del(.kind) + {repository: null, workflow: null, job: null, run_id: null} + ($identity // {})' <<< "$line" >> "$work/pending"
}

# Merges the queued kills into the ConfigMap. They stay queued until a write succeeds.
flush() {
  [ -s "$work/pending" ] || return 0
  kubectl get configmap "$configmap" -n "$namespace" -o jsonpath='{.data.records}' > "$work/stored" || return 1
  # Slurped, so that an emptied record reads as no entries rather than as no input, which would drop the queued kills unsaid.
  jq -sc --slurpfile new "$work/pending" --argjson max "$max_records" \
    '(.[0] // []) as $old | ($old + $new | unique_by(.key) | sort_by(.at) | .[-$max:]) as $merged
     | {records: $merged, added: [$merged[] | select(.key as $k | $old | all(.key != $k))]}' "$work/stored" > "$work/merged" || return 1
  if [ "$(jq '.added | length' "$work/merged")" -gt 0 ]; then
    jq '{data: {records: (.records | tojson)}}' "$work/merged" > "$work/patch"
    # From a file: the record is larger than one command argument may be.
    kubectl patch configmap "$configmap" -n "$namespace" --type merge --patch-file "$work/patch" >/dev/null || return 1
    jq -r '.added[] | "oom-watch: \(.cause) \(.namespace)/\(.pod)\(if .container then " container \(.container)" else "" end) at \(.at), memory limit \(.limit // "none")"' "$work/merged"
  fi
  : > "$work/pending"
}

try_flush() {
  flush || echo "oom-watch: could not record $(wc -l < "$work/pending" | tr -d ' ') kill(s) in configmap ${namespace}/${configmap}; will retry" >&2
}

consume() {
  local line status pruned=0
  while true; do
    status=0
    if [ "$once" = true ]; then
      IFS= read -r line || status=1
    else
      # A status above 128 is read's timeout, which gives an idle stream its chance to retry a write.
      IFS= read -r -t "$retry_seconds" line || status=$?
    fi
    if [ "$status" -eq 0 ]; then
      take "$line"
      try_flush
    elif [ "$status" -gt 128 ]; then
      try_flush
    else
      break
    fi
    # Every live runner is listed again at each reconnect, so a job not seen for three watches belongs to a runner long gone.
    if [ $((SECONDS - pruned)) -ge "$timeout_seconds" ]; then
      pruned=$SECONDS
      find "$work/runners" -type f -mmin "+$((timeout_seconds * 3 / 60))" -delete
    fi
  done
  [ "$once" = true ] || return 1
  for _ in 1 2 3; do
    [ -s "$work/pending" ] || return 0
    sleep "$retry_seconds"
    try_flush
  done
  [ ! -s "$work/pending" ]
}

# Two jobs joined by a named pipe, not a pipeline: bash waits for the whole of a pipeline, and puts a trap off until a foreground one ends. So the script ends as soon as it is told to, and ends with consume, for the container to restart, rather than the watches running on with nothing taking their lines.
mkfifo "$work/lines"
events > "$work/lines" &
consume < "$work/lines" &
wait "$!"
