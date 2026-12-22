#!/usr/bin/env bash
# The ARC role's deploy lock (tasks/deploy_lock.yml): one Lease that every run of the role takes before it changes the cluster and gives back afterwards, so two runs (an operator's and the in-cluster reconciler's, or two operators') never apply at once.
#
# deploy-lock.sh take NAMESPACE NAME SECONDS    prints the holder identity it took the Lease as; exits 1, naming the holder, while another run holds it deploy-lock.sh release NAMESPACE NAME HOLDER  gives the Lease back; exits 1 when HOLDER no longer holds it (it expired and another run took it over)
#
# The Lease is taken with create (which fails if another run created it first) or, when it is free or expired, with replace at the resourceVersion just read (which fails if another run changed it in between), so taking it is atomic. Its expiry is an epoch-seconds annotation rather than spec.renewTime, so it is compared with `date +%s` alone, the same on macOS and Linux. A run that dies holding it blocks others until it expires: SECONDS must exceed the longest run. Needs kubectl only, with KUBECONFIG (or in-cluster configuration) reaching the cluster.
set -euo pipefail

usage() { echo "usage: deploy-lock.sh take NAMESPACE NAME SECONDS | release NAMESPACE NAME HOLDER" >&2; exit 2; }
fail() { echo "deploy lock: $*" >&2; exit 1; }

[ $# -eq 4 ] || usage
action="$1" namespace="$2" name="$3"
annotation='github-runner.exadev.com/expires-epoch'

# Writes the Lease manifest: its holder, its expiry, and, to replace an existing one, the resourceVersion it was read at.
manifest() {
  local holder="$1" expires="$2" duration="$3" version="$4"
  printf 'apiVersion: coordination.k8s.io/v1\nkind: Lease\nmetadata:\n  name: "%s"\n  namespace: "%s"\n' "$name" "$namespace"
  [ -z "$version" ] || printf '  resourceVersion: "%s"\n' "$version"
  printf '  labels:\n    app.kubernetes.io/part-of: github-runner\n  annotations:\n    %s: "%s"\nspec:\n  holderIdentity: "%s"\n  leaseDurationSeconds: %s\n' "$annotation" "$expires" "$holder" "$duration"
}

# Prints resourceVersion|holder|expiry of the Lease, or nothing and status 3 when it does not exist.
read_lease() {
  local out
  if out="$(kubectl get lease "$name" --namespace "$namespace" -o "jsonpath={.metadata.resourceVersion}|{.spec.holderIdentity}|{.metadata.annotations.${annotation//./\\.}}" 2>&1)"; then
    printf '%s' "$out"
    return 0
  fi
  case "$out" in *NotFound*) return 3 ;; esac
  fail "cannot read Lease $namespace/$name: $out"
}

case "$action" in
  take)
    seconds="$4"
    [[ "$seconds" =~ ^[1-9][0-9]*$ ]] || usage
    now="$(date +%s)"
    holder="$(hostname)-$$-$now"
    if current="$(read_lease)"; then
      IFS='|' read -r version held_by expires <<< "$current"
      if [ -n "$held_by" ] && [ "${expires:-0}" -gt "$now" ]; then
        fail "another run holds Lease $namespace/$name: $held_by, for up to $((expires - now)) more seconds. Wait for it to finish; if that run is dead, delete the Lease (kubectl -n $namespace delete lease $name) and run again."
      fi
      manifest "$holder" "$((now + seconds))" "$seconds" "$version" | kubectl replace -f - > /dev/null 2>&1 \
        || fail "Lease $namespace/$name changed while it was being taken; another run took it first"
    else
      [ $? -eq 3 ] || exit 1
      manifest "$holder" "$((now + seconds))" "$seconds" "" | kubectl create -f - > /dev/null 2>&1 \
        || fail "another run created Lease $namespace/$name first"
    fi
    echo "$holder"
    ;;
  release)
    holder="$4"
    current="$(read_lease)" || fail "Lease $namespace/$name is gone; it was not held by $holder"
    IFS='|' read -r version held_by _ <<< "$current"
    [ "$held_by" = "$holder" ] || fail "Lease $namespace/$name is held by ${held_by:-nobody}, not $holder: this run outlasted the Lease and another run may have applied at the same time"
    manifest "" 0 1 "$version" | kubectl replace -f - > /dev/null 2>&1 \
      || fail "Lease $namespace/$name changed while it was being released"
    ;;
  *) usage ;;
esac
