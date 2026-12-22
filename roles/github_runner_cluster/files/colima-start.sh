#!/bin/bash
# Starts a Colima profile, after ending a network bridge that a killed VM of the same profile left behind. Every start the cluster role makes or installs goes through it: its own tasks, the launchd job and the watchdog.
#
# Usage: colima-start.sh PROFILE [ARGUMENT...]          runs `colima start --profile PROFILE --activate=false ARGUMENT...`, whose exit status is this script's
#        colima-start.sh --being-started PROFILE        exits 0 while another start of the profile runs and 1 otherwise, and starts nothing
#
# A profile with a network address reaches the network through socket_vmnet, which Colima runs as root and ends when the profile stops. A VM and a Colima daemon that are killed leave it running. It keeps its pid file locked, so the bridge of the next start exits, and Colima then starts the VM without its address, with a warning only.
#
# The bridge is ended only when all of these hold, and the profile is started whatever they say:
# 1. the profile's VM does not run: neither pid file of its Lima instance names a live process (colima_vm.pl, beside this script), and no Lima host agent of that instance runs;
# 2. no other start of the profile is under way, whose bridge runs before its VM does;
# 3. the process its pid file names is a socket_vmnet whose socket, its last argument, is this profile's. A pid file left from before a reboot can name anything.
#
# It is ended with the one command Colima's own sudoers entry lets the user run without a password, `/usr/bin/pkill -F` on a pid file in /opt/colima/run. What it does to the bridge is written to standard error.
#
# Settings come from the environment: COLIMA_HOME (~/.colima without it), COLIMA_BRIDGE_PID_DIR (/opt/colima/run) and COLIMA_BRIDGE_GRACE, the seconds the bridge is given to end (5). Exit status 2 is misuse.
set -u

here="$(cd "$(dirname "$0")" && pwd)"
colima_home="${COLIMA_HOME:-$HOME/.colima}"

note() {
  printf 'colima-start[%s]: %s\n' "$profile" "$*" >&2
}

# True while a `colima start` or `colima restart` of this profile runs. Colima takes the profile as -p, --profile or the word after the command, and `default` without one; `colima daemon start` is its background process, not a start.
being_started() {
  ps -axww -o args= | awk -v wanted="$profile" '
    {
      parts = split($1, program, "/")
      if (program[parts] != "colima") next
      profile = "default"
      command = ""
      for (i = 2; i <= NF; i++) {
        if ($i == "-p" || $i == "--profile") profile = $(++i)
        else if ($i ~ /^--profile=/) profile = substr($i, length("--profile=") + 1)
        else if (command == "" && $i !~ /^-/) {
          command = $i
          if (i < NF && $(i + 1) !~ /^-/) profile = $(++i)
        }
      }
      if ((command == "start" || command == "restart") && profile == wanted) found = 1
    }
    END { exit !found }'
}

# True unless the profile's VM is known not to run.
vm_may_run() {
  local vm instance="colima-$profile"
  [ "$profile" = default ] && instance=colima
  vm="$(COLIMA_HOME="$colima_home" perl "$here/colima_vm.pl" "$profile" 2>/dev/null)" || return 0
  case "$vm" in *'"status":"Running"'*) return 0 ;; esac
  ps -axww -o args= | awk -v pid_file="$colima_home/_lima/$instance/ha.pid" '
    { parts = split($1, program, "/") }
    program[parts] == "limactl" && $2 == "hostagent" { for (i = 3; i <= NF; i++) if ($i == pid_file) found = 1 }
    END { exit !found }'
}

# The process the bridge's pid file names, when it is this profile's bridge; empty otherwise.
bridge_pid() {
  local pid
  pid="$(tr -d '[:space:]' <"$pid_file" 2>/dev/null)"
  case "$pid" in '' | *[!0-9]*) return 0 ;; esac
  ps -axww -o pid=,args= | awk -v pid="$pid" -v socket="$colima_home/$profile/daemon/vmnet.sock" '
    { parts = split($2, program, "/") }
    $1 == pid && program[parts] == "socket_vmnet" && $NF == socket { print pid }'
}

end_leftover_bridge() {
  local pid waited=0
  [ -f "$pid_file" ] || return 0
  pid="$(bridge_pid)"
  [ -n "$pid" ] || return 0
  if vm_may_run || being_started; then
    return 0
  fi
  note "ending the network bridge (socket_vmnet, pid $pid) that an earlier VM of this profile left running"
  sudo -n /usr/bin/pkill -F "$pid_file" >/dev/null 2>&1
  while [ -n "$(bridge_pid)" ]; do
    if [ "$waited" -ge "${COLIMA_BRIDGE_GRACE:-5}" ]; then
      note "it still runs, so the VM may start without its network address"
      return 0
    fi
    sleep 1
    waited=$((waited + 1))
  done
}

if [ "${1:-}" = --being-started ]; then
  profile="${2:-}"
else
  profile="${1:-}"
fi
if [ -z "$profile" ]; then
  echo "usage: colima-start.sh PROFILE [ARGUMENT...] | --being-started PROFILE" >&2
  exit 2
fi
if [ "$1" = --being-started ]; then
  being_started
  exit
fi
shift

pid_file="${COLIMA_BRIDGE_PID_DIR:-/opt/colima/run}/vmnet-$profile.pid"
end_leftover_bridge
exec colima start --profile "$profile" --activate=false "$@"
