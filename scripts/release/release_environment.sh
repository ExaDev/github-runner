#!/usr/bin/env bash
# Sets up the `release` environment that holds the release's two private keys, and later removes the credential it replaces (docs/releases.md). An administrator of the repository runs it, with gh signed in, from a checkout of a branch that carries the signers file.
#
#   release_environment.sh set-up          Protects every release branch as main is, creates the environment for those branches alone, reads both back, and only then makes each key that is not stored yet. The signing key's public half is added to the signers file, which is then committed to every release branch. Safe to run again after a failure.
#   release_environment.sh retire-old-key  Removes the RELEASE_DEPLOY_KEY repository secret and its deploy key, once every release branch has released with the environment's.
#
# Any command that fails, and anything read back that is not as it should be, ends the run.
set -euo pipefail

repo=ExaDev/github-runner
api="repos/${repo}"
branches=(main 3.x)
signing_secret=RELEASE_SIGNING_KEY
push_secret=RELEASE_PUSH_KEY
push_key_title=release-environment
old_secret=RELEASE_DEPLOY_KEY
old_key_title=semantic-release
# As agent.py's RELEASE_SIGNERS, RELEASE_SIGNER and RELEASE_NAMESPACE have them.
signers="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)/roles/github_runner_cluster/files/release_signers"
signer=release@github-runner.exadev.com

fail() {
  echo "Stopped: $*" >&2
  exit 1
}

# What is in force on branch $1, whichever rulesets it comes from.
rules_of() {
  gh api "${api}/rules/branches/$1?per_page=100" | jq -cS 'map({type, parameters}) | sort_by(.type)'
}

protect() {
  local branch=$1 rulesets wanted found ids id bypass
  rulesets=$(gh api "${api}/rulesets?per_page=100")
  if [ "$branch" != main ] && [ "$(jq --arg name "$branch" 'map(select(.name == $name)) | length' <<< "$rulesets")" = 0 ]; then
    id=$(jq -r 'map(select(.name == "main")) | if length == 1 then .[0].id else error("there is not exactly one ruleset named main") end' <<< "$rulesets")
    gh api "${api}/rulesets/${id}" \
      | jq --arg name "$branch" '{name: $name, target, enforcement, bypass_actors, rules, conditions: {ref_name: {include: ["refs/heads/" + $name], exclude: []}}}' \
      | gh api --method POST "${api}/rulesets" --input - > /dev/null
  fi
  wanted=$(rules_of main)
  found=$(rules_of "$branch")
  for id in pull_request non_fast_forward deletion required_status_checks; do
    jq -e --arg type "$id" 'any(.type == $type)' <<< "$found" > /dev/null || fail "the rules in force on ${branch} have no ${id} rule, so its workflows must not reach the keys"
  done
  [ "$found" = "$wanted" ] || fail "the rules in force on ${branch} are not main's"
  # Whoever may bypass the rules can push a workflow that prints the keys. The release itself pushes with a deploy key.
  ids=$(gh api "${api}/rules/branches/${branch}?per_page=100" | jq -r 'map(.ruleset_id) | unique | .[]')
  for id in $ids; do
    bypass=$(gh api "${api}/rulesets/${id}" | jq -c '[.bypass_actors[] | [.actor_type, .bypass_mode]]')
    [ "$bypass" = '[["DeployKey","always"]]' ] || fail "ruleset ${id}, in force on ${branch}, may be bypassed by ${bypass}, where only deploy keys may"
  done
}

# How the release environment chooses what it admits: [protected branches, branch policies of its own], empty when there is no such environment.
admission() {
  gh api "${api}/environments?per_page=100" | jq -c '.environments[] | select(.name == "release") | .deployment_branch_policy | [.protected_branches, .custom_branch_policies]'
}

admit_release_branches() {
  local wanted policies name mode
  mode=$(admission)
  # Written only when it is not so already, since a write also resets every other setting of the environment.
  if [ "$mode" != '[false,true]' ]; then
    gh api --method PUT "${api}/environments/release" --input - > /dev/null <<< '{"deployment_branch_policy": {"protected_branches": false, "custom_branch_policies": true}}'
  fi
  policies=$(gh api "${api}/environments/release/deployment-branch-policies?per_page=100")
  for name in "${branches[@]}"; do
    if ! jq -e --arg name "$name" '.branch_policies | any(.name == $name and .type == "branch")' <<< "$policies" > /dev/null; then
      gh api --method POST "${api}/environments/release/deployment-branch-policies" -f "name=${name}" -f type=branch > /dev/null
    fi
  done
  mode=$(admission)
  [ "$mode" = '[false,true]' ] || fail "the release environment does not admit by its own branch policies"
  wanted=$(jq -cn '$ARGS.positional | map([., "branch"]) | sort' --args "${branches[@]}")
  policies=$(gh api "${api}/environments/release/deployment-branch-policies?per_page=100" | jq -c '[.branch_policies[] | [.name, .type]] | sort')
  [ "$policies" = "$wanted" ] || fail "the release environment admits ${policies}, where it must admit ${wanted}"
}

# Whether secret $1 is among those named by the rest of the arguments to `gh secret list`.
has_secret() {
  local name=$1 names
  shift
  names=$(gh secret list --repo "$repo" "$@" --json name --jq '.[].name') || fail "the secrets could not be listed"
  grep -Fqx "$name" <<< "$names"
}

set_up() {
  local name branch
  [ -f "$signers" ] || fail "${signers} is missing; run this from a checkout that carries it"
  for name in "$signing_secret" "$push_secret"; do
    if has_secret "$name"; then fail "${name} is a repository secret, which a workflow on any branch can read; delete it and make that key again"; fi
  done
  for branch in "${branches[@]}"; do protect "$branch"; done
  admit_release_branches
  echo "Protected ${branches[*]}, and the release environment admits them alone."

  key_dir=$(mktemp -d)
  trap 'rm -rf "${key_dir:?}"' EXIT
  if has_secret "$signing_secret" --env release; then
    echo "${signing_secret} is stored already."
  else
    ssh-keygen -q -t ed25519 -N '' -C github-runner-release -f "${key_dir}/signing"
    gh secret set "$signing_secret" --repo "$repo" --env release < "${key_dir}/signing"
    printf '%s namespaces="%s" %s\n' "$signer" "$signer" "$(cut -d ' ' -f 1,2 "${key_dir}/signing.pub")" >> "$signers"
    echo "Stored ${signing_secret} and added its public half to ${signers}: commit that file to every release branch."
  fi
  if has_secret "$push_secret" --env release; then
    echo "${push_secret} is stored already."
  else
    ssh-keygen -q -t ed25519 -N '' -C github-runner-release-push -f "${key_dir}/push"
    gh repo deploy-key add "${key_dir}/push.pub" --repo "$repo" --title "$push_key_title" --allow-write > /dev/null
    gh secret set "$push_secret" --repo "$repo" --env release < "${key_dir}/push"
    echo "Stored ${push_secret} and added its deploy key, ${push_key_title}."
  fi
}

# Prints file $2 of branch $1.
file_of() {
  gh api "${api}/contents/$2?ref=$1" --header 'Accept: application/vnd.github.raw+json'
}

retire_old_key() {
  local branch workflow version assets keys id
  has_secret "$push_secret" --env release || fail "${push_secret} is not a secret of the release environment"
  for branch in "${branches[@]}"; do
    workflow=$(file_of "$branch" .github/workflows/release.yml)
    if grep -Fq "$old_secret" <<< "$workflow" || ! grep -Fq "secrets.${push_secret}" <<< "$workflow"; then fail "the release workflow on ${branch} does not push with ${push_secret} alone"; fi
    # The version the branch's last release committed.
    version=$(file_of "$branch" galaxy.yml | sed -n 's/^version: //p')
    assets=$(gh release view "v${version}" --repo "$repo" --json assets --jq '.assets[].name')
    grep -Fqx "exadev-github_runner-${version}.tar.gz.sig" <<< "$assets" || fail "v${version}, the last release of ${branch}, is not signed, so it was not made with the environment's keys"
    echo "${branch} released v${version} with the environment's keys."
  done
  keys=$(gh api "${api}/keys?per_page=100")
  jq -e --arg title "$push_key_title" 'any(.title == $title and .last_used != null)' <<< "$keys" > /dev/null || fail "the deploy key ${push_key_title} has never been used"
  id=$(jq -r --arg title "$old_key_title" 'map(select(.title == $title)) | if length == 1 then .[0].id else error("there is not exactly one deploy key named " + $title) end' <<< "$keys")
  if has_secret "$old_secret"; then gh secret delete "$old_secret" --repo "$repo"; fi
  gh api --method DELETE "${api}/keys/${id}"
  echo "Removed the repository secret ${old_secret} and the deploy key ${old_key_title}."
}

case "${1:-}" in
  set-up) set_up ;;
  retire-old-key) retire_old_key ;;
  *) fail "usage: $0 set-up|retire-old-key" ;;
esac
