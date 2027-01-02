#!/usr/bin/env bash
# The release workflow's publish job, in three steps: `commit` makes the release commit and tag in this checkout, `push` pushes them with the release's deploy key, and `release` makes the GitHub Release. The job holds that key, so nothing runs in it but git, gh and this repository's own scripts.
#
# The job can be run again after a failure at any point. A release that was pushed is not committed again, and one whose branch has moved on since the run started is left to that branch's own later run.
set -euo pipefail

tag="v${VERSION}"
archive="exadev-github_runner-${VERSION}.tar.gz"
# The files a release changes: the changelog, and those stamp_version.py stamps.
files=(CHANGELOG.md galaxy.yml roles/github_runner_arc/defaults/main.yml roles/github_runner_cluster/defaults/main.yml)
notes="${RUNNER_TEMP}/release-plan/notes.md"
assets="${RUNNER_TEMP}/release-assets"
state="${RUNNER_TEMP}/release-state"

fail() {
  echo "Not released: $*" >&2
  exit 1
}

commit() {
  local here head channel identity
  here=$(dirname "$0")
  mkdir "$assets"
  cp "${RUNNER_TEMP}/release-archive/${archive}" "${RUNNER_TEMP}/release-signature/${archive}.sig" "$assets"
  python3 "${here}/sign_release.py" verify "${assets}/${archive}"

  if [ -n "$(git ls-remote origin "refs/tags/${tag}")" ]; then
    git fetch --quiet --depth=2 origin "refs/tags/${tag}"
    [ "$(git rev-parse 'FETCH_HEAD^{commit}^')" = "$GITHUB_SHA" ] || fail "${tag} is already the release of another commit"
    echo "${tag} was pushed by an earlier attempt of this run."
    echo pushed > "$state"
  else
    head=$(git ls-remote origin "refs/heads/${GITHUB_REF_NAME}" | cut -f 1)
    if [ "$head" != "$GITHUB_SHA" ]; then
      echo "${GITHUB_REF_NAME} has moved on to ${head}, whose own run makes the release."
      echo superseded > "$state"
      echo "published=false" >> "$GITHUB_OUTPUT"
      return
    fi
    python3 "${here}/prepare_release.py" "$VERSION" "$notes"
    git add -- "${files[@]}"
    identity=(-c user.name=semantic-release-bot -c user.email=semantic-release-bot@martynus.net)
    git "${identity[@]}" commit --quiet --message "chore(release): ${VERSION} [skip ci]"
    git tag "$tag"
    # semantic-release reads the channel a tag was released to from this note: main's is the default one, a maintenance line's has its name.
    if [ "$GITHUB_REF_NAME" = main ]; then channel=null; else channel="\"${GITHUB_REF_NAME}\""; fi
    git "${identity[@]}" notes --ref "semantic-release-${tag}" add --message "{\"channels\":[${channel}]}" "$tag"
    echo committed > "$state"
  fi
  echo "published=true" >> "$GITHUB_OUTPUT"
}

push() {
  local ssh_dir
  [ "$(cat "$state")" = committed ] || return 0
  [ -n "$RELEASE_PUSH_KEY" ] || fail "RELEASE_PUSH_KEY is not a secret of the release environment (docs/releases.md)"
  ssh_dir=$(mktemp -d)
  # shellcheck disable=SC2064 # The directory's name is settled now.
  trap "rm -rf '${ssh_dir:?}'" EXIT
  (umask 077 && printf '%s\n' "$RELEASE_PUSH_KEY" > "${ssh_dir}/key")
  gh api meta --jq '.ssh_keys[] | "github.com " + .' > "${ssh_dir}/known_hosts"
  # All or none of them, so that no tag is left without its commit.
  GIT_SSH_COMMAND="ssh -i ${ssh_dir}/key -o IdentitiesOnly=yes -o StrictHostKeyChecking=yes -o UserKnownHostsFile=${ssh_dir}/known_hosts" \
    git push --atomic "git@github.com:${GITHUB_REPOSITORY}.git" "HEAD:refs/heads/${GITHUB_REF_NAME}" "refs/tags/${tag}" "refs/notes/semantic-release-${tag}"
}

# The releases of this tag, drafts included, which GitHub's read of a release by its tag leaves out.
releases_of_tag() {
  gh api "repos/${GITHUB_REPOSITORY}/releases?per_page=100" | jq -c --arg tag "$tag" 'map(select(.tag_name == $tag))'
}

release() {
  local latest=false found drafts id wanted held
  [ "$(cat "$state")" != superseded ] || return 0
  found=$(releases_of_tag)
  # gh uploads to a draft and publishes it last, so a draft is what an earlier attempt left when it was cut off.
  drafts=$(jq -r '.[] | select(.draft) | .id' <<< "$found")
  for id in $drafts; do gh api --method DELETE "repos/${GITHUB_REPOSITORY}/releases/${id}"; done
  if jq -e 'all(.draft)' <<< "$found" > /dev/null; then
    if [ "$GITHUB_REF_NAME" = main ]; then latest=true; fi
    gh release create "$tag" --verify-tag --title "$tag" --notes-file "$notes" "--latest=${latest}" \
      "${assets}/${archive}#Ansible collection tarball" "${assets}/${archive}.sig#Signature of the Ansible collection tarball"
  fi
  # The job succeeds only on a published release that holds both files as they were signed.
  wanted=$(cd "$assets" && sha256sum "$archive" "${archive}.sig" | sed -E 's/^([0-9a-f]+) +(.*)$/\2 sha256:\1/' | sort)
  held=$(releases_of_tag | jq -r '.[] | select(.draft | not) | .assets[] | select(.state == "uploaded") | "\(.name) \(.digest)"' | sort)
  [ "$held" = "$wanted" ] || fail "the published release ${tag} does not hold the archive and its signature as they were signed; it holds: ${held:-nothing}"
}

case "${1:-}" in
  commit) commit ;;
  push) push ;;
  release) release ;;
  *) fail "usage: $0 commit|push|release" ;;
esac
