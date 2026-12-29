#!/usr/bin/env bash
# Holds room for large runner pods the scheduler cannot place, by setting status.nominatedNodeName (scripts/hold-room.jq has the rule). Run each poll by autoscaler/loop.sh, apart from autoscaler.sh, so that a memory or metrics failure there never leaves a large pod waiting.
#
# Env:
# - HOLD_ROOM_PRIORITY_CLASS: the PriorityClass whose pending pods have room held for them
# - AUTOSCALER_DRY_RUN: "true" logs the nominations and patches nothing
set -euo pipefail

CLASS="${HOLD_ROOM_PRIORITY_CLASS:-github-runner-holds-room}"
DRY_RUN="${AUTOSCALER_DRY_RUN:-true}"
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

kubectl get pods --all-namespaces --field-selector=status.phase!=Succeeded,status.phase!=Failed -o json > "$work/pods"
kubectl get nodes -o json > "$work/nodes"
changes="$(jq -c -L "$here" --arg class "$CLASS" --slurpfile nodes "$work/nodes" -f "$here/hold-room.jq" "$work/pods")"

while read -r namespace name node; do
  [ -n "$namespace" ] || continue
  if [ "$DRY_RUN" = "true" ]; then
    echo "DRY RUN: would nominate ${namespace}/${name} to ${node:-no node}"
    continue
  fi
  value=null
  [ -z "$node" ] || value="\"${node}\""
  # A pod scheduled or deleted since the list is no longer this poll's concern.
  if kubectl patch pod "$name" -n "$namespace" --subresource=status --type=merge -p "{\"status\":{\"nominatedNodeName\":${value}}}" >/dev/null; then
    echo "Nominated ${namespace}/${name} to ${node:-no node}"
  else
    echo "WARN: could not nominate ${namespace}/${name} to ${node:-no node}" >&2
  fi
done < <(jq -r '.[] | "\(.namespace) \(.name) \(.node)"' <<< "$changes")
