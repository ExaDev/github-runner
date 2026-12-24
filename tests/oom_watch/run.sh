#!/usr/bin/env bash
# Checks scripts/oom-watch.sh against a real kubelet and kubectl, which the unit tests stand in for: in a throwaway kind cluster it runs the watcher from the heartbeat image under the memory limit the role gives it, runs a pod labelled as a runner pod until the kernel kills it at its own limit, and requires the kill, with its job and limit, in the record ConfigMap, and the watcher still running. What the ServiceAccount is granted is held by tests/unit/test_oom_watch_role.py, not here. Needs docker, kind, kubectl and jq.
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cluster=oom-watch-test
platform=platform
runners=arc-runners-example
image=oom-watch-test:local
work="$(mktemp -d)"
export KUBECONFIG="$work/kubeconfig"

cleanup() {
  kind delete cluster --name "$cluster" >/dev/null 2>&1 || true
  rm -rf "$work"
}
trap cleanup EXIT

# The role's own figure, so that a limit too low for the watcher fails here.
limit="$(sed -n '/- name: oom-watch$/,/^  vars:/p' "$root/roles/github_runner_arc/tasks/install_platform.yml" | sed -n '/limits:/,$p' | sed -n 's/.*memory: "\(.*\)"/\1/p')"
[ -n "$limit" ] || { echo "could not read the oom-watch memory limit from the role" >&2; exit 1; }

docker build -q -t "$image" -f "$root/heartbeat/Dockerfile" "$root"
kind create cluster --name "$cluster" --wait 120s
kind load docker-image "$image" --name "$cluster"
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

kubectl create serviceaccount oom-watch -n "$platform"
kubectl create clusterrolebinding oom-watch --clusterrole=cluster-admin --serviceaccount="$platform:oom-watch"
kubectl apply -n "$platform" -f - <<MANIFEST
apiVersion: v1
kind: Pod
metadata: {name: oom-watch}
spec:
  serviceAccountName: oom-watch
  containers:
    - name: oom-watch
      image: $image
      imagePullPolicy: Never
      command: ["/app/scripts/oom-watch.sh"]
      env: [{name: OOM_WATCH_NAMESPACE, value: $platform}]
      resources:
        limits: {memory: $limit}
MANIFEST
kubectl wait --for=condition=Ready pod/oom-watch -n "$platform" --timeout=120s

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
  kubectl logs oom-watch -n "$platform" >&2 || true
  kubectl get pod -n "$runners" -o yaml >&2 || true
  exit 1
fi
echo "recorded: ${records}"

restarts="$(kubectl get pod oom-watch -n "$platform" -o jsonpath='{.status.containerStatuses[0].restartCount}')"
[ "$restarts" = 0 ] || { echo "the watcher restarted ${restarts} time(s)" >&2; kubectl describe pod oom-watch -n "$platform" >&2; exit 1; }
echo "watcher peak memory, in bytes, under a limit of ${limit}: $(kubectl exec oom-watch -n "$platform" -- cat /sys/fs/cgroup/memory.peak)"
kubectl delete pod oom-watch -n "$platform" --timeout=15s
