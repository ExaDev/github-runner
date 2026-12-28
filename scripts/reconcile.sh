#!/usr/bin/env bash
# One pass of the in-cluster reconciler (reconciler/Dockerfile, roles/github_runner_arc/templates/reconciler.yaml.j2, docs/reconciler.md). It fetches the configured branch of a fleet's inventory repository, and when the commit or the mode differs from the last successful pass, or that pass is older than RECONCILE_RESYNC_SECONDS, installs the collections the repository pins and runs its playbook as the configured inventory host over a local connection, with the kubeconfig empty so every Kubernetes call goes through the pod's ServiceAccount. Each attempt is recorded in the status ConfigMap's status.json: the commit, whether it was a check run, the result (succeeded, failed or fetch-failed), the playbook, the host and the start and finish times in epoch seconds. A pass stopped by SIGTERM (the Job's deadline) stops the playbook, records the attempt as failed and gives back the deploy lock the playbook took, so the next pass is not refused by a dead one's lock. Exits non-zero when the fetch or the playbook fails or the pass is stopped, so the Job fails visibly; a skipped pass exits 0 and records nothing.
#
# Settings, from the environment: RECONCILE_REPOSITORY (the git URL), RECONCILE_BRANCH, RECONCILE_PLAYBOOK (a path in the repository), RECONCILE_LIMIT (the inventory host the play runs as), RECONCILE_INVENTORY (optional; without it the repository's ansible.cfg decides), RECONCILE_REQUIREMENTS (default requirements.yml), RECONCILE_RESYNC_SECONDS, RECONCILE_CHECK_MODE (true runs the playbook with --check), RECONCILE_NAMESPACE and RECONCILE_STATUS_CONFIGMAP (where the status is kept), RECONCILE_LOCK_NAMESPACE and RECONCILE_LOCK_NAME (the deploy lock's Lease), RECONCILE_LOCK_SCRIPT (default /app/deploy-lock.sh), and RECONCILE_GIT_KEY_DIR (default /var/run/reconciler-git; when it holds ssh-privatekey and known_hosts, git uses that deploy key and only those host keys). The 1Password adapter reads OP_SERVICE_ACCOUNT_TOKEN from the environment itself.
set -euo pipefail

fail() { echo "reconcile: $*" >&2; exit 2; }

for name in RECONCILE_REPOSITORY RECONCILE_BRANCH RECONCILE_PLAYBOOK RECONCILE_LIMIT RECONCILE_RESYNC_SECONDS RECONCILE_NAMESPACE RECONCILE_STATUS_CONFIGMAP RECONCILE_LOCK_NAMESPACE RECONCILE_LOCK_NAME; do
  [ -n "${!name:-}" ] || fail "$name is not set"
done
[[ "$RECONCILE_RESYNC_SECONDS" =~ ^[0-9]+$ ]] || fail "RECONCILE_RESYNC_SECONDS must be a whole number of seconds, not '$RECONCILE_RESYNC_SECONDS'"
check_mode="${RECONCILE_CHECK_MODE:-false}"
case "$check_mode" in true | false) ;; *) fail "RECONCILE_CHECK_MODE must be true or false, not '$check_mode'" ;; esac
requirements="${RECONCILE_REQUIREMENTS:-requirements.yml}"
key_dir="${RECONCILE_GIT_KEY_DIR:-/var/run/reconciler-git}"
lock_script="${RECONCILE_LOCK_SCRIPT:-/app/deploy-lock.sh}"

work="$(mktemp -d "${TMPDIR:-/tmp}/reconcile.XXXXXX")"
trap 'rm -rf "$work"' EXIT

# Writes one attempt to the status ConfigMap. The ConfigMap is created empty by the role, and the ServiceAccount may only get and patch it.
record() {
  local result="$1" commit="$2" started="$3"
  local status
  status="$(jq -cn --arg commit "$commit" --argjson check_mode "$check_mode" --arg result "$result" --arg playbook "$RECONCILE_PLAYBOOK" --arg limit "$RECONCILE_LIMIT" --argjson started "$started" --argjson finished "$(date +%s)" \
    '{commit: $commit, check_mode: $check_mode, result: $result, playbook: $playbook, limit: $limit, started: $started, finished: $finished}')"
  kubectl patch configmap "$RECONCILE_STATUS_CONFIGMAP" -n "$RECONCILE_NAMESPACE" --type merge -p "$(jq -cn --arg status "$status" '{data: {"status.json": $status}}')" > /dev/null
}

started="$(date +%s)"

# ssh refuses a private key others can read, and a Secret volume's file is the kubelet's to own, so the key is used from a copy only this user can read.
if [ -f "$key_dir/ssh-privatekey" ]; then
  install -m 0600 "$key_dir/ssh-privatekey" "$work/deploy-key"
  export GIT_SSH_COMMAND="ssh -i $work/deploy-key -o IdentitiesOnly=yes -o StrictHostKeyChecking=yes -o UserKnownHostsFile=$key_dir/known_hosts"
fi

checkout="$work/repository"
if ! git clone --quiet --depth 1 --branch "$RECONCILE_BRANCH" --single-branch "$RECONCILE_REPOSITORY" "$checkout"; then
  record fetch-failed "" "$started"
  echo "reconcile: could not fetch $RECONCILE_BRANCH of $RECONCILE_REPOSITORY" >&2
  exit 1
fi
commit="$(git -C "$checkout" rev-parse HEAD)"

previous="$(kubectl get configmap "$RECONCILE_STATUS_CONFIGMAP" -n "$RECONCILE_NAMESPACE" -o 'jsonpath={.data.status\.json}')"
if [ -n "$previous" ] && jq -e --arg commit "$commit" --argjson check_mode "$check_mode" --argjson now "$started" --argjson resync "$RECONCILE_RESYNC_SECONDS" \
  '.commit == $commit and .check_mode == $check_mode and .result == "succeeded" and ($now - .finished) < $resync' <<< "$previous" > /dev/null; then
  echo "reconcile: $commit already applied; next resync after $RECONCILE_RESYNC_SECONDS seconds"
  exit 0
fi

# Everything the playbook needs that is not in the repository is set here: the host's own variables still come from the inventory.
python="$(command -v python3)"
# The run's name in the deploy lock is chosen here rather than by the role (an extra variable outranks its set_fact), so a stopped pass can give the lock back.
lock_run="reconciler-$started-$RANDOM$RANDOM"
jq -n --arg limit "$RECONCILE_LIMIT" --arg python "$python" --arg run "$lock_run" '{
  github_runner_arc_deploy_lock_run: $run,
  ansible_connection: "local",
  ansible_python_interpreter: $python,
  github_runner_arc_hosts: $limit,
  github_runner_arc_kubeconfig_path: "",
  github_runner_arc_reconciler_running: true,
  github_runner_secrets_onepassword_ssh_host: ""
}' > "$work/extra-vars.json"

arguments=("$RECONCILE_PLAYBOOK" --limit "$RECONCILE_LIMIT" -e "@$work/extra-vars.json")
[ -z "${RECONCILE_INVENTORY:-}" ] || arguments+=(-i "$RECONCILE_INVENTORY")
[ "$check_mode" = false ] || arguments+=(--check)

export ANSIBLE_COLLECTIONS_PATH="$work/collections"
cd "$checkout"
echo "reconcile: applying $commit with $RECONCILE_PLAYBOOK as $RECONCILE_LIMIT (check mode: $check_mode)"
# --no-cache: ansible-core's Galaxy response cache can keep an empty entry for a retried request and fail the install (bootstrap.sh gives the detail).
apply() {
  ansible-galaxy collection install --no-cache -r "$requirements" -p "$ANSIBLE_COLLECTIONS_PATH" && ansible-playbook "${arguments[@]}"
}

# Seconds the playbook's processes get to end after SIGTERM before they are killed, inside the pod's 30 second grace period.
stop_grace=10

stopped() {
  trap '' TERM
  local child=$!
  # The whole process group: ansible forks workers, which must not keep changing the cluster once the lock is free.
  kill -TERM -- "-$child" 2> /dev/null || true
  for ((waited = 0; waited < stop_grace; waited++)); do
    kill -0 -- "-$child" 2> /dev/null || break
    sleep 1
  done
  kill -KILL -- "-$child" 2> /dev/null || true
  record failed "$commit" "$started"
  # A check run takes no lock. The release refuses, changing nothing, when the pass was stopped before taking it.
  if [ "$check_mode" = false ]; then
    "$lock_script" release "$RECONCILE_LOCK_NAMESPACE" "$RECONCILE_LOCK_NAME" "$lock_run" "$RECONCILE_LIMIT" || echo "reconcile: this pass held no deploy lock to give back" >&2
  fi
  echo "reconcile: stopped while applying $commit" >&2
  exit 143
}

# Set before the playbook starts, so a stop can never arrive between its start and the trap.
trap stopped TERM
# Job control puts the playbook in its own process group, and running it in the background lets the trap run while it does.
set -m
apply &
child=$!
set +m
if wait "$child"; then
  record succeeded "$commit" "$started"
else
  record failed "$commit" "$started"
  echo "reconcile: $commit failed" >&2
  exit 1
fi
