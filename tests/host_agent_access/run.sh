#!/usr/bin/env bash
# Checks on a real k3s that the host agent's apply and restart modes are allowed what they do, and no more: a server with embedded etcd and an agent of the k3s release the collection tests, in Docker, with the access the reconciler grants a host rendered from the role's own template, driven by the agent's own code (check.py).
#
# Usage: tests/host_agent_access/run.sh. Needs Docker, kubectl, python3 and ansible-playbook (ANSIBLE_PLAYBOOK overrides which). Creates only Docker objects named grtest-agent-access*, and removes them again on exit unless GRTEST_KEEP=1.
set -euo pipefail

repo_root="$(cd "$(dirname "$0")/../.." && pwd)"
ansible_playbook="${ANSIBLE_PLAYBOOK:-ansible-playbook}"
k3s_version="$(sed -n 's/^github_runner_cluster_k3s_tested_version: "\(.*\)"$/\1/p' "$repo_root/roles/github_runner_cluster/defaults/main.yml")"
name=grtest-agent-access
work="$(mktemp -d "${TMPDIR:-/tmp}/grtest-agent-access.XXXXXX")"
export KUBECONFIG="$work/kubeconfig"
token="grtest-$(od -An -N12 -tx1 /dev/urandom | tr -d ' \n')"

log() { echo "==> $*"; }
fail() {
  echo "FAIL: $*" >&2
  kubectl get nodes -o wide >&2 || true
  exit 1
}
cleanup() {
  if [ "${GRTEST_KEEP:-0}" != 1 ]; then
    docker rm -f "${name}-server" "${name}-agent" >/dev/null 2>&1 || true
    docker network rm "$name" >/dev/null 2>&1 || true
    rm -rf "${work:?}"
  fi
}
trap cleanup EXIT

[ -n "$k3s_version" ] || fail "could not read github_runner_cluster_k3s_tested_version from the role's defaults"
image="rancher/k3s:${k3s_version}"

log "Starting a k3s ${k3s_version} server with etcd and an agent"
docker network create "$name" >/dev/null
docker run -d --name "${name}-server" --hostname server --network "$name" --privileged --tmpfs /run --tmpfs /var/run \
  -p 127.0.0.1::6443 -e K3S_TOKEN="$token" "$image" \
  server --cluster-init --disable=traefik,servicelb,metrics-server,local-storage --tls-san 127.0.0.1 >/dev/null
docker run -d --name "${name}-agent" --hostname agent --network "$name" --privileged --tmpfs /run --tmpfs /var/run \
  -e K3S_TOKEN="$token" -e K3S_URL="https://${name}-server:6443" "$image" agent >/dev/null

port="$(docker port "${name}-server" 6443/tcp | head -n1 | sed 's/.*://')"
for _ in $(seq 60); do
  if docker exec "${name}-server" test -s /etc/rancher/k3s/k3s.yaml 2>/dev/null; then break; fi
  sleep 2
done
docker exec "${name}-server" cat /etc/rancher/k3s/k3s.yaml | sed "s#https://127.0.0.1:6443#https://127.0.0.1:${port}#" >"$KUBECONFIG"
ready=0
for _ in $(seq 90); do
  # Refused until the API is up, which is what the loop waits out.
  ready="$(kubectl get nodes --no-headers 2>/dev/null | awk '$2 == "Ready"' | wc -l || true)"
  [ "$ready" -ge 2 ] && break
  sleep 2
done
[ "$ready" -ge 2 ] || fail "the two k3s nodes did not report Ready"

log "Granting the access a host that applies is given"
ANSIBLE_COLLECTIONS_PATH="${repo_root}/playbooks/collections:${ANSIBLE_COLLECTIONS_PATH:-}" \
  "$ansible_playbook" "$repo_root/tests/host_agent_access/rbac.yml" -e "rbac_output=$work/rbac.yaml" >/dev/null || fail "the access could not be rendered"
kubectl apply --filename "$work/rbac.yaml" >/dev/null || fail "the API refused the access"
for _ in $(seq 30); do
  [ -n "$(kubectl get secret host-agent-agent-token --namespace github-runner-hosts --output jsonpath='{.data.token}')" ] && break
  sleep 1
done

log "Driving the agent's own code"
python3 "$repo_root/tests/host_agent_access/check.py" "$port" server "${name}-agent" agent || fail "the agent was refused, or read something it did not expect"
log "The agent is allowed what it does"
