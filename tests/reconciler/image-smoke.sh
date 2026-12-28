#!/usr/bin/env bash
# Runs what the reconciler's pod runs, from the image as built (reconciler/Dockerfile), with nothing that reaches a cluster or a repository: the tools the playbook needs on its control node are present (ansible-core with the Kubernetes Python client, helm with its diff plugin, kubectl, git with ssh, openssl, jq and the 1Password CLI), and one real pass of scripts/reconcile.sh, on a read-only root filesystem as the pod has, fetches a repository through a git stand-in, installs its (empty) collection requirements and runs its playbook with the image's own Ansible as the configured inventory host over a local connection, then records success through a kubectl stand-in. Needs only Docker.
#
# Usage: tests/reconciler/image-smoke.sh <image>   (the image must already be built)
set -euo pipefail

image="${1:?usage: image-smoke.sh <image>}"
work="$(mktemp -d "${TMPDIR:-/tmp}/reconciler-image.XXXXXX")"
trap 'rm -rf "$work"' EXIT

docker run --rm --entrypoint bash "$image" -c '
  set -euo pipefail
  for tool in ansible-playbook ansible-galaxy helm kubectl git ssh openssl jq op python3; do command -v "$tool" > /dev/null; done
  python3 -c "import kubernetes, jsonpatch, yaml"
  op --version > /dev/null
  # ssh refuses to start for a uid with no passwd entry, which would fail every fetch with a deploy key.
  ssh -G github.com > /dev/null
  test -x /app/reconcile.sh && test -x /app/deploy-lock.sh
  # Without it every pass upgrades every Helm release, changed or not.
  helm diff version > /dev/null'

# The fleet repository the git stand-in "clones": an inventory with the host the pass runs as, and a playbook that fails unless it runs there locally, with the Kubernetes client importable by the interpreter the pass chose and the kubeconfig left empty.
mkdir -p "$work/stand-ins" "$work/repository"
cat > "$work/repository/inventory.yml" << 'EOF'
all:
  hosts:
    arc-host:
      ansible_host: arc-host.invalid
EOF
cat > "$work/repository/arc.yml" << 'EOF'
- name: Stand in for a fleet's ARC playbook
  hosts: "{{ github_runner_arc_hosts }}"
  gather_facts: false
  tasks:
    - name: Run as the inventory host, locally, through the in-cluster account
      ansible.builtin.assert:
        that:
          - inventory_hostname == 'arc-host'
          - ansible_connection == 'local'
          - github_runner_arc_kubeconfig_path == ''
          - github_runner_arc_reconciler_running | bool
    - name: Import the Kubernetes client with the interpreter modules run under
      ansible.builtin.command: "{{ ansible_python_interpreter }} -c 'import kubernetes'"
      changed_when: false
EOF
printf 'collections: []\n' > "$work/repository/requirements.yml"
cat > "$work/stand-ins/git" << 'EOF'
#!/bin/sh
case "$1" in
  clone) for last in "$@"; do :; done; cp -R /repository "$last" ;;
  -C) echo 0123456789abcdef0123456789abcdef01234567 ;;
  *) exit 2 ;;
esac
EOF
cat > "$work/stand-ins/kubectl" << 'EOF'
#!/bin/sh
case "$1" in
  get) cat /state/status.json 2> /dev/null || true ;;
  patch) for last in "$@"; do :; done; printf '%s' "$last" > /state/patch.json ;;
  *) exit 2 ;;
esac
EOF
chmod 755 "$work/stand-ins/git" "$work/stand-ins/kubectl" "$work"
mkdir -m 777 "$work/state"
chmod -R a+rX "$work/repository"

docker run --rm --read-only --tmpfs /tmp:exec \
  -v "$work/stand-ins:/stand-ins:ro" -v "$work/repository:/repository:ro" -v "$work/state:/state" \
  -e PATH="/stand-ins:/opt/ansible/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin" \
  -e HOME=/tmp -e TMPDIR=/tmp \
  -e RECONCILE_REPOSITORY=git@github.com:example/fleet.git -e RECONCILE_BRANCH=main -e RECONCILE_PLAYBOOK=arc.yml \
  -e RECONCILE_LIMIT=arc-host -e RECONCILE_INVENTORY=inventory.yml -e RECONCILE_RESYNC_SECONDS=3600 -e RECONCILE_CHECK_MODE=false \
  -e RECONCILE_NAMESPACE=github-runner-platform -e RECONCILE_STATUS_CONFIGMAP=reconciler-status \
  -e RECONCILE_LOCK_NAMESPACE=kube-system -e RECONCILE_LOCK_NAME=github-runner-arc-deploy \
  "$image"

jq -e '.data["status.json"] | fromjson | .result == "succeeded" and .commit == "0123456789abcdef0123456789abcdef01234567"' "$work/state/patch.json" > /dev/null
echo "reconciler image smoke test passed"
