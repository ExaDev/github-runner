#!/usr/bin/env bash
# Integration test for the cluster role's cluster DNS (tasks/cluster_dns.yml) on a real k3s: a server and an agent of the k3s release the collection tests (github_runner_cluster_k3s_tested_version), in Docker, with k3s's own packaged CoreDNS. The role's tasks run against it through tests/cluster_dns/apply.yml, and a pod then resolves through the cluster's DNS. With the role's default for an IPv4-only cluster, an external name (releases.hashicorp.com, which publishes both A and AAAA records) gets its IPv4 addresses and no IPv6 ones, and an in-cluster name (kubernetes.default.svc.cluster.local) still resolves. With github_runner_cluster_dns_filter_external_aaaa false, the external name's AAAA records come back.
#
# Usage: tests/cluster_dns/run.sh. Needs Docker, kubectl, and ansible-playbook (ANSIBLE_PLAYBOOK overrides which) with the kubernetes Python client and kubernetes.core on ANSIBLE_COLLECTIONS_PATH; reaches the network for the images and the external name. Creates only Docker objects named grtest-cluster-dns*, and removes them again on exit unless GRTEST_KEEP=1.
set -euo pipefail

repo_root="$(cd "$(dirname "$0")/../.." && pwd)"
ansible_playbook="${ANSIBLE_PLAYBOOK:-ansible-playbook}"
k3s_version="$(sed -n 's/^github_runner_cluster_k3s_tested_version: "\(.*\)"$/\1/p' "$repo_root/roles/github_runner_cluster/defaults/main.yml")"
name=grtest-cluster-dns
busybox_image=busybox:1.37
external=releases.hashicorp.com
internal=kubernetes.default.svc.cluster.local
work="$(mktemp -d "${TMPDIR:-/tmp}/grtest-cluster-dns.XXXXXX")"
export KUBECONFIG="$work/kubeconfig"
token="grtest-$(od -An -N12 -tx1 /dev/urandom | tr -d ' \n')"

log() { echo "==> $*"; }
fail() {
  echo "FAIL: $*" >&2
  kubectl get nodes,pods -A -o wide >&2 || true
  kubectl -n kube-system get configmap coredns-custom -o yaml >&2 || true
  kubectl -n kube-system logs -l k8s-app=kube-dns --tail=50 >&2 || true
  exit 1
}
cleanup() {
  if [ "${GRTEST_KEEP:-0}" != 1 ]; then
    docker rm -f "${name}-server" "${name}-agent" >/dev/null 2>&1 || true
    docker network rm "$name" >/dev/null 2>&1 || true
    rm -rf "$work"
  fi
}
trap cleanup EXIT

[ -n "$k3s_version" ] || fail "could not read github_runner_cluster_k3s_tested_version from the role's defaults"
image="rancher/k3s:${k3s_version}"

log "Starting a k3s ${k3s_version} server and agent"
docker network create "$name" >/dev/null
# The server's datastore is k3s's default SQLite, so neither node is an etcd voter and the role's placement wants the two replicas on the two nodes.
docker run -d --name "${name}-server" --hostname server --network "$name" --privileged --tmpfs /run --tmpfs /var/run \
  -p 127.0.0.1::6443 -e K3S_TOKEN="$token" "$image" \
  server --disable=traefik,servicelb,metrics-server,local-storage --tls-san 127.0.0.1 >/dev/null
docker run -d --name "${name}-agent" --hostname agent --network "$name" --privileged --tmpfs /run --tmpfs /var/run \
  -e K3S_TOKEN="$token" -e K3S_URL="https://${name}-server:6443" "$image" agent >/dev/null

port="$(docker port "${name}-server" 6443/tcp | head -n1 | sed 's/.*://')"
for _ in $(seq 60); do
  if docker exec "${name}-server" test -s /etc/rancher/k3s/k3s.yaml 2>/dev/null; then break; fi
  sleep 2
done
docker exec "${name}-server" cat /etc/rancher/k3s/k3s.yaml | sed "s#https://127.0.0.1:6443#https://127.0.0.1:${port}#" >"$KUBECONFIG"
for _ in $(seq 90); do
  ready="$(kubectl get nodes --no-headers 2>/dev/null | awk '$2 == "Ready"' | wc -l)"
  [ "$ready" -ge 2 ] && break
  sleep 2
done
[ "$ready" -ge 2 ] || fail "the two k3s nodes did not report Ready"
kubectl -n kube-system rollout status deployment/coredns --timeout=180s >/dev/null || fail "k3s's CoreDNS did not roll out"

apply() {
  log "Running the role's cluster DNS tasks $*"
  ANSIBLE_COLLECTIONS_PATH="${repo_root}/playbooks/collections:${ANSIBLE_COLLECTIONS_PATH:-}" \
    "$ansible_playbook" "$repo_root/tests/cluster_dns/apply.yml" -e "kubeconfig=$KUBECONFIG" \
    -e github_runner_cluster_dns_pass_delay=5 "$@" || fail "the role's cluster DNS tasks failed"
  kubectl -n kube-system rollout status deployment/coredns --timeout=180s >/dev/null || fail "CoreDNS did not roll out after the role's tasks"
}

kubectl run dnscheck --image="$busybox_image" --restart=Never --command -- sleep 3600 >/dev/null
kubectl wait --for=condition=Ready pod/dnscheck --timeout=180s >/dev/null || fail "the pod that resolves names did not start"

# The addresses a lookup of one type answers, one a line: the Address lines after the answer's Name line, which leaves out the server's own address. The trailing dot keeps the pod's search domains out of it. busybox exits non-zero for an answer with no records, which is one of the outcomes under test.
answers() {
  kubectl exec dnscheck -- nslookup -type="$1" "$2." 2>&1 | awk '/^Name:/ { named = 1; next } named && /^Address:/ { print $2 }' || true
}

# The cluster's DNS answers from its cache for up to 30 seconds (k3s's Corefile), and a new pod's first answers can come before the upstream ones, so each check reads until its answer holds or the tries run out.
expect() {
  local what="$1" type="$2" host="$3" want="$4" got=""
  for _ in $(seq 12); do
    got="$(answers "$type" "$host")"
    case "$want" in
      some) [ -n "$got" ] && { log "$what: $(echo "$got" | tr '\n' ' ')"; return 0; } ;;
      none) [ -z "$got" ] && { log "$what: no records"; return 0; } ;;
    esac
    sleep 5
  done
  fail "$what: expected $want, got: $(echo "$got" | tr '\n' ' ')"
}

apply
expect "$external A, filter on" A "$external" some
expect "$external AAAA, filter on" AAAA "$external" none
expect "$internal A, filter on" A "$internal" some

apply -e github_runner_cluster_dns_filter_external_aaaa=false
expect "$external AAAA, filter off" AAAA "$external" some
expect "$external A, filter off" A "$external" some
expect "$internal A, filter off" A "$internal" some

log "PASS"
