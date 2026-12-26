#!/usr/bin/env bash
# The ARC role's deploy lock (tasks/deploy_lock.yml): one Lease a run of the role takes before it changes the cluster and gives back afterwards, so two runs (an operator's and the in-cluster reconciler's, or two operators') never apply at once. The hosts of one run that install into the same cluster share it: each joins as a member of the run, and the last one out frees it.
#
#   deploy-lock.sh take NAMESPACE NAME SECONDS RUN MEMBER
#   deploy-lock.sh release NAMESPACE NAME RUN MEMBER
#
# Exit status: 0 done; 1 refused (another run holds the Lease, or RUN no longer does, having let it expire and be taken over); 2 usage; 75 the API did not answer as expected, so the call is worth retrying. Both actions are safe to repeat.
#
# The Lease is written with create (which fails if it exists) or with replace at the resourceVersion just read (which fails if it changed in between), and a write that loses that race reads it again, so every change is atomic. Its expiry is an epoch-seconds annotation rather than spec.renewTime, so it is compared with `date +%s` alone, the same on macOS and Linux. A run that dies holding it blocks others until it expires: SECONDS must exceed the longest run. Needs kubectl only, with KUBECONFIG (or in-cluster configuration) reaching the cluster.
set -euo pipefail

usage() { echo "usage: deploy-lock.sh take NAMESPACE NAME SECONDS RUN MEMBER | release NAMESPACE NAME RUN MEMBER" >&2; exit 2; }
refuse() { echo "deploy lock: $*" >&2; exit 1; }
unavailable() { echo "deploy lock: $*" >&2; exit 75; }

action="${1:-}"
case "$action" in
  take) [ $# -eq 6 ] && [[ "$4" =~ ^[1-9][0-9]*$ ]] || usage; seconds="$4" run="$5" member="$6" ;;
  release) [ $# -eq 5 ] || usage; run="$4" member="$5" ;;
  *) usage ;;
esac
namespace="$2" name="$3"
prefix='github-runner.exadev.com'
errors="$(mktemp)"
trap 'rm -f "$errors"' EXIT

# Writes the Lease manifest: its holder, expiry, members and the run that last freed it, and, to replace an existing one, the resourceVersion it was read at.
manifest() {
  local holder="$1" expires="$2" duration="$3" members="$4" released_by="$5" version="$6"
  printf 'apiVersion: coordination.k8s.io/v1\nkind: Lease\nmetadata:\n  name: "%s"\n  namespace: "%s"\n' "$name" "$namespace"
  [ -z "$version" ] || printf '  resourceVersion: "%s"\n' "$version"
  printf '  labels:\n    app.kubernetes.io/part-of: github-runner\n  annotations:\n    %s/expires-epoch: "%s"\n    %s/members: "%s"\n    %s/released-by: "%s"\n' "$prefix" "$expires" "$prefix" "$members" "$prefix" "$released_by"
  printf 'spec:\n  holderIdentity: "%s"\n  leaseDurationSeconds: %s\n' "$holder" "$duration"
}

# Sets version, held_by, expires, members and released_by from the Lease, leaving version empty when there is none. What kubectl logs on stderr is kept out of the values it prints.
read_lease() {
  local escaped="${prefix//./\\.}" out
  version="" held_by="" expires="" members="" released_by=""
  if out="$(kubectl get lease "$name" --namespace "$namespace" -o "jsonpath={.metadata.resourceVersion}|{.spec.holderIdentity}|{.metadata.annotations.${escaped}/expires-epoch}|{.metadata.annotations.${escaped}/members}|{.metadata.annotations.${escaped}/released-by}" 2> "$errors")"; then
    IFS='|' read -r version held_by expires members released_by <<< "$out"
    return 0
  fi
  grep -q NotFound "$errors" || unavailable "cannot read Lease $namespace/$name: $(cat "$errors")"
}

# Creates or replaces the Lease from a manifest on stdin. Returns 1 when another writer got there first.
write_lease() {
  local verb="$1"
  kubectl "$verb" -f - > /dev/null 2> "$errors" && return 0
  grep -qE 'AlreadyExists|Conflict|NotFound' "$errors" || unavailable "cannot $verb Lease $namespace/$name: $(cat "$errors")"
  return 1
}

# Prints the comma-separated members with this one added (add) or taken out (remove).
with_member() {
  local change="$1" list="$2" entry result=""
  local -a entries=()
  IFS=',' read -r -a entries <<< "$list"
  for entry in ${entries[@]+"${entries[@]}"}; do
    [ "$entry" = "$member" ] || result="${result:+$result,}$entry"
  done
  [ "$change" = remove ] || result="${result:+$result,}$member"
  printf '%s' "$result"
}

# Each lost race means another member of this run, or another run, wrote the Lease, so the attempts only need to exceed the writers there can be at once.
for ((attempt = 0; attempt < 50; attempt++)); do
  read_lease
  now="$(date +%s)"
  live=false
  if [ -n "$held_by" ] && [ "${expires:-0}" -gt "$now" ]; then live=true; fi
  if [ "$action" = take ]; then
    if [ "$live" = true ] && [ "$held_by" != "$run" ]; then
      refuse "another run holds Lease $namespace/$name: $held_by (hosts $members), for up to $((expires - now)) more seconds. Wait for it to finish; if that run is dead, delete the Lease (kubectl -n $namespace delete lease $name) and run again."
    fi
    [ "$held_by" = "$run" ] || members=""
    verb=replace
    [ -n "$version" ] || verb=create
    if write_lease "$verb" < <(manifest "$run" "$((now + seconds))" "$seconds" "$(with_member add "$members")" "" "$version"); then exit 0; fi
  else
    if [ -z "$held_by" ] && [ "$released_by" = "$run" ]; then exit 0; fi
    [ "$held_by" = "$run" ] || refuse "Lease $namespace/$name is held by ${held_by:-nobody}, not $run: this run outlasted the Lease and another run may have applied at the same time"
    left="$(with_member remove "$members")"
    if [ -n "$left" ]; then
      if write_lease replace < <(manifest "$run" "$expires" "$((expires - now > 0 ? expires - now : 1))" "$left" "" "$version"); then exit 0; fi
    else
      if write_lease replace < <(manifest "" 0 1 "" "$run" "$version"); then exit 0; fi
    fi
  fi
done
unavailable "Lease $namespace/$name kept changing while it was being written"
