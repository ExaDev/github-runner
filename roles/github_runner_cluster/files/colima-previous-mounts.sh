#!/bin/bash
# Usage: colima-previous-mounts.sh PROFILE
#
# Restarts a Colima profile with the host folders its VM shared before the cluster role last changed them: the way back from tasks/colima_mounts.yml. The role writes them to previous-mounts-PROFILE beside this script before it stops the VM: the PATH the role finds colima and docker with on the first line (an SSH command's own often lacks Homebrew's), the profile's Colima home on the second (empty for Colima's own default), then each folder as `colima start --mount` takes it. The start writes them to the profile's configuration, so later starts keep them.
#
# It stops every container on the host at once. It drains nothing and asks no quorum guard, so on a node that runs work, or a server whose peers are not healthy, drain and check first. Exit status: 2 misuse or nothing saved, before anything is stopped; otherwise that of the stop or the start that failed, 0 when both worked.
set -eu

profile="${1:-}"
if [ -z "$profile" ]; then
  echo "usage: colima-previous-mounts.sh PROFILE" >&2
  exit 2
fi
here="$(cd "$(dirname "$0")" && pwd)"
saved="$here/previous-mounts-$profile"
if [ ! -s "$saved" ]; then
  echo "colima-previous-mounts[$profile]: $saved holds no folders to go back to; nothing was stopped" >&2
  exit 2
fi

refuse() {
  echo "colima-previous-mounts[$profile]: $1; nothing was stopped" >&2
  exit 2
}

mounts=()
{
  read -r saved_path || true
  read -r colima_home || true
  while IFS= read -r mount; do
    # The folder itself: without the quotes CSV puts round a path with a comma, and up to the colon before its place in the VM or its flag. Checked before anything stops, since a start Colima refuses would leave the node down, and one without the folder would leave an empty folder in its place.
    folder="$mount"
    case "$folder" in
      \"*\")
        folder="${folder#\"}"
        folder="${folder%\"}"
        folder="${folder//\"\"/\"}"
        ;;
    esac
    folder="${folder%%:*}"
    case "$folder" in
      none) ;;
      /*) [ -d "$folder" ] || refuse "$folder, one of the folders to go back to, is not a folder on this host" ;;
      *) refuse "$saved holds '$mount', which names no folder" ;;
    esac
    mounts+=(--mount "$mount")
  done
} <"$saved"
if [ "${#mounts[@]}" -eq 0 ]; then
  echo "colima-previous-mounts[$profile]: $saved names no folder; nothing was stopped" >&2
  exit 2
fi
export PATH="$saved_path"
if [ -n "$colima_home" ]; then
  export COLIMA_HOME="$colima_home"
fi

command -v colima >/dev/null || refuse "no colima on the PATH the role saved ($PATH)"

# The watchdog starts a stopped VM and acts on one whose Docker stops answering, so while this runs it is told to leave the profile alone, as tasks/runtime_hold.yml does, for an hour at most should this be cut off. What was there comes back afterwards, and a time a person set beyond that hour stays as it is.
hold="$here/../colima-watchdog-$profile/state/stopped-until"
if [ -d "$(dirname "$hold")" ]; then
  until=$(($(date +%s) + 3600))
  before="$(cat "$hold" 2>/dev/null || true)"
  case "$before" in
    '' | *[!0-9]*) longer=0 ;;
    *) longer=$((before > until)) ;;
  esac
  if [ "$longer" -eq 0 ]; then
    if [ -f "$hold" ]; then
      trap 'printf "%s\n" "$before" >"$hold"' EXIT
    else
      trap 'rm -f "$hold"' EXIT
    fi
    printf '%s\n' "$until" >"$hold.new"
    mv "$hold.new" "$hold"
  fi
fi

# With a configuration directory that holds no context, the stop leaves the user's current Docker context as it is.
DOCKER_CONFIG=/var/empty colima stop --profile "$profile"
bash "$here/colima-start.sh" "$profile" "${mounts[@]}"
