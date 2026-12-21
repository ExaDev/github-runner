#!/bin/bash
# Managed by the github_runner_cluster role of the exadev.github_runner collection: changes are overwritten on its next run.
#
# Sets the nice value of every Virtualization.framework VM process on this Mac (Colima's Linux VM and Tart's macOS guests alike) to VM_PRIORITY_NICE, so that the guests keep their CPU when the host's own work saturates it: a starved Colima VM misses k3s's leader-election and etcd heartbeats. Run as root by the launchd daemon tasks/vm_priority.yml installs, at load and every github_runner_cluster_vm_priority_interval seconds, since a VM that restarts is a new process at the default nice value.
#
# A VM process is one whose executable is com.apple.Virtualization.VirtualMachine inside /System/Library/Frameworks/Virtualization.framework, which System Integrity Protection keeps anyone from replacing; a program of that name anywhere else is a user's and is left alone. ps's comm column gives the whole executable path, where the kernel's short name (what pgrep -x matches) is cut to 16 characters. Processes are changed by PID only, to the value exactly (renice's absolute form, never -n), so a run that finds every VM at it changes nothing and prints nothing. Each change is printed with the time, the PID and the old and new values. A VM that exits between the listing and its renice is printed and skipped; any other refusal fails the run once every other VM has been dealt with.
set -euo pipefail

nice_value="${VM_PRIORITY_NICE-}"
if ! [[ $nice_value =~ ^-([1-9]|1[0-9]|20)$ ]]; then
  echo "VM_PRIORITY_NICE must be an integer from -20 to -1, not '${nice_value}'." >&2
  exit 64
fi

readonly framework=/System/Library/Frameworks/Virtualization.framework/
readonly executable=/com.apple.Virtualization.VirtualMachine

# Read in full first, so that a failing ps fails the run rather than looking like a host with no VMs.
listing=$(ps -Ao pid=,nice=,comm=)
failed=0
while read -r pid current command; do
  [[ $command == "$framework"*"$executable" ]] || continue
  [[ $current == "$nice_value" ]] && continue
  stamp=$(date -u +%Y-%m-%dT%H:%M:%SZ)
  if error=$(renice "$nice_value" -p "$pid" 2>&1 >/dev/null); then
    echo "${stamp} pid ${pid} nice ${current} -> ${nice_value}"
  elif ! kill -0 "$pid" 2>/dev/null; then
    echo "${stamp} pid ${pid} exited before it was reniced"
  else
    echo "${stamp} pid ${pid} nice ${current}: renice failed: ${error}" >&2
    failed=1
  fi
done <<<"$listing"
exit "$failed"
