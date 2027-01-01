#!/usr/bin/env bash
# Sets up the `release` environment that holds the release's two private keys, in place of the repository secret the release once pushed with (docs/releases.md). An administrator of the repository runs it, with gh signed in, from a checkout of a branch that carries the signers file.
#
#   release_environment.sh set-up  Protects every release branch as main is, creates the environment for those branches alone, and reads both back. Then it makes the two key pairs, stores the push key, and adds the signing key's public half to the signers file, which is to be committed to every release branch.
#   release_environment.sh finish  Once every release branch carries that file and a workflow that names the new push key alone, removes the old push credential, and only then stores the signing key: until then, code that ran beside the old credential could have a release branch hand the signing key over.
#
# Any command that fails, and anything read back that is not as it should be, ends the run. Either can be run again after that: a private key stays in key_dir, for its owner alone to read, until it is stored, and what is there already is used and not made again.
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
key_dir="${XDG_STATE_HOME:-${HOME}/.local/state}/github-runner-release"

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

# Makes the key pair $1 in key_dir, with comment $2, unless it is there. The private half gets its name last, so a pair under its own name is whole.
make_pair() {
  [ ! -f "${key_dir}/$1" ] || return 0
  rm -f "${key_dir:?}/$1".*
  ssh-keygen -q -t ed25519 -N '' -C "$2" -f "${key_dir}/$1.new"
  mv "${key_dir}/$1.new.pub" "${key_dir}/$1.pub"
  mv "${key_dir}/$1.new" "${key_dir}/$1"
}

# The type and base64 of the public half of pair $1, without its comment.
public_half() {
  cut -d ' ' -f 1,2 "${key_dir}/$1.pub"
}

check_environment() {
  local name branch
  for name in "$signing_secret" "$push_secret"; do
    if has_secret "$name"; then fail "${name} is a repository secret, which a workflow on any branch can read; delete it and make that key again"; fi
  done
  for branch in "${branches[@]}"; do protect "$branch"; done
  admit_release_branches
  echo "${branches[*]} are protected, and the release environment admits them alone."
}

# The ids of the deploy keys titled $1, except one whose key is $2.
deploy_keys() {
  gh api "${api}/keys?per_page=100" | jq -r --arg title "$1" --arg key "${2:-}" '.[] | select(.title == $title and (.key | split(" ")[0:2] | join(" ")) != $key) | .id'
}

store_push_key() {
  local id keys public
  # The pair is removed once it is stored, so without it a stored secret and its deploy key are both there.
  if [ ! -f "${key_dir}/push" ] && has_secret "$push_secret" --env release && [ -n "$(deploy_keys "$push_key_title")" ]; then
    echo "${push_secret} is stored already."
    return
  fi
  make_pair push github-runner-release-push
  public=$(public_half push)
  # One whose private half is not here was never stored, or is about to be replaced.
  keys=$(deploy_keys "$push_key_title" "$public")
  for id in $keys; do gh api --method DELETE "${api}/keys/${id}"; done
  if [ -z "$(deploy_keys "$push_key_title")" ]; then
    gh repo deploy-key add "${key_dir}/push.pub" --repo "$repo" --title "$push_key_title" --allow-write > /dev/null
  fi
  gh secret set "$push_secret" --repo "$repo" --env release < "${key_dir}/push"
  rm "${key_dir}/push" "${key_dir}/push.pub"
  echo "Stored ${push_secret}, whose deploy key is ${push_key_title}."
}

set_up() {
  local line
  [ -f "$signers" ] || fail "${signers} is missing; run this from a checkout that carries it"
  check_environment
  (umask 077 && mkdir -p "$key_dir")
  chmod 700 "$key_dir"
  store_push_key
  if [ ! -f "${key_dir}/signing" ]; then
    if has_secret "$signing_secret" --env release; then
      echo "${signing_secret} is stored already."
      return
    fi
    if grep -q "^${signer} " "$signers"; then fail "${signers} names a signing key whose private half is neither stored nor in ${key_dir}; remove that line to have another made"; fi
  fi
  make_pair signing github-runner-release
  line="${signer} namespaces=\"${signer}\" $(public_half signing)"
  if ! grep -Fqx "$line" "$signers"; then printf '%s\n' "$line" >> "$signers"; fi
  echo "The signing key's public half is in ${signers}: commit that file to every release branch. Its private half waits in ${key_dir} for \`$0 finish\`."
}

# Prints file $2 of branch $1.
file_of() {
  gh api "${api}/contents/$2?ref=$1" --header 'Accept: application/vnd.github.raw+json'
}

finish() {
  local branch workflow committed ids id others
  check_environment
  has_secret "$push_secret" --env release || fail "${push_secret} is not a secret of the release environment; run $0 set-up"
  [ -n "$(deploy_keys "$push_key_title")" ] || fail "there is no deploy key ${push_key_title}; run $0 set-up"
  if [ ! -f "${key_dir}/signing" ] && ! has_secret "$signing_secret" --env release; then fail "the signing key is neither stored nor in ${key_dir}; run $0 set-up"; fi
  for branch in "${branches[@]}"; do
    workflow=$(file_of "$branch" .github/workflows/release.yml)
    if grep -Fq "$old_secret" <<< "$workflow" || ! grep -Fq "secrets.${push_secret}" <<< "$workflow"; then fail "the release workflow on ${branch} does not push with ${push_secret} alone; merge its pull request first"; fi
    if [ -f "${key_dir}/signing" ]; then
      committed=$(file_of "$branch" roles/github_runner_cluster/files/release_signers)
      grep -Fqx "${signer} namespaces=\"${signer}\" $(public_half signing)" <<< "$committed" || fail "the signers file on ${branch} lacks the signing key's public half; commit it there first"
    fi
  done

  if has_secret "$old_secret"; then gh secret delete "$old_secret" --repo "$repo"; fi
  ids=$(deploy_keys "$old_key_title")
  for id in $ids; do gh api --method DELETE "${api}/keys/${id}"; done
  if has_secret "$old_secret"; then fail "${old_secret} is still a repository secret"; fi
  others=$(gh api "${api}/keys?per_page=100" | jq -r --arg title "$push_key_title" '[.[] | select((.read_only | not) and .title != $title) | .title] | join(", ")')
  [ -z "$others" ] || fail "these deploy keys can push past the release branches' rules too: ${others}; remove them or make them read-only"
  echo "The release environment's push key is the only one left."

  if [ -f "${key_dir}/signing" ]; then
    gh secret set "$signing_secret" --repo "$repo" --env release < "${key_dir}/signing"
    rm "${key_dir}/signing" "${key_dir}/signing.pub"
  fi
  echo "${signing_secret} is stored. Run each release branch's last release again, which stopped for want of it."
}

case "${1:-}" in
  set-up) set_up ;;
  finish) finish ;;
  *) fail "usage: $0 set-up|finish" ;;
esac
