#!/usr/bin/env bash
# Build the template disk: boot the pinned cloud image once, under the same user and network filter a job gets, and let its cloud-init install the runner. The disk appears under its final name only when the guest reported success. Usage: build_template.sh <image> <template> <disk size in GB> <user-data> <network-config> <user> <denied networks, space separated> <qemu> [machine arguments...]
set -euo pipefail
image=$1 template=$2 disk_gb=$3 user_data=$4 network=$5 user=$6 denied=$7 qemu=$8
shift 8
work=$(mktemp -d "$(dirname "$template")/build.XXXXXX")
trap 'rm -rf "$work"' EXIT
cp --reflink=auto "$image" "$work/disk.qcow2"
qemu-img resize -q "$work/disk.qcow2" "${disk_gb}G"
echo "instance-id: template-$(date +%s)" > "$work/meta-data"
cloud-localds -N "$network" "$work/seed.iso" "$user_data" "$work/meta-data"
chown -R "$user:" "$work"
systemd-run --wait --collect --quiet --unit="exadev-vm-template-$$" --uid="$user" \
  -p SupplementaryGroups=kvm -p Nice=19 -p IOSchedulingClass=idle -p CPUWeight=idle -p RuntimeMaxSec=3000 \
  -p NoNewPrivileges=yes -p PrivateTmp=yes -p ProtectSystem=strict -p ProtectHome=yes -p ReadWritePaths="$work" -p IPAddressDeny="$denied" \
  "$qemu" "$@" -smp 2 -m 4096 -display none -no-reboot -serial "file:$work/console.log" \
  -sandbox on,spawn=deny,elevateprivileges=deny,obsolete=deny \
  -drive "file=$work/disk.qcow2,if=virtio,cache=unsafe" -drive "file=$work/seed.iso,if=virtio,format=raw,readonly=on" \
  -nic user,model=virtio-net-pci,ipv6=off
# The guest's shell trace prints the command as well, so only a line that is the message alone counts.
if ! grep -qx 'TEMPLATE-PREPARED' <(tr -d '\r' < "$work/console.log"); then
  tail -n 40 "$work/console.log" >&2
  exit 1
fi
chown root: "$work/disk.qcow2"
chmod 0644 "$work/disk.qcow2"
mv "$work/disk.qcow2" "$template"
