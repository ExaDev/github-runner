#!/usr/bin/env bash
# Checks scripts/oom-watch.sh against a real kubelet and kubectl, which the unit tests stand in for: in a throwaway kind cluster it runs a pod labelled as a runner pod until the kernel kills it at its memory limit, and requires the kill, with its job and limit, in the record ConfigMap. Needs docker, kind, kubectl and jq.
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cluster=oom-watch-test
platform=platform
runners=arc-runners-example
work="$(mktemp -d)"
export KUBECONFIG="$work/kubeconfig"
watcher=""

cleanup() {
  [ -z "$watcher" ] || kill "$watcher" 2>/dev/null || true
  kind delete cluster --name "$cluster" >/dev/null 2>&1 || true
  rm -rf "$work"
}
trap cleanup EXIT

kind create cluster --name "$cluster" --wait 120s
kubectl create namespace "$platform"
kubectl create namespace "$runners"
kubectl create configmap oom-kills -n "$platform" --from-literal=records='[]'
# Only the fields the watcher reads; ARC's own definition is not needed for them.
kubectl apply -f - <<'CRD'
apiVersion: apiextensions.k8s.io/v1
kind: CustomResourceDefinition
metadata:
  name: ephemeralrunners.actions.github.com
spec:
  group: actions.github.com
  scope: Namespaced
  names: {plural: ephemeralrunners, singular: ephemeralrunner, kind: EphemeralRunner}
  versions:
    - name: v1alpha1
      served: true
      storage: true
      schema:
        openAPIV3Schema: {type: object, x-kubernetes-preserve-unknown-fields: true}
CRD
kubectl wait --for=condition=Established crd/ephemeralrunners.actions.github.com --timeout=60s

OOM_WATCH_NAMESPACE="$platform" "$root/scripts/oom-watch.sh" > "$work/watch.log" 2>&1 &
watcher=$!

kubectl apply -n "$runners" -f - <<'MANIFESTS'
apiVersion: actions.github.com/v1alpha1
kind: EphemeralRunner
metadata: {name: example-runner}
status: {jobRepositoryName: example-org/example-repo, jobWorkflowRef: example-org/example-repo/.github/workflows/ci.yml@refs/heads/main, jobDisplayName: build, workflowRunId: 42}
---
apiVersion: v1
kind: Pod
metadata:
  name: example-runner
  labels: {actions-ephemeral-runner: "True", actions.github.com/scale-set-name: runners-example}
spec:
  restartPolicy: Never
  containers:
    - name: runner
      image: busybox:stable
      # tail holds the whole of an endless line in memory, so it reaches the limit within moments.
      command: ["tail", "/dev/zero"]
      resources:
        limits: {memory: 32Mi}
MANIFESTS

records='[]'
for _ in $(seq 1 90); do
  records="$(kubectl get configmap oom-kills -n "$platform" -o jsonpath='{.data.records}')"
  [ "$records" = '[]' ] || break
  sleep 2
done

if ! jq -e --arg set "$runners/runners-example" \
  'length == 1 and .[0].cause == "OOMKilled" and .[0].scale_set == $set and .[0].limit == "32Mi" and .[0].repository == "example-org/example-repo" and .[0].job == "build"' <<< "$records"; then
  echo "expected one OOMKilled record, got: ${records}" >&2
  cat "$work/watch.log" >&2
  kubectl get pod -n "$runners" -o yaml >&2 || true
  exit 1
fi
echo "recorded: ${records}"
