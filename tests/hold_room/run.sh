#!/usr/bin/env bash
# Proves on a real kube-scheduler what scripts/hold-room.sh relies on: a Pending pod of the non-preempting class, once nominated, holds its node's room against pods of lower priority, and takes it when enough is free. Without the nomination a smaller pod takes that room, which the test shows first, so a pass cannot come from a node that was simply full. A Kubernetes release that changes this fails here.
#
# Usage: tests/hold_room/run.sh. Needs Docker, kind, kubectl, jq and python3 (PYTHON overrides which) with PyYAML and Jinja2. Creates a kind cluster named grtest-hold and removes it on exit.
set -euo pipefail

repo_root="$(cd "$(dirname "$0")/../.." && pwd)"
cluster=grtest-hold
# The scheduler of the k3s version the fleet runs.
node_image=kindest/node:v1.34.0@sha256:7416a61b42b1662ca6ca89f02028ac133a309a2a30ba309614e8ec94d976dc5a
pause_image=registry.k8s.io/pause:3.10
work="$(mktemp -d)"
export KUBECONFIG="$work/kubeconfig"
log() { echo "==> $*"; }
fail() { echo "FAIL: $*" >&2; kubectl get pods -o wide >&2 || true; exit 1; }
trap 'kind delete cluster --name "$cluster" >/dev/null 2>&1 || true; rm -rf "$work"' EXIT

kind create cluster --name "$cluster" --image "$node_image" --kubeconfig "$KUBECONFIG" --wait 120s >/dev/null
node="$(kubectl get nodes -o jsonpath='{.items[0].metadata.name}')"
printf '%s\n' 'apiVersion: scheduling.k8s.io/v1' 'kind: PriorityClass' 'metadata: {name: github-runner-holds-room}' 'value: 1000' 'preemptionPolicy: Never' | kubectl apply -f - >/dev/null

# Millicores still free on the node, split into fifths: five small pods fill it, and the large pod needs three.
allocatable="$(kubectl get node "$node" -o jsonpath='{.status.allocatable.cpu}')"
case "$allocatable" in *m) allocatable=${allocatable%m} ;; *) allocatable=$(( allocatable * 1000 )) ;; esac
used="$(kubectl get pods -A -o json | jq '[.items[].spec.containers[].resources.requests.cpu // "0" | if endswith("m") then rtrimstr("m") | tonumber else tonumber * 1000 end] | add')"
fifth=$(( (allocatable - used) / 5 ))

run_pod() { # name, millicores, class
  jq -n --arg name "$1" --arg cpu "$2m" --arg class "${3:-}" --arg image "$pause_image" '{apiVersion: "v1", kind: "Pod", metadata: {name: $name, labels: {"actions-ephemeral-runner": "True"}}, spec: ({terminationGracePeriodSeconds: 0, containers: [{name: "c", image: $image, resources: {requests: {cpu: $cpu}}}]} + (if $class == "" then {} else {priorityClassName: $class} end))}' | kubectl apply -f - >/dev/null
}
scheduled() { kubectl wait --for=condition=PodScheduled "pod/$1" --timeout=60s >/dev/null || fail "$1 was not scheduled"; }
refused() {
  kubectl wait --for=jsonpath='{.status.conditions[?(@.type=="PodScheduled")].reason}'=Unschedulable "pod/$1" --timeout=60s >/dev/null || fail "$1 was not left waiting"
}

log "Filling the node"
for i in 1 2 3 4 5; do run_pod "small-$i" "$fifth"; scheduled "small-$i"; done
run_pod large $(( fifth * 3 )) github-runner-holds-room
refused large

log "Without a nomination, a later small pod takes freed room"
kubectl delete pod small-1 --wait >/dev/null
run_pod control "$fifth"
scheduled control

# The autoscaler polls as its own service account, holding the rules install_platform.yml grants for this, so a rule the script needs and the role lacks fails here.
log "Granting the autoscaler's service account exactly the role's RBAC"
kubectl create serviceaccount autoscaler >/dev/null
"${PYTHON:-python3}" - "$repo_root/roles/github_runner_arc/tasks/install_platform.yml" <<'PYTHON' | kubectl apply -f - >/dev/null
import json, sys

import jinja2, yaml

wanted = {"github-runner-autoscaler-node-metrics-reader", "github-runner-autoscaler-node-pods-reader", "github-runner-autoscaler-pod-nominator"}


def tasks(items):
    for task in items:
        yield task
        yield from tasks(task.get("block", []))


def definitions():
    """Every RBAC object the role's tasks create: written out, or (the nominator) built per profile by a template."""
    env = jinja2.Environment()
    env.filters["to_json"] = json.dumps
    for task in tasks(yaml.safe_load(open(sys.argv[1]))):
        definition = task.get("kubernetes.core.k8s", {}).get("definition")
        if isinstance(definition, dict):
            yield definition
        nominators = task.get("vars", {}).get("github_runner_arc_nominators", "")
        if "{%" in nominators:
            rendered = env.from_string(nominators).render(github_runner_arc_fleet={"profiles": [{"namespace": "default"}]}, github_runner_arc_platform_namespace="default")
            yield from json.loads(rendered)


seen = set()
for definition in definitions():
    if definition.get("kind") not in ("Role", "ClusterRole") or definition["metadata"]["name"] not in wanted:
        continue
    name = definition["metadata"]["name"]
    seen.add(name)
    if definition["kind"] == "Role":
        definition["metadata"]["namespace"] = "default"
    subject = {"kind": "ServiceAccount", "name": "autoscaler", "namespace": "default"}
    binding = {"apiVersion": definition["apiVersion"], "kind": definition["kind"] + "Binding", "metadata": definition["metadata"], "subjects": [subject], "roleRef": {"apiGroup": "rbac.authorization.k8s.io", "kind": definition["kind"], "name": name}}
    print("---")
    print(yaml.safe_dump(definition))
    print("---")
    print(yaml.safe_dump(binding))
if seen != wanted:
    sys.exit("the role no longer creates %s" % sorted(wanted - seen))
PYTHON
cp "$KUBECONFIG" "$work/autoscaler-kubeconfig"
kubectl --kubeconfig "$work/autoscaler-kubeconfig" config set-credentials autoscaler --token="$(kubectl create token autoscaler)" >/dev/null
kubectl --kubeconfig "$work/autoscaler-kubeconfig" config set-context --current --user=autoscaler >/dev/null

log "With one, freed room is held for the large pod"
KUBECONFIG="$work/autoscaler-kubeconfig" AUTOSCALER_DRY_RUN=false "$repo_root/scripts/hold-room.sh"
[ "$(kubectl get pod large -o jsonpath='{.status.nominatedNodeName}')" = "$node" ] || fail "the large pod was not nominated"
kubectl delete pod small-2 --wait >/dev/null
run_pod later "$fifth"
refused later
[ "$(kubectl get pod large -o jsonpath='{.status.nominatedNodeName}')" = "$node" ] || fail "the scheduler withdrew the nomination"

log "The large pod takes the room once there is enough"
kubectl delete pod small-3 small-4 --wait >/dev/null
scheduled large
log "PASS"
