#!/usr/bin/env bash
# node-volume.sh [--check] IMAGE PROJECT VOLUME_KEY COMMAND ARGUMENTS: reads and writes files in the named volume PROJECT_VOLUME_KEY of a k3s node's Compose project, for the cluster role, which puts there everything a node's containers read at run time rather than bind-mounting it from the host: the entrypoint (node-files), the host's role directory (fleet-role) and the Headscale static pod's files (k3s-data). On a macOS host the Compose project directory is under the home directory the container VM shares over virtiofs, and a process that walks a path through a share that hangs waits in uninterruptible sleep for as long as it hangs, which a k3s container cannot be restarted out of; a named volume is on the VM's own disk.
#
# Every read and write runs in a throwaway container of IMAGE (the role's pinned tailscale image, whose busybox has the tools below) with the volume at /v and no network, removed when it ends; a file's content passes through standard input or output, never a command line, and is replaced by a rename, so a reader (a running entrypoint's shell, kubelet's static pod source) finds the old file or the new one, never part of one. IMAGE is pulled when the engine does not have it. A volume a write creates carries the labels Compose puts on the volumes it creates (com.docker.compose.project=PROJECT, com.docker.compose.volume=VOLUME_KEY), so Compose adopts it without warning; a read of a volume that does not exist reads as no file and creates nothing.
#
# Commands, PATH relative to the volume's root, each of which, when it changes something, prints one line per change ("write PATH", "remove PATH"), and under --check prints the same lines and changes nothing:
#
# - read PATH prints the file, with exit status 3 when there is no such file.
# - put PATH MODE makes the file hold the value of the environment variable NODE_VOLUME_VALUE and a newline, with MODE. The value is not an argument because Ansible's script module, which runs this script, replaces every occurrence of the script's name in its arguments with the path it uploaded it to.
# - copy SOURCE PATH MODE makes the file hold what the host file SOURCE holds, with MODE.
# - sync DIRECTORY PATH DIR_MODE makes the directory PATH (created with DIR_MODE) hold exactly the regular files of the host directory DIRECTORY, each with its content and mode.
# - remove PATH removes the file.
#
# Exit status: 0 done, 1 docker failed (its own message on standard error), 2 bad usage, 3 read found no file.
# shellcheck disable=SC2016 # The single-quoted scripts are run by the shell in the throwaway container, which expands them.
set -euo pipefail

check=0
if [ "${1:-}" = --check ]; then
  check=1
  shift
fi
if [ $# -lt 4 ]; then
  echo "usage: node-volume.sh [--check] IMAGE PROJECT VOLUME_KEY read|put|copy|sync|remove ARGUMENTS" >&2
  exit 2
fi
image=$1 project=$2 volume_key=$3 command=$4
shift 4
volume="${project}_${volume_key}"

volume_exists() {
  docker volume ls --quiet --filter "name=${volume}" | grep -Fx -- "$volume" > /dev/null
}

# Runs the shell script $1 in a throwaway container with the volume at /v, passing the rest as its arguments and this script's standard input as its own.
in_volume() {
  local script=$1
  shift
  if ! docker image inspect "$image" > /dev/null 2>&1; then
    docker pull --quiet "$image" > /dev/null
  fi
  docker run --rm --interactive --network none --entrypoint /bin/sh --volume "${volume}:/v" "$image" -c "$script" node-volume "$@"
}

ensure_volume() {
  volume_exists || docker volume create --label "com.docker.compose.project=${project}" --label "com.docker.compose.volume=${volume_key}" "$volume" > /dev/null
}

# The SHA-1 of a host file's content, and its mode in octal without the type bits, on macOS and Linux alike (their stat and checksum commands differ; perl, which the role already needs, has both in its core).
host_sha1() {
  perl -MDigest::SHA -e 'print Digest::SHA->new(1)->addfile($ARGV[0])->hexdigest, "\n"' "$1"
}

host_mode() {
  perl -e 'printf "%o\n", (stat $ARGV[0])[2] & 07777' "$1"
}

# Prints the SHA-1 and the octal mode of the file PATH in the volume, or nothing when it has none.
volume_sum() {
  volume_exists || return 0
  in_volume 'set -eu; [ -f "/v/$1" ] || exit 0; sum=$(sha1sum < "/v/$1"); mode=$(stat -c %a "/v/$1"); echo "${sum%% *} ${mode}"' "$1" < /dev/null
}

# Assigned before they are printed, so that set -e fails the script on a failure of either rather than printing an empty field.
host_sum() {
  local sum mode
  sum=$(host_sha1 "$1")
  mode=$(host_mode "$1")
  echo "${sum} ${mode}"
}

# Writes standard input to the file $1 (mode $2, its directory created with mode $3 when missing) through a file beside it and a rename.
volume_write() {
  ensure_volume
  in_volume 'set -eu; target="/v/$1"; dir=${target%/*}; if [ ! -d "$dir" ]; then mkdir -p "$dir"; chmod "$3" "$dir"; fi; staged="$dir/.${target##*/}.node-volume"; cat > "$staged"; chmod "$2" "$staged"; mv -f "$staged" "$target"' "$1" "$2" "$3"
}

# Writes the file $1 from standard input, already known as $4 (SHA-1 and mode), when its SHA-1 and mode in the volume differ.
write_if_changed() {
  local path=$1 mode=$2 dir_mode=$3 wanted=$4 current
  current=$(volume_sum "$path")
  [ "$current" != "$wanted" ] || return 0
  echo "write $path"
  [ "$check" = 0 ] || return 0
  volume_write "$path" "$mode" "$dir_mode"
}

case "$command" in
  read)
    [ $# -eq 1 ] || { echo "usage: node-volume.sh IMAGE PROJECT VOLUME_KEY read PATH" >&2; exit 2; }
    volume_exists || exit 3
    in_volume '[ -f "/v/$1" ] || exit 3; cat "/v/$1"' "$1"
    ;;
  put)
    [ $# -eq 2 ] || { echo "usage: NODE_VOLUME_VALUE=VALUE node-volume.sh IMAGE PROJECT VOLUME_KEY put PATH MODE" >&2; exit 2; }
    [ -n "${NODE_VOLUME_VALUE+set}" ] || { echo "node-volume.sh: put takes the file's content from NODE_VOLUME_VALUE, which is not set" >&2; exit 2; }
    staged=$(mktemp)
    trap 'rm -f "$staged"' EXIT
    printf '%s\n' "$NODE_VOLUME_VALUE" > "$staged"
    chmod "$2" "$staged"
    wanted=$(host_sum "$staged")
    write_if_changed "$1" "$2" 0755 "$wanted" < "$staged"
    ;;
  copy)
    [ $# -eq 3 ] || { echo "usage: node-volume.sh IMAGE PROJECT VOLUME_KEY copy SOURCE PATH MODE" >&2; exit 2; }
    # Under --check the step that would stage SOURCE may not have run, so a missing one is reported as the write it would lead to.
    if [ "$check" = 1 ] && [ ! -f "$1" ]; then
      echo "write $2"
      exit 0
    fi
    wanted="$(host_sha1 "$1") $3"
    write_if_changed "$2" "$3" 0755 "$wanted" < "$1"
    ;;
  sync)
    [ $# -eq 3 ] || { echo "usage: node-volume.sh IMAGE PROJECT VOLUME_KEY sync DIRECTORY PATH DIR_MODE" >&2; exit 2; }
    source_dir=$1 path=$2 dir_mode=$3
    for file in "$source_dir"/* "$source_dir"/.[!.]*; do
      [ -f "$file" ] || continue
      mode=$(host_mode "$file")
      wanted=$(host_sum "$file")
      write_if_changed "$path/${file##*/}" "$mode" "$dir_mode" "$wanted" < "$file"
    done
    if volume_exists; then
      while IFS= read -r name; do
        [ -n "$name" ] && [ ! -f "$source_dir/$name" ] || continue
        echo "remove $path/$name"
        [ "$check" = 0 ] || continue
        in_volume 'rm -f "/v/$1"' "$path/$name" < /dev/null
      done < <(in_volume '[ -d "/v/$1" ] || exit 0; cd "/v/$1"; for f in * .[!.]*; do [ -f "$f" ] && printf "%s\n" "$f"; done; exit 0' "$path" < /dev/null)
    fi
    ;;
  remove)
    [ $# -eq 1 ] || { echo "usage: node-volume.sh IMAGE PROJECT VOLUME_KEY remove PATH" >&2; exit 2; }
    [ -n "$(volume_sum "$1")" ] || exit 0
    echo "remove $1"
    [ "$check" = 0 ] || exit 0
    in_volume 'rm -f "/v/$1"' "$1" < /dev/null
    ;;
  *)
    echo "node-volume.sh: unknown command $command" >&2
    exit 2
    ;;
esac
