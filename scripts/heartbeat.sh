#!/usr/bin/env bash
# Runs inside the `heartbeat` in-cluster Deployment (see heartbeat/loop.sh for the ~3-min loop). Checks the k3s cluster and ARC controller are healthy and, if so, refreshes a single secret gist with a unix timestamp ("healthy until"). A consumer such as a runner fallback action reads that gist to decide between self-hosted and GitHub-hosted runners.
#
# Environment (provided by the Deployment - see roles/github_runner_arc/tasks/install_platform.yml):
# - kubectl needs no KUBECONFIG here: running as a pod with a mounted ServiceAccount token, client-go auto-detects in-cluster config.
# - HEARTBEAT_GH_TOKEN: a GitHub PAT with `gist` scope (write the gist), from a Secret
# - HEARTBEAT_GIST_ID: the secret gist id to refresh
# - HEARTBEAT_EXPECTED_SCALE_SETS: whitespace-separated namespace/release tokens, one per scale set the fleet is configured to run; each must exist and have a running listener or the fleet is not vouched for
# - HEARTBEAT_JOB_PEAK_SUMMARY_GIST_FILE: the gist file the distribution of measured job peak memory is written to (default job-peak-summary.json)
# - HEALTH_GIST_FILE: the gist file the health reason (healthy, why not, nodes under pressure) is written to every tick (default fleet-health.json)
# - HEARTBEAT_STATE_NAMESPACE: namespace holding the autoscaler's own status ConfigMap (see scripts/autoscaler.sh)
# - AUTOSCALER_STATUS_CONFIGMAP: name of that ConfigMap
# - FLEET_ROLE_STATUS_CONFIGMAP: name of the ConfigMap, in the state namespace, the role controller (scripts/fleet-role.sh) publishes its status to; empty (the default) when there is no role controller, and nothing is republished
# - FLEET_ROLE_STATUS_GIST_FILE: the gist file that status is republished to (default fleet-role-status.json)
# - HEARTBEAT_OOM_CONFIGMAP: name of the ConfigMap, in the state namespace, holding the runner pods killed for running out of memory (scripts/oom-watch.sh; default oom-kills)
# - HEARTBEAT_SCHEDULED_JOBS: whitespace-separated label=namespace/name=seconds tokens, one per CronJob whose last success is published and how old it may be (default: none)
# - HEARTBEAT_REGRADE_LEVEL_LABEL: the label memory-pressure regrading puts on a server it has stepped down, with the level as its value (default github-runner.exadev.com/regrade-level, the cluster role's github_runner_cluster_regrade_level_label)
# - HEARTBEAT_WATCHDOG_ANNOTATION: the node annotation a Mac's Colima watchdog records its last run in (default github-runner.exadev.com/colima-watchdog, the cluster role's github_runner_cluster_runtime_watchdog_annotation)
# - HEARTBEAT_WATCHDOG_SILENT_AFTER_SECONDS: how old that record may be before the watchdog counts as silent (default 900, three of the watchdog's own intervals)
# - HEARTBEAT_DEPLOYED_STATE_CONFIGMAP: name of the ConfigMap, in the state namespace, holding the collection version the ARC role last applied (default deployed-state)
# - HEARTBEAT_DEPLOYED_VERSION_ANNOTATION: the node annotation holding the collection version the cluster role last applied on that node's host
# - HEARTBEAT_CONTROLLER_NAMESPACE: namespace of the ARC controller's Deployment, when it is not the default actions-runner-controller
# - HEARTBEAT_UNSCHEDULABLE_AFTER_SECONDS: how long a runner pod may stay unschedulable before the heartbeat stops refreshing (default: one heartbeat interval)
# - HEARTBEAT_LISTENER_SETTLE_SECONDS: how long a scale set's listener must have been running before the scale set is vouched for (default: one heartbeat interval)
set -euo pipefail

HEARTBEAT_GH_TOKEN="${HEARTBEAT_GH_TOKEN:?HEARTBEAT_GH_TOKEN must be set (a PAT with gist scope)}"
HEARTBEAT_GIST_ID="${HEARTBEAT_GIST_ID:?HEARTBEAT_GIST_ID must be set}"
GIST_FILE="${GIST_FILE:-arc-healthy-until}"
HEALTH_GIST_FILE="${HEALTH_GIST_FILE:-fleet-health.json}"
JOB_PEAK_SUMMARY_GIST_FILE="${HEARTBEAT_JOB_PEAK_SUMMARY_GIST_FILE:-job-peak-summary.json}"
HEARTBEAT_EXPECTED_SCALE_SETS="${HEARTBEAT_EXPECTED_SCALE_SETS:-}"
HEARTBEAT_STATE_NAMESPACE="${HEARTBEAT_STATE_NAMESPACE:-github-runner-platform}"
AUTOSCALER_STATUS_CONFIGMAP="${AUTOSCALER_STATUS_CONFIGMAP:-autoscaler-status}"
AUTOSCALER_STATUS_GIST_FILE="${AUTOSCALER_STATUS_GIST_FILE:-autoscaler-status.json}"
FLEET_ROLE_STATUS_CONFIGMAP="${FLEET_ROLE_STATUS_CONFIGMAP:-}"
FLEET_ROLE_STATUS_GIST_FILE="${FLEET_ROLE_STATUS_GIST_FILE:-fleet-role-status.json}"
DEPLOYED_STATE_CONFIGMAP="${HEARTBEAT_DEPLOYED_STATE_CONFIGMAP:-deployed-state}"
DEPLOYED_VERSION_ANNOTATION="${HEARTBEAT_DEPLOYED_VERSION_ANNOTATION:-github-runner.exadev.com/deployed-version}"
OOM_CONFIGMAP="${HEARTBEAT_OOM_CONFIGMAP:-oom-kills}"
SCHEDULED_JOBS="${HEARTBEAT_SCHEDULED_JOBS:-}"
WATCHDOG_ANNOTATION="${HEARTBEAT_WATCHDOG_ANNOTATION:-github-runner.exadev.com/colima-watchdog}"
WATCHDOG_SILENT_AFTER_SECONDS="${HEARTBEAT_WATCHDOG_SILENT_AFTER_SECONDS:-900}"
REGRADE_LEVEL_LABEL="${HEARTBEAT_REGRADE_LEVEL_LABEL:-github-runner.exadev.com/regrade-level}"
# How far in the future to set the timestamp: comfortably longer than the loop interval, so a single missed/slow tick doesn't look like an outage, but short enough that a real outage is detected promptly.
HEARTBEAT_WINDOW_SECONDS="${HEARTBEAT_WINDOW_SECONDS:-600}"
HEARTBEAT_CONTROLLER_NAMESPACE="${HEARTBEAT_CONTROLLER_NAMESPACE:-actions-runner-controller}"
# How long a runner pod may sit unschedulable before the fleet counts as unable to take work: one heartbeat interval (the loop's own, see heartbeat/loop.sh), so the condition has been seen on at least two consecutive ticks and a pod that is merely being placed never trips it.
HEARTBEAT_UNSCHEDULABLE_AFTER_SECONDS="${HEARTBEAT_UNSCHEDULABLE_AFTER_SECONDS:-${HEARTBEAT_INTERVAL_SECONDS:-180}}"
# How long a scale set's listener must have been running before it counts: one heartbeat interval, so a listener the controller has just re-created has been seen on at least two ticks before the scale set is vouched for again.
HEARTBEAT_LISTENER_SETTLE_SECONDS="${HEARTBEAT_LISTENER_SETTLE_SECONDS:-${HEARTBEAT_INTERVAL_SECONDS:-180}}"

for entry in $SCHEDULED_JOBS; do
  if [[ ! "$entry" =~ ^[a-z0-9-]+=[a-z0-9-]+/[a-z0-9.-]+=[1-9][0-9]*$ ]]; then
    echo "HEARTBEAT_SCHEDULED_JOBS must hold label=namespace/name=seconds, got '${entry}'" >&2
    exit 1
  fi
done

healthy=true
reasons=()

# One read of the nodes serves the Ready check, the pressure report and the not-Ready report below. A node counts as Ready only when its Ready condition is True: matching the word in `kubectl get nodes` output also matches NotReady, so a fleet of nothing but NotReady nodes used to be vouched for.
nodes_json="$(kubectl get nodes -o json 2>/dev/null || true)"
ready_nodes="$(jq '[.items[] | select(any(.status.conditions[]?; .type == "Ready" and .status == "True"))] | length' <<< "${nodes_json:-null}" 2>/dev/null || true)"
if [ "${ready_nodes:-0}" -lt 1 ]; then
  reasons+=("no node reports Ready")
  healthy=false
fi

if ! kubectl get deployment -n "$HEARTBEAT_CONTROLLER_NAMESPACE" -l app.kubernetes.io/name=gha-rs-controller \
     -o jsonpath='{.items[0].status.readyReplicas}' 2>/dev/null | grep -q '^[1-9]'; then
  reasons+=("the ARC controller has no ready replica")
  healthy=false
fi

# A scale set that is missing, or whose listener is not running or was only just re-created, takes no jobs however healthy the nodes and controller look: a failed Helm upgrade once left every scale set deleted while this heartbeat kept vouching for the fleet, so jobs queued on runners that did not exist.
for target in $HEARTBEAT_EXPECTED_SCALE_SETS; do
  namespace="${target%%/*}"
  release="${target#*/}"
  if ! kubectl get autoscalingrunnerset "$release" -n "$namespace" >/dev/null 2>&1; then
    reasons+=("scale set ${target} does not exist")
    healthy=false
    continue
  fi
  listener_pods="$(kubectl get pods -n "$HEARTBEAT_CONTROLLER_NAMESPACE" \
    -l "actions.github.com/scale-set-name=${release},actions.github.com/scale-set-namespace=${namespace}" \
    -o json 2>/dev/null || true)"
  # The listener holds the scale set's one session with GitHub, and the controller deletes and re-creates it whenever the scale set's spec changes (the autoscaler's every maxRunners patch does), which drops that session. A job queued while the session was being replaced can sit unassigned for hours although the listener is Running again and runners start for other jobs, so a listener counts only once it has outlived one heartbeat interval: a scale set whose listener keeps being replaced is then not vouched for, and runner-fallback-action routes its jobs to GitHub-hosted runners instead of queueing them.
  listeners="$(jq '[.items[]? | select(.status.phase == "Running")] | length' <<< "${listener_pods:-null}")"
  settled="$(jq --argjson now "$(date +%s)" --argjson settle "$HEARTBEAT_LISTENER_SETTLE_SECONDS" \
    '[.items[]? | select(.status.phase == "Running" and ($now - (.metadata.creationTimestamp | fromdateiso8601)) >= $settle)] | length' <<< "${listener_pods:-null}")"
  if [ "$listeners" -lt 1 ]; then
    reasons+=("scale set ${target} has no running listener")
    healthy=false
  elif [ "$settled" -lt 1 ]; then
    reasons+=("scale set ${target} has no listener older than ${HEARTBEAT_LISTENER_SETTLE_SECONDS}s")
    healthy=false
  fi
done

# A fleet with Ready nodes and a running controller can still have nowhere to put a runner (every schedulable node full, the rest cordoned or tainted for disk pressure, say). Jobs sent to it then queue behind the runners already busy, so stop vouching for it and let runner-fallback-action route to GitHub-hosted runners until the pods schedule again. A pod with a nominated node does not count: room is being drained for it (scripts/hold-room.sh), so it waits by design.
now="$(date +%s)"
if ! unschedulable="$(kubectl get pods -A -l actions-ephemeral-runner=True -o json 2>/dev/null \
    | jq --argjson now "$now" --argjson after "$HEARTBEAT_UNSCHEDULABLE_AFTER_SECONDS" \
      '[.items[] | select(any(.status.conditions[]?; .type == "PodScheduled" and .status == "False" and .reason == "Unschedulable" and ($now - (.lastTransitionTime | fromdateiso8601)) >= $after)) | select(.status.nominatedNodeName == null)] | length')"; then
  reasons+=("could not list runner pods")
  healthy=false
elif [ "$unschedulable" -gt 0 ]; then
  echo "${unschedulable} runner pod(s) unschedulable for at least ${HEARTBEAT_UNSCHEDULABLE_AFTER_SECONDS}s" >&2
  reasons+=("${unschedulable} runner pod(s) unschedulable for at least ${HEARTBEAT_UNSCHEDULABLE_AFTER_SECONDS}s")
  healthy=false
fi

# Nodes reporting a pressure condition (disk, memory, PIDs) are named in the published reason without making the fleet unhealthy: the other nodes still serve jobs, but the lost capacity would otherwise go unseen until jobs queued (a node sat under disk pressure for days with nothing reporting it).
node_pressure="$(jq -c '[.items[] | {node: .metadata.name, conditions: [.status.conditions[]? | select((.type | endswith("Pressure")) and .status == "True") | .type]} | select(.conditions | length > 0)]' <<< "${nodes_json:-null}" 2>/dev/null || echo '[]')"

# The collection version each playbook scope last recorded: the ARC and platform scope in a ConfigMap, each server host on its own node. A scope with no stamp is null (never applied by a release that stamps, or an agent host, which cannot stamp). This is what was applied, not what is running, but it makes a host that a run never reached show as behind the pinned version instead of looking identical to one that is current.
platform_version="$(kubectl get configmap "$DEPLOYED_STATE_CONFIGMAP" -n "$HEARTBEAT_STATE_NAMESPACE" -o jsonpath='{.data.arc}' 2>/dev/null || true)"
node_versions="$(jq -c --arg key "$DEPLOYED_VERSION_ANNOTATION" '[.items[] | {key: .metadata.name, value: (.metadata.annotations[$key] // null)}] | from_entries' <<< "${nodes_json:-null}" 2>/dev/null || echo '{}')"
deployed_json="$(jq -nc --arg platform "$platform_version" --argjson nodes "$node_versions" '{platform: (if $platform == "" then null else $platform end), nodes: $nodes}')"

# The reason file is written on every tick, healthy or not, so the gist always says why the fleet is or is not being vouched for. GitHub deletes a gist file whose content is empty, hence the JSON object rather than an empty string for the healthy case.
reasons_json="$(printf '%s\n' "${reasons[@]}" | jq -R . | jq -sc 'map(select(length > 0))')"

# When each problem began, so a reader (scripts/fleet-alert.sh) can tell an outage that has lasted from a blip without a clock of its own: a problem still present keeps the onset the last tick published, and a new one starts now. The last tick's document is read back from the gist; if that read fails every onset restarts at now, which delays an alert and never raises a false one.
at="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
previous_health="$(curl -fsS -H "Authorization: Bearer ${HEARTBEAT_GH_TOKEN}" -H "Accept: application/vnd.github+json" \
  "https://api.github.com/gists/${HEARTBEAT_GIST_ID}" 2>/dev/null \
  | jq -c --arg file "$HEALTH_GIST_FILE" '.files[$file].content // empty | fromjson' 2>/dev/null || true)"

# A server node is one carrying the control-plane role label, which k3s sets on every server. A node that is not Ready is listed whether or not it is a server, but only a server's absence endangers etcd quorum and the API, which is why the flag is published. A server that regrading has stepped down carries the level label and is not Ready on purpose (at etcd-only it runs no kubelet), so its level is published beside it, for a reader to tell it from a server that has failed.
not_ready_json="$(jq -c --arg at "$at" --arg level_label "$REGRADE_LEVEL_LABEL" --argjson previous "${previous_health:-null}" '
  ($previous.not_ready_nodes // []) as $before
  | [.items[]
      | select(any(.status.conditions[]?; .type == "Ready" and .status == "True") | not)
      | {node: .metadata.name, control_plane: ((.metadata.labels // {}) | has("node-role.kubernetes.io/control-plane")), regrade_level: ((.metadata.labels // {})[$level_label] // null)} as $n
      | $n + {since: (first($before[] | select(.node == $n.node) | .since) // $at)}]' <<< "${nodes_json:-null}" 2>/dev/null || echo '[]')"
unhealthy_since="$(jq -nc --arg at "$at" --argjson healthy "$healthy" --argjson previous "${previous_health:-null}" \
  'if $healthy then null else (if $previous.healthy == false then ($previous.unhealthy_since // $at) else $at end) end')"

# What each Mac's Colima watchdog last recorded on its Node (roles/github_runner_cluster/files/colima-watchdog.sh), for a reader to announce (scripts/fleet-alert.sh): the checks that failed, or that it has stopped recording, which only something off that host can notice. A node without the record is not listed: one that is no Colima host, or that has not run the watchdog yet. A server regrading has stepped down has no API of its own to record through, so its silence is not judged. Only names made of letters and underscores are passed on, since the gist is readable by anyone holding its link and a node writes its own annotation. None of this makes the fleet unhealthy. null means the nodes could not be read.
watchdogs_json="$(jq -c --arg at "$at" --arg key "$WATCHDOG_ANNOTATION" --arg level_label "$REGRADE_LEVEL_LABEL" --argjson silent "$WATCHDOG_SILENT_AFTER_SECONDS" --argjson previous "${previous_health:-null}" '
  ($at | fromdateiso8601) as $now
  | ($previous.watchdogs // []) as $before
  | [.items[]
      | ((.metadata.annotations // {})[$key]) as $text
      | select($text != null)
      | .metadata.name as $node
      | ((.metadata.labels // {})[$level_label] != null) as $stepped_down
      | (try ($text | fromjson | {at, problems, reported: (.at | fromdateiso8601)} | select(.problems | type == "array")) catch null) as $report
      | (if $report == null then ["unreadable"]
         elif $now - $report.reported > $silent and ($stepped_down | not) then ["silent"]
         else [$report.problems[] | strings | select(test("^[a-z_]+$"))] end) as $problems
      | {node: $node, reported_at: $report.at, problems: $problems,
         since: (if $problems == [] then null
                 elif $problems == ["silent"] then ($report.reported + $silent | todate)
                 else (first($before[] | select(.node == $node and .problems == $problems) | .since) // $at) end)}]' <<< "${nodes_json:-null}" 2>/dev/null || echo null)"

# Runner pods killed for running out of memory (scripts/oom-watch.sh) are reported without making the fleet unhealthy, since the fleet still takes work. Figures only, as for the job peaks below: the record's scale set, repository and job names stay in the cluster. null means the record could not be read, which is not the same as nothing recorded.
oom_json="$(kubectl get configmap "$OOM_CONFIGMAP" -n "$HEARTBEAT_STATE_NAMESPACE" -o jsonpath='{.data.records}' 2>/dev/null \
  | jq -c '(sort_by(.at) | last) as $l | {recorded: length, latest_at: $l.at, latest_cause: $l.cause, latest_limit: $l.limit}' 2>/dev/null || true)"

# CronJobs that must keep succeeding, for a reader to announce when one has not (scripts/fleet-alert.sh). Only a success counts, so a job that fails, is suspended, cannot be placed or is never started shows alike; one that has never succeeded is counted from its creation. A CronJob that is missing or cannot be read is a problem too, since its last success is then unknown. None of this makes the fleet unhealthy: runners take jobs whether or not another workload's schedule is kept. Only the label is published, never the namespace or name, because the gist is readable by anyone holding its link.
scheduled_jobs_json='[]'
for entry in $SCHEDULED_JOBS; do
  IFS='=' read -r label target max_age <<< "$entry"
  cronjob_json="$(kubectl get cronjob "${target#*/}" -n "${target%%/*}" -o json 2>/dev/null | jq -c '{metadata, status}' 2>/dev/null || true)"
  scheduled_jobs_json="$(jq -c --arg label "$label" --arg at "$at" --argjson max "$max_age" --argjson cronjob "${cronjob_json:-null}" --argjson previous "${previous_health:-null}" '
    ($at | fromdateiso8601) as $now
    | $cronjob.status.lastSuccessfulTime as $last
    | ($last // $cronjob.metadata.creationTimestamp) as $from
    | (if $from == null then
        {problem: "unreadable", since: (first($previous.scheduled_jobs[]? | select(.label == $label and .problem == "unreadable") | .since) // $at)}
      elif $now - ($from | fromdateiso8601) > $max then
        {problem: "overdue", since: (($from | fromdateiso8601) + $max | todate)}
      else
        {problem: null, since: null}
      end) as $judged
    | . + [{label: $label, last_success_at: $last} + $judged]' <<< "$scheduled_jobs_json")"
done

health_json="$(jq -nc --argjson watchdogs "$watchdogs_json" --argjson scheduled_jobs "$scheduled_jobs_json" --argjson oom "${oom_json:-null}" --argjson healthy "$healthy" --argjson reasons "$reasons_json" --argjson node_pressure "$node_pressure" --argjson deployed "$deployed_json" --argjson not_ready "$not_ready_json" --argjson unhealthy_since "$unhealthy_since" --arg at "$at" \
  '{healthy: $healthy, reasons: $reasons, unhealthy_since: $unhealthy_since, not_ready_nodes: $not_ready, node_pressure: $node_pressure, deployed: $deployed, oom_kills: $oom, scheduled_jobs: $scheduled_jobs, watchdogs: $watchdogs, at: $at}')"
files_json="$(jq -n --arg content "$health_json" --arg file "$HEALTH_GIST_FILE" '{($file): {content: $content}}')"

if [ "$healthy" = "true" ]; then
  healthy_until=$(($(date +%s) + HEARTBEAT_WINDOW_SECONDS))
  # PATCH the gist's timestamp file, plus the autoscaler's own status ConfigMap when one exists (it won't on a fresh cluster before the autoscaler's first poll) - zero new credentials, reusing this service's existing gist-write access rather than giving the autoscaler its own.
  files_json="$(jq --arg content "$healthy_until" --arg file "$GIST_FILE" '. + {($file): {content: $content}}' <<< "$files_json")"
  status_json="$(kubectl get configmap "$AUTOSCALER_STATUS_CONFIGMAP" -n "$HEARTBEAT_STATE_NAMESPACE" \
    -o jsonpath='{.data.status\.json}' 2>/dev/null || true)"
  if [ -n "$status_json" ]; then
    files_json="$(jq --arg file "$AUTOSCALER_STATUS_GIST_FILE" --arg status "$status_json" \
      '. + {($file): {content: $status}}' <<< "$files_json")"
  fi
  # The role controller's status beside the autoscaler's, on the same terms: while the fleet is vouched for, when there is a status to publish.
  if [ -n "$FLEET_ROLE_STATUS_CONFIGMAP" ]; then
    role_status_json="$(kubectl get configmap "$FLEET_ROLE_STATUS_CONFIGMAP" -n "$HEARTBEAT_STATE_NAMESPACE" \
      -o jsonpath='{.data.status\.json}' 2>/dev/null || true)"
    if [ -n "$role_status_json" ]; then
      files_json="$(jq --arg file "$FLEET_ROLE_STATUS_GIST_FILE" --arg status "$role_status_json" \
        '. + {($file): {content: $status}}' <<< "$files_json")"
    fi
  fi
fi

# The distribution of the peak memory jobs have measured, so whether the runner pods' memory request can come down is a lookup here and not a query of the cluster. It carries only figures, never a repository, workflow or job name: this gist is readable by anyone holding its link, and the names behind the figures stay in the cluster. Written whatever the fleet's health, since it describes past jobs.
job_peak_json="$(kubectl get configmap "$AUTOSCALER_STATUS_CONFIGMAP" -n "$HEARTBEAT_STATE_NAMESPACE" -o jsonpath='{.data.job-peak}' 2>/dev/null || true)"
if [ -n "$job_peak_json" ]; then
  pod_limit_mib="$(kubectl get configmap "$AUTOSCALER_STATUS_CONFIGMAP" -n "$HEARTBEAT_STATE_NAMESPACE" -o jsonpath='{.data.status\.json}' 2>/dev/null | jq '.pod_limit_mib // null' 2>/dev/null || echo null)"
  summary_json="$(jq -c --argjson limit "${pod_limit_mib:-null}" '
    ([.[].peak_mib] | sort) as $p | ($p | length) as $n
    | select($n > 0)
    | {jobs: $n, repos: ([.[].repo] | unique | length), first_seen: ([.[].last_seen] | min | todate), last_seen: ([.[].last_seen] | max | todate), p50_mib: $p[(($n * 0.5 | ceil) - 1)], p95_mib: $p[(($n * 0.95 | ceil) - 1)], max_mib: $p[-1], pod_limit_mib: $limit}' <<< "$job_peak_json")"
  if [ -n "$summary_json" ]; then
    files_json="$(jq --arg file "$JOB_PEAK_SUMMARY_GIST_FILE" --arg summary "$summary_json" '. + {($file): {content: $summary}}' <<< "$files_json")"
  fi
fi

body="$(jq -n --argjson files "$files_json" '{files: $files}')"
curl -fsS -X PATCH \
  -H "Authorization: Bearer ${HEARTBEAT_GH_TOKEN}" \
  -H "Accept: application/vnd.github+json" \
  -d "$body" \
  "https://api.github.com/gists/${HEARTBEAT_GIST_ID}" >/dev/null

if [ "$healthy" != "true" ]; then
  echo "Unhealthy (${reasons[*]}) - heartbeat gist reason updated, timestamp not refreshed" >&2
  exit 1
fi
echo "Healthy - gist ${HEARTBEAT_GIST_ID} refreshed to ${healthy_until}"
