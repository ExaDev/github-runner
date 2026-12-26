#!/usr/bin/env bash
# Restart the supervisor only if it runs no VM, since a restart deletes the VMs of the run before it. The supervisor is frozen while its VMs are counted, so none can start between the count and the restart. Usage: restart_when_idle.sh <service> <state directory>. Exits 75 when a VM is running.
set -euo pipefail
service=$1 vms=$2/vms
if ! systemctl is-active --quiet "$service"; then
  systemctl restart "$service"
  exit 0
fi
systemctl kill --kill-whom=main --signal=STOP "$service"
trap 'systemctl kill --kill-whom=main --signal=CONT "$service"' EXIT
if [ -d "$vms" ] && [ -n "$(ls -A "$vms")" ]; then
  echo "a VM is running" >&2
  exit 75
fi
trap - EXIT
systemctl restart "$service"
