"""Filters the github_runner_cluster role uses to size a Colima node VM from the inventory (tasks/colima_size.yml): the memory it is to have, set or derived from what the host must keep, which sizes are wanted, and what `colima start` must be given to bring the profile's VM to them; and to bound the node's image and snapshot storage by the disk space its host can back, with a scheduled trim that covers its data disk and never runs on two servers at once (tasks/colima_storage.yml)."""

from __future__ import annotations

import json
import re
import shlex
from collections.abc import Mapping
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal
from typing import Any

from ansible.errors import AnsibleFilterError

# `colima start --memory` takes GiB (abiosoft/colima cmd/start.go, the "memory" flag), and files/colima_vm.pl reports the VM's memory in bytes, as `colima list --json` and Lima do (environment/vm/lima/limautil/instance.go, InstanceInfo.Memory), so a GiB is 2^30 of them.
BYTES_PER_GIB = 1024**3
WHOLE_NUMBER = re.compile(r"^[1-9][0-9]*$")
MEMORY_VARIABLE = "github_runner_cluster_colima_memory_gib"
CPUS_VARIABLE = "github_runner_cluster_colima_cpus"
RESERVED_VARIABLE = "github_runner_cluster_colima_memory_reserved_gib"
HOST_RESERVE_VARIABLE = "github_runner_cluster_colima_memory_host_reserve_gib"
BASELINE_VARIABLE = "github_runner_cluster_colima_guest_baseline_gib"
RUNNER_VARIABLE = "github_runner_cluster_colima_runner_memory_limit_gib"
HOST_MEMORY_FACT = "ansible_facts['memtotal_mb']"
HOST_CPUS_FACT = "ansible_facts['processor_vcpus']"
TART_PREFIX = "github_runner_macos_tart_runner_"
# ansible_facts['memtotal_mb'] is in MiB (the hardware facts divide the bytes macOS's hw.memsize reports by 2^20), so a GiB is 2^10 of them.
MIB_PER_GIB = 1024
AMOUNT = re.compile(r"^[0-9]+(\.[0-9]+)?$")


def _size(name: str, value: Any) -> int | None:
    """A positive whole number given as a number or as text, or None for an empty value, which keeps the profile's own."""
    if value is None or value == "":
        return None
    if isinstance(value, bool) or not isinstance(value, (int, str)) or not WHOLE_NUMBER.match(str(value)):
        raise AnsibleFilterError(f"{name} must be a positive whole number, or empty to keep the profile's own, not {value!r}.")
    return int(value)


def cluster_colima_size(memory_gib: Any, cpus: Any) -> dict[str, Any]:
    """Check the sizes the inventory sets for a Colima node VM and give the `colima start` arguments that set them.

    :param memory_gib: github_runner_cluster_colima_memory_gib: the VM's memory in GiB, or empty. :param cpus: github_runner_cluster_colima_cpus: the VM's CPUs, or empty.
    :returns: ``{"memory_gib": int | None, "cpus": int | None, "arguments": [...]}``, the arguments naming only the sizes that are set, as `colima start` keeps the profile's own value of a flag it is not given.
    :raises AnsibleFilterError: if a value is set and is not a positive whole number.
    """
    memory = _size(MEMORY_VARIABLE, memory_gib)
    count = _size(CPUS_VARIABLE, cpus)
    arguments = (["--memory", str(memory)] if memory is not None else []) + (["--cpus", str(count)] if count is not None else [])
    return {"memory_gib": memory, "cpus": count, "arguments": arguments}


def _amount(name: str, value: Any) -> Decimal | None:
    """A non-negative number of GiB given as a number or as text, or None for an empty value."""
    if value is None or value == "":
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float, str)) or not AMOUNT.match(str(value)):
        raise AnsibleFilterError(f"{name} must be a number of GiB, zero or more, not {value!r}.")
    return Decimal(str(value))


def _needed(name: str, value: Any) -> Decimal:
    amount = _amount(name, value)
    if amount is None:
        raise AnsibleFilterError(f"{name} must be set to derive the Colima VM's memory from {RESERVED_VARIABLE}.")
    return amount


def _number(amount: Decimal) -> int | float:
    return int(amount) if amount == amount.to_integral_value() else float(amount)


def cluster_colima_tart(enabled: Any, slots: Any, cpus: Any, memory_mb: Any) -> dict[str, Any]:
    """What a Tart runner on the same Mac takes from it at most: every slot running its macOS VM at once.

    :param enabled: github_runner_macos_tart_runner_enabled for this host. :param slots: github_runner_macos_tart_runner_slots, the VMs it runs at once. :param cpus: github_runner_macos_tart_runner_cpu, each VM's CPUs. :param memory_mb: github_runner_macos_tart_runner_memory_mb, each VM's memory in MiB. The three sizes are read only when the runner is enabled.
    :returns: ``{"present": bool, "cpus": int, "memory_gib": int | float}``, the CPUs and GiB of every slot together, zero without a runner.
    :raises AnsibleFilterError: if the runner is enabled and a size is not a positive whole number.
    """
    if not (enabled is True or str(enabled).lower() == "true"):
        return {"present": False, "cpus": 0, "memory_gib": 0}
    count = _size(TART_PREFIX + "slots", slots)
    each_cpus = _size(TART_PREFIX + "cpu", cpus)
    each_mib = _size(TART_PREFIX + "memory_mb", memory_mb)
    if count is None or each_cpus is None or each_mib is None:
        raise AnsibleFilterError(f"An enabled Tart runner needs {TART_PREFIX}slots, {TART_PREFIX}cpu and {TART_PREFIX}memory_mb, to size the Colima VM beside it.")
    return {"present": True, "cpus": count * each_cpus, "memory_gib": _number(Decimal(count * each_mib) / MIB_PER_GIB)}


def _host_memory_gib(host_memory_mb: Any, why: str) -> Decimal:
    if isinstance(host_memory_mb, bool) or not isinstance(host_memory_mb, (int, str)) or not WHOLE_NUMBER.match(str(host_memory_mb)):
        raise AnsibleFilterError(f"{HOST_MEMORY_FACT} must give the host's memory in MiB to size the Colima VM {why}, not {host_memory_mb!r}.")
    return Decimal(int(host_memory_mb)) / MIB_PER_GIB


def _budget_terms(host: Decimal, reserved: Decimal, tart_gib: Decimal, host_reserve: Decimal) -> str:
    tart = f", {_number(tart_gib)} GiB for the Tart runner's macOS VMs ({TART_PREFIX}slots times {TART_PREFIX}memory_mb)" if tart_gib > 0 else ""
    return f"its {_number(host)} GiB less {_number(reserved)} GiB for its other workloads ({RESERVED_VARIABLE}){tart} and {_number(host_reserve)} GiB for its operating system ({HOST_RESERVE_VARIABLE})"


def cluster_colima_memory(memory_gib: Any, host_memory_mb: Any, reserved_gib: Any, host_reserve_gib: Any, guest_baseline_gib: Any, runner_limit_gib: Any, tart: Any) -> dict[str, Any]:
    """Work out the memory a Colima node VM is to have: the value set, within what the host can spare when a reserve is set or a Tart runner shares the host, or what the host can spare, never less than a node needs to run one runner.

    :param memory_gib: github_runner_cluster_colima_memory_gib: the VM's memory in GiB, which wins when set. :param host_memory_mb: ansible_facts['memtotal_mb'], the host's memory in MiB, needed only when a reserve is set or a Tart runner shares the host. :param reserved_gib: github_runner_cluster_colima_memory_reserved_gib: the GiB the host's other workloads need, a Tart runner's VMs apart; set, it bounds a memory set explicitly and derives one otherwise; empty, it does neither unless a Tart runner shares the host, when it counts as zero for the bound. :param host_reserve_gib: github_runner_cluster_colima_memory_host_reserve_gib: the GiB kept for the host's operating system. :param guest_baseline_gib: github_runner_cluster_colima_guest_baseline_gib: the GiB the node VM uses with no runner pod on it. :param runner_limit_gib: github_runner_cluster_colima_runner_memory_limit_gib: one runner pod's memory limit in GiB. :param tart: what cluster_colima_tart gave for this host: a Tart runner's VMs are a workload of their own, taken from the host before the node VM is sized, since both are VMs the host cannot page out from under each other without starving one.
    :returns: ``{"memory_gib": int | None, "source": "set" | "derived" | "none", "available_gib": <the host's memory less both reserves and the Tart runner's VMs, or None with neither a reserve nor a Tart runner>, "floor_gib": <the guest baseline and one runner's limit rounded up to a whole GiB, or None>, "clamped": bool}``. A derived memory is the available memory rounded down to a whole GiB, since `colima start --memory` takes whole GiB and rounding up would take memory the reserves keep; below the floor it is the floor, with ``clamped`` true. ``memory_gib`` None keeps the profile's own, which cluster_colima_budget then holds to ``available_gib`` when a Tart runner shares the host.
    :raises AnsibleFilterError: if a value is set and is not a number of the kind its variable takes, the host's memory is needed and not given, a derivation lacks the runner's limit, or a memory set explicitly is more than the host can spare (the budget is a safety limit, so a workload whose reserve grows can never leave the VM larger than the host affords).
    """
    explicit = _size(MEMORY_VARIABLE, memory_gib)
    reserved = _amount(RESERVED_VARIABLE, reserved_gib)
    tart_gib = Decimal(str(tart["memory_gib"]))
    if reserved is None and tart_gib == 0:
        source = "none" if explicit is None else "set"
        return {"memory_gib": explicit, "source": source, "available_gib": None, "floor_gib": None, "clamped": False}
    host_reserve = _needed(HOST_RESERVE_VARIABLE, host_reserve_gib)
    host = _host_memory_gib(host_memory_mb, f"within {RESERVED_VARIABLE} and beside a Tart runner")
    available = host - (reserved or Decimal(0)) - tart_gib - host_reserve
    if explicit is not None:
        if explicit > available:
            raise AnsibleFilterError(
                f"{MEMORY_VARIABLE} {explicit} is more than the {_number(available)} GiB this host can spare: "
                f"{_budget_terms(host, reserved or Decimal(0), tart_gib, host_reserve)}. Lower the memory, or a reserve if what it keeps needs less."
            )
        return {"memory_gib": explicit, "source": "set", "available_gib": _number(available), "floor_gib": None, "clamped": False}
    if reserved is None:
        return {"memory_gib": None, "source": "none", "available_gib": _number(available), "floor_gib": None, "clamped": False}
    baseline = _needed(BASELINE_VARIABLE, guest_baseline_gib)
    runner = _needed(RUNNER_VARIABLE, runner_limit_gib)
    if runner == 0:
        raise AnsibleFilterError(f"{RUNNER_VARIABLE} must be more than zero: a node VM is sized to run at least one runner pod.")
    floor = int((baseline + runner).to_integral_value(rounding=ROUND_CEILING))
    derived = int(available.to_integral_value(rounding=ROUND_FLOOR))
    return {"memory_gib": max(derived, floor), "source": "derived", "available_gib": _number(available), "floor_gib": floor, "clamped": derived < floor}


def _vm_record(listing: Any, profile: Any) -> dict[str, Any]:
    try:
        records = [json.loads(line) for line in str(listing).splitlines() if line.strip()]
    except ValueError as error:
        raise AnsibleFilterError(f"The reading of the Colima VM (files/colima_vm.pl) printed something that is not JSON: {error}") from error
    record = next((item for item in records if isinstance(item, dict) and item.get("name") == profile), None)
    if record is None:
        raise AnsibleFilterError(f"Colima has no Lima instance for the profile {profile}, so its size cannot be read (the reading named {', '.join(str(item.get('name')) for item in records if isinstance(item, dict)) or 'none'}).")
    if not isinstance(record.get("memory"), int) or not isinstance(record.get("cpus"), int):
        raise AnsibleFilterError(f"The Lima instance of the profile {profile} gives no memory and CPU count in its lima.yaml: {record!r}.")
    return record


def cluster_colima_budget(listing: Any, profile: Any, memory: Any, cpus: Any, host_cpus: Any, tart: Any) -> dict[str, Any]:
    """Hold the node VM beside a Tart runner to what the host can give both: its memory, as set or as the profile has it, within what cluster_colima_memory found the host can spare, and its CPUs, as set or as the profile has it, with the Tart runner's within the host's own. Two VMs whose CPUs together are more than the host's leave each to be descheduled whenever the other is busy, and a node VM descheduled for longer than etcd's heartbeat loses its peers.

    :param listing: what files/colima_vm.pl printed for the profile, as cluster_colima_resize takes it. :param profile: the Colima profile. :param memory: what cluster_colima_memory gave. :param cpus: github_runner_cluster_colima_cpus, or empty to keep the profile's own. :param host_cpus: ansible_facts['processor_vcpus'], the host's logical CPUs. :param tart: what cluster_colima_tart gave; without a Tart runner nothing is checked.
    :returns: ``{"memory_gib": <the VM's memory once sized>, "cpus": <its CPUs once sized>, "available_gib": ..., "available_cpus": ...}``, or ``{}`` without a Tart runner.
    :raises AnsibleFilterError: naming the figures, if the VM would have more memory than the host can spare or more CPUs than the host's less the Tart runner's.
    """
    if not tart["present"]:
        return {}
    record = _vm_record(listing, profile)
    wanted_cpus = _size(CPUS_VARIABLE, cpus)
    if isinstance(host_cpus, bool) or not isinstance(host_cpus, (int, str)) or not WHOLE_NUMBER.match(str(host_cpus)):
        raise AnsibleFilterError(f"{HOST_CPUS_FACT} must give the host's logical CPUs to size the Colima VM beside a Tart runner, not {host_cpus!r}.")
    vm_gib = Decimal(memory["memory_gib"]) if memory["memory_gib"] is not None else Decimal(record["memory"]) / BYTES_PER_GIB
    vm_cpus = wanted_cpus if wanted_cpus is not None else record["cpus"]
    available_gib = Decimal(str(memory["available_gib"]))
    available_cpus = int(host_cpus) - tart["cpus"]
    problems = []
    if vm_gib > available_gib:
        problems.append(f"its memory, {_number(vm_gib)} GiB ({'set by ' + MEMORY_VARIABLE if memory['memory_gib'] is not None else 'as the profile has it'}), is more than the {_number(available_gib)} GiB the host can spare beside the Tart runner's {_number(Decimal(str(tart['memory_gib'])))} GiB")
    if vm_cpus > available_cpus:
        problems.append(f"its {vm_cpus} CPUs ({'set by ' + CPUS_VARIABLE if wanted_cpus is not None else 'as the profile has them'}) and the Tart runner's {tart['cpus']} ({TART_PREFIX}slots times {TART_PREFIX}cpu) are more than the host's {int(host_cpus)}")
    if problems:
        raise AnsibleFilterError(
            f"The Colima VM of the profile {profile} does not fit beside this host's Tart runner: {'; and '.join(problems)}. "
            f"Lower {MEMORY_VARIABLE} or {CPUS_VARIABLE}, or the Tart runner's slots or size."
        )
    return {"memory_gib": _number(vm_gib), "cpus": vm_cpus, "available_gib": _number(available_gib), "available_cpus": available_cpus}


def _gib(memory: int) -> str:
    return f"{memory / BYTES_PER_GIB:g}"


def cluster_colima_resize(listing: Any, profile: Any, memory_gib: Any, cpus: Any) -> dict[str, Any]:
    """Compare the size of a profile's VM with the sizes the inventory sets.

    :param listing: what files/colima_vm.pl printed for the profile, in the shape `colima list --profile <profile> --json` prints: one JSON document per profile and line, with ``name``, ``cpus`` and ``memory`` (bytes), read from the instance's lima.yaml. It is the VM Lima runs, which a `colima start` given new sizes while the profile runs does not change (it writes them to the profile's configuration and leaves the VM as it is), so a size already written there but not applied still counts as a change. :param profile: the Colima profile. :param memory_gib: github_runner_cluster_colima_memory_gib, as cluster_colima_size takes it. :param cpus: github_runner_cluster_colima_cpus, likewise. :returns: ``{"changes": [...], "arguments": [...]}``: a sentence part for each size that differs, empty when the VM already has every size set, and the `colima start` arguments of cluster_colima_size. :raises AnsibleFilterError: if a size is not valid, the listing is not JSON, it does not name the profile, or it gives no memory and CPU count.
    """
    wanted = cluster_colima_size(memory_gib, cpus)
    record = _vm_record(listing, profile)
    changes: list[str] = []
    if wanted["memory_gib"] is not None and record["memory"] != wanted["memory_gib"] * BYTES_PER_GIB:
        changes.append(f"memory from {_gib(record['memory'])} GiB to {wanted['memory_gib']} GiB")
    if wanted["cpus"] is not None and record["cpus"] != wanted["cpus"]:
        changes.append(f"CPUs from {record['cpus']} to {wanted['cpus']}")
    return {"changes": changes, "arguments": wanted["arguments"]}


# The kubelet's own image GC thresholds, in per cent of the image filesystem (imageGCHighThresholdPercent and imageGCLowThresholdPercent in kubernetes pkg/kubelet/apis/config/v1beta1/defaults.go), which k3s leaves as they are.
KUBELET_IMAGE_GC_HIGH_PERCENT = 85
KUBELET_IMAGE_GC_LOW_PERCENT = 80
# k3s's own hard eviction, in per cent of the filesystem left available, for both imagefs.available and nodefs.available (EvictionHard in k3s pkg/daemons/agent/agent.go). A drop-in's evictionHard is the node's whole map, so both signals are always given.
K3S_EVICTION_AVAILABLE_PERCENT = 5
# The kubelet's own GC band, low over high: an applied ceiling is kept while it lies within this fraction of what the host backs, and a new one is set at the band's geometric middle (its square root, about 0.97), so the host's figures may move about 3 per cent either way before the node is recreated for them.
GC_BAND = Decimal(KUBELET_IMAGE_GC_LOW_PERCENT) / KUBELET_IMAGE_GC_HIGH_PERCENT
GC_BAND_MIDDLE = GC_BAND.sqrt()
STORAGE_RESERVE_VARIABLE = "github_runner_cluster_colima_disk_reserve_gib"
KIB = 1024
MIB = 1024**2


def _df_columns(output: Any, command: str, count: int) -> list[str]:
    lines = [line.split() for line in str(output).splitlines() if line.strip()]
    if len(lines) != 2 or len(lines[1]) < count:
        raise AnsibleFilterError(f"`{command}` printed something other than a header and one filesystem: {output!r}.")
    return lines[1]


def _whole(text: str, what: str) -> int:
    if not text.isdigit():
        raise AnsibleFilterError(f"{what} is not a whole number: {text!r}.")
    return int(text)


def _gib_text(amount: int | Decimal) -> str:
    return f"{_number(round(Decimal(amount) / BYTES_PER_GIB, 1))}"


def cluster_colima_storage(guest_df: Any, disk_du: Any, host_df: Any, reserve_gib: Any, discard_max: Any, applied_ceiling_gib: Any, image_maximum_gc_age: str = "") -> dict[str, Any]:
    """Bound a Colima node's image and snapshot storage by the disk space its host can back, as the kubelet's image GC and hard eviction thresholds.

    The VM's data disk is a sparse file the guest sees at its full size, so the kubelet, which measures the guest filesystem, would let it grow past what the host has free. The host backs the blocks the data disk already holds plus its free space, less the reserve, a sum that does not move as the node itself grows or trims (either moves space between its terms), only as the host's other workloads do. The ceiling, what the guest may hold, is that sum at the middle of the kubelet's GC band, rounded down to whole GiB, and an applied ceiling is kept while it lies within the band below what the host backs, so a run whose host figures moved a little does not recreate the node. A host that backs the whole guest filesystem needs no ceiling. The kubelet's own thresholds are then applied to the ceiling rather than to the filesystem, counting the blocks ext4 reserves for root as the kubelet does (in use, never available) and the file never holds (they are never written).

    :param guest_df: what `df -B1 --output=source,size,used,avail <Docker root>` printed inside the VM. :param disk_du: what `du -k <datadisk>` printed on the host: the KiB the sparse file holds. :param host_df: what `df -P -k <disks directory>` printed on the host. :param reserve_gib: github_runner_cluster_colima_disk_reserve_gib. :param discard_max: what `lsblk -bdno DISC-MAX <device>` printed inside the VM: 0 when the guest's freed blocks cannot be returned to the host. :param applied_ceiling_gib: the ceiling the node's .env holds now, or empty. :param image_maximum_gc_age: github_runner_cluster_colima_image_maximum_gc_age, put in kubelet_env whether or not there is a ceiling; empty for none.
    :returns: ``{"ceiling_gib": int | None, "kept": bool, "capacity_bytes": int, "usable_bytes": int, "backed_bytes": int, "kubelet_env": {"K3S_IMAGE_GC_HIGH_PERCENT": str, "K3S_IMAGE_GC_LOW_PERCENT": str, "K3S_EVICTION_AVAILABLE": "<n>Mi"} only with a ceiling, and "K3S_IMAGE_MAXIMUM_GC_AGE" when an age is given}``.
    :raises AnsibleFilterError: if a figure is not what its command prints, the host already has less free than its reserve, the guest filesystem can hold more than the host backs and its disk cannot discard (freed blocks would stay in the file, so no threshold bounds it), or the ceiling is too small for the kubelet to hold distinct GC thresholds.
    """
    reserve = _amount(STORAGE_RESERVE_VARIABLE, reserve_gib)
    if reserve is None:
        raise AnsibleFilterError(f"{STORAGE_RESERVE_VARIABLE} must be set to bound the node's storage by the host's free space.")
    guest = _df_columns(guest_df, "df -B1 --output=source,size,used,avail", 4)
    capacity = _whole(guest[1], "The guest filesystem's size")
    used = _whole(guest[2], "The guest filesystem's use")
    available = _whole(guest[3], "The guest filesystem's available bytes")
    root_reserved = capacity - used - available
    usable = capacity - root_reserved
    du_fields = str(disk_du).split()
    allocated = _whole(du_fields[0] if du_fields else "", "The data disk's allocated KiB (du -k)") * KIB
    free = _whole(_df_columns(host_df, "df -P -k", 4)[3], "The host's available KiB (df -P -k)") * KIB
    reserve_bytes = int(reserve * BYTES_PER_GIB)
    if free < reserve_bytes:
        raise AnsibleFilterError(
            f"The host has {_gib_text(free)} GiB free, below its reserve of {_number(reserve)} GiB ({STORAGE_RESERVE_VARIABLE}), so its node may hold no more than it does now. "
            "Free space on the host before running again."
        )
    backed = allocated + free - reserve_bytes
    if usable > backed and _whole(str(discard_max).strip(), "The data disk's DISC-MAX (lsblk)") == 0:
        raise AnsibleFilterError(
            f"The guest filesystem can hold {_gib_text(usable)} GiB, more than the {_gib_text(backed)} GiB the host can back (the data disk's {_gib_text(allocated)} GiB, "
            f"{_gib_text(free)} GiB free, less the {_number(reserve)} GiB reserve), and its disk cannot discard, so blocks the guest frees stay in the file on the host "
            "and no kubelet threshold bounds it. Run the VM with a disk that discards (Lima's vz and qemu drivers both do), or one no larger than the host can back."
        )
    reference = Decimal(min(backed, usable)) / BYTES_PER_GIB
    applied = _size("The applied ceiling (K3S_STORAGE_CEILING_GIB)", applied_ceiling_gib)
    kept = applied is not None and reference * GC_BAND <= applied <= reference
    if kept:
        ceiling: int | None = applied
    elif backed < usable:
        ceiling = int((reference * GC_BAND_MIDDLE).to_integral_value(rounding=ROUND_FLOOR))
    else:
        ceiling = None
    result: dict[str, Any] = {"ceiling_gib": ceiling, "kept": kept, "capacity_bytes": capacity, "usable_bytes": usable, "backed_bytes": backed, "kubelet_env": {"K3S_IMAGE_MAXIMUM_GC_AGE": str(image_maximum_gc_age)} if image_maximum_gc_age else {}}
    if ceiling is None:
        return result
    limit = ceiling * BYTES_PER_GIB
    # The kubelet's image GC measures (capacity - available) / capacity, which counts the root-reserved blocks as used, so a threshold is the ceiling's share plus theirs; never above the kubelet's own, which a ceiling near the usable size would otherwise give.
    high = min((KUBELET_IMAGE_GC_HIGH_PERCENT * limit + 100 * root_reserved) // capacity, KUBELET_IMAGE_GC_HIGH_PERCENT)
    low = min((KUBELET_IMAGE_GC_LOW_PERCENT * limit + 100 * root_reserved) // capacity, KUBELET_IMAGE_GC_LOW_PERCENT)
    if low < 1 or high <= low:
        raise AnsibleFilterError(
            f"A ceiling of {ceiling} GiB on a guest filesystem of {_gib_text(capacity)} GiB gives an image-gc-high-threshold of {high} and an image-gc-low-threshold of {low} per cent, "
            "which the kubelet cannot GC between. Free space on the host, or lower its reserve."
        )
    # Evicts once the guest holds more than k3s's 95 per cent of the ceiling: available, which leaves out the root-reserved blocks, below the usable size less that; never below k3s's own 5 per cent of the capacity.
    eviction_mib = -(-max(usable * 100 - limit * (100 - K3S_EVICTION_AVAILABLE_PERCENT), capacity * K3S_EVICTION_AVAILABLE_PERCENT) // (100 * MIB))
    result["kubelet_env"] |= {"K3S_IMAGE_GC_HIGH_PERCENT": str(high), "K3S_IMAGE_GC_LOW_PERCENT": str(low), "K3S_EVICTION_AVAILABLE": f"{eviction_mib}Mi"}
    return result

TRIM_INTERVAL_VARIABLE = "github_runner_cluster_colima_trim_interval_seconds"
# The narrowest slot, in seconds, a server's trim gets. A trim cut off at the end of its run is not lost: ext4 marks each block group it finishes as trimmed and the next run passes over it (ext4_try_to_trim_range in linux fs/ext4/mballoc.c), so a slot has to hold steady progress and not a whole disk's first trim.
TRIM_SLOT_MINIMUM_SECONDS = 30
# The part of its slot, as a divisor, a trim may start late in: a timer that elapsed while the VM was suspended, or that systemd rebased on its last trigger as it reloaded, fires at once and not on its calendar.
TRIM_LATE_DIVISOR = 4
# What a slot keeps free at its end, in seconds: one for the start condition comparing whole seconds, one for the clocks of two servers (etcd warns of a peer whose clock is off by more, rafthttp's probing_status.go), and the rest for the discard in flight when the trim is killed, since ext4 looks for a fatal signal between two extents.
TRIM_SLOT_MARGIN_SECONDS = 5
WRITE_RATE_VARIABLE = "github_runner_cluster_colima_disk_write_rate_gib_per_hour"
SECONDS_PER_MINUTE = 60
SECONDS_PER_HOUR = 3600
MINUTES_PER_HOUR = 60


def cluster_colima_trim_schedule(topology: Mapping[str, Any], host: str, interval_seconds: Any) -> dict[str, Any]:
    """Give a host its own slot in the trim interval, so that no two etcd voters trim at the same time.

    Every host that is a server or that the role controller may make one (github_runner_cluster_voter_eligible) has a slot, numbered by its place among them in the topology, which is inventory order; the interval is divided evenly between them, and the slots are counted from the hour in UTC, so every host works out the same grid by itself. A host that never votes takes the slot its place in the whole group falls on, which it may share. Within its slot a trim may start up to late_seconds after the slot begins and is killed run_seconds after it starts, which together end TRIM_SLOT_MARGIN_SECONDS before the next slot.

    :param topology: github_runner_cluster_topology. :param host: the host's inventory name. :param interval_seconds: github_runner_cluster_colima_trim_interval_seconds.
    :returns: ``{"calendar": str, "interval_seconds": int, "offset_seconds": int, "slot_seconds": int, "late_seconds": int, "run_seconds": int}``, calendar being the systemd calendar expression of the slot's start and offset_seconds how far into the interval that is.
    :raises AnsibleFilterError: if the interval is not a whole number of minutes that divides an hour (no single calendar expression repeats any other evenly), or is too short to give every such host a slot of TRIM_SLOT_MINIMUM_SECONDS.
    """
    text = str(interval_seconds)
    interval = int(text) if WHOLE_NUMBER.match(text) else 0
    minutes = interval // SECONDS_PER_MINUTE
    if minutes == 0 or interval % SECONDS_PER_MINUTE or MINUTES_PER_HOUR % minutes:
        raise AnsibleFilterError(f"{TRIM_INTERVAL_VARIABLE} is {interval_seconds!r}; it must be a whole number of minutes, in seconds, that divides an hour, so that the trims of all the servers keep to one grid.")
    hosts = topology["hosts"]
    voters = [name for name, member in hosts.items() if member["role"] == "server" or member["eligible"]]
    slots = max(len(voters), 1)
    slot = interval // slots
    if slot < TRIM_SLOT_MINIMUM_SECONDS:
        raise AnsibleFilterError(
            f"{slots} hosts are or may become servers, and {TRIM_INTERVAL_VARIABLE} ({interval}) gives each {slot} seconds to trim in; no two servers may trim at once and each needs {TRIM_SLOT_MINIMUM_SECONDS}. "
            f"Raise {TRIM_INTERVAL_VARIABLE}, which raises the disk reserve derived from it."
        )
    offset = (voters.index(host) if host in voters else list(hosts).index(host) % slots) * slot
    late = slot // TRIM_LATE_DIVISOR
    # A step of a whole hour is no repetition to systemd, which refuses one longer than the component's range.
    step = f"/{minutes}" if minutes < MINUTES_PER_HOUR else ""
    return {
        "calendar": f"*-*-* *:{offset // SECONDS_PER_MINUTE:02d}{step}:{offset % SECONDS_PER_MINUTE:02d} UTC",
        "interval_seconds": interval,
        "offset_seconds": offset,
        "slot_seconds": slot,
        "late_seconds": late,
        "run_seconds": slot - late - TRIM_SLOT_MARGIN_SECONDS,
    }


# What `systemctl show` gives as a service's Result when its last run did not fail: it succeeded or never ran, its ExecCondition kept it from starting outside its slot, or it was cut off at the end of its slot, which loses nothing (service_result_table in systemd src/core/service.c). Whether trims that are cut off keep up with what the node writes is for cluster_colima_trim_gap, which measures it.
TRIM_RESULTS = ("success", "exec-condition", "timeout")
EXEC_START = re.compile(r"argv\[\]=(.*?) ; ")
DRY_RUN_LINE = re.compile(r"^(?P<mount>/.*): 0 B \(dry run\) trimmed on (?P<device>\S+)$", re.MULTILINE)


def cluster_colima_trim_dry_run(shown: Any, unit: str) -> list[str]:
    """Check, from systemd's own state, that the trim is scheduled, and give the command that says which filesystems it covers.

    The command is the one systemd has loaded for the service, not the one the role wrote, with fstrim's own --dry-run --verbose added: that goes through the same selection of filesystems and prints one line for each without trimming it (fstrim_all_from_file and fstrim_filesystem in util-linux sys-utils/fstrim.c, the same in 2.39, which Colima's Ubuntu 24.04 image carries, and later).

    :param shown: what `systemctl show --property=Id,ActiveState,SubState,UnitFileState,NeedDaemonReload,NextElapseUSecRealtime,Result,ExecStart <unit>.timer <unit>.service` printed inside the VM. :param unit: the units' name without its suffix.
    :returns: the arguments of the dry run.
    :raises AnsibleFilterError: if the timer is not active, not enabled, or has no next run while its service is not running; if either unit's file changed since systemd loaded it, or its last result is a failure; or if the service runs anything other than one fstrim.
    """
    blocks = [dict(line.split("=", 1) for line in block.splitlines() if "=" in line) for block in str(shown).split("\n\n")]
    units = {block.get("Id"): block for block in blocks}
    timer, service = units.get(f"{unit}.timer"), units.get(f"{unit}.service")
    if timer is None or service is None:
        raise AnsibleFilterError(f"`systemctl show` in the VM did not describe {unit}.timer and {unit}.service: {shown!r}.")
    problems = []
    if timer.get("ActiveState") != "active":
        problems.append(f"{unit}.timer is not active ({timer.get('ActiveState')})")
    if timer.get("UnitFileState") != "enabled":
        problems.append(f"{unit}.timer is not enabled, so it is gone after the VM restarts")
    if timer.get("SubState") != "running" and timer.get("NextElapseUSecRealtime", "") in ("", "n/a"):
        problems.append(f"{unit}.timer has no next run")
    if timer.get("Result") != "success":
        problems.append(f"{unit}.timer failed ({timer.get('Result')})")
    if "yes" in (timer.get("NeedDaemonReload"), service.get("NeedDaemonReload")):
        problems.append("a unit file changed since systemd loaded it (systemctl daemon-reload)")
    if service.get("Result") not in TRIM_RESULTS:
        problems.append(f"the last run of {unit}.service failed ({service.get('Result')}; journalctl -u {unit}.service in the VM says why)")
    commands = [shlex.split(command) for command in EXEC_START.findall(service.get("ExecStart", ""))]
    if len(commands) != 1 or commands[0][0].rsplit("/", 1)[-1] != "fstrim":
        problems.append(f"{unit}.service does not run one fstrim ({service.get('ExecStart', '')!r})")
    if problems:
        raise AnsibleFilterError(f"No scheduled trim returns the blocks this node frees to its host: {'; '.join(problems)}.")
    return [*commands[0], "--dry-run", "--verbose"]


def cluster_colima_trim_mount(dry_run: Any, guest_df: Any) -> str:
    """Check that the scheduled trim covers the data disk, and give the mount it reaches it through.

    The two are matched by device, since fstrim trims a device mounted in several places, as Colima's data disk is, through one of them.

    :param dry_run: what the command of cluster_colima_trim_dry_run printed inside the VM. :param guest_df: what `df -B1 --output=source,size,used,avail <Docker root>` printed inside the VM.
    :returns: the mount point.
    :raises AnsibleFilterError: if the trim leaves out the device that holds Docker's data.
    """
    device = _df_columns(guest_df, "df -B1 --output=source,size,used,avail", 4)[0]
    covered = {match["device"]: match["mount"] for match in DRY_RUN_LINE.finditer(str(dry_run))}
    if device not in covered:
        reached = ", ".join(f"{name} at {mount}" for name, mount in covered.items()) or "nothing"
        raise AnsibleFilterError(f"The node's data disk, {device}, is not covered by the scheduled trim, which reaches {reached}, so the blocks the node frees never return to the host.")
    return covered[device]


def cluster_colima_trim_gap(disk_du: Any, guest_df: Any, device_bytes: Any, write_rate_gib_per_hour: Any, schedule: Mapping[str, Any]) -> dict[str, Any]:
    """Compare what the data disk's file holds on the host with what the guest uses, which is what the trims are for: a trim that runs and covers the disk may still not return the blocks.

    The file may hold more than the guest uses by what ext4 keeps for itself (the device less the size df reports, which leaves its metadata out) and by what the node writes between two trims: each byte written takes at most one fresh block, and a block freed as one trim passes waits for the end of the next, one interval and one slot later.

    :param disk_du: what `du -k <datadisk>` printed on the host. :param guest_df: what `df -B1 --output=source,size,used,avail <Docker root>` printed inside the VM. :param device_bytes: the size of the device under that filesystem, as `lsblk -b` gives it. :param write_rate_gib_per_hour: github_runner_cluster_colima_disk_write_rate_gib_per_hour. :param schedule: what cluster_colima_trim_schedule gave.
    :returns: ``{"gap_bytes": int, "allowed_bytes": int, "problem": str}``, problem being empty while the gap is no more than allowed.
    :raises AnsibleFilterError: if a figure is not what its command prints, or the write rate is not set.
    """
    rate = _needed(WRITE_RATE_VARIABLE, write_rate_gib_per_hour)
    guest = _df_columns(guest_df, "df -B1 --output=source,size,used,avail", 4)
    used = _whole(guest[2], "The guest filesystem's use")
    metadata = _whole(str(device_bytes).strip(), "The data disk's size (lsblk)") - _whole(guest[1], "The guest filesystem's size")
    du_fields = str(disk_du).split()
    allocated = _whole(du_fields[0] if du_fields else "", "The data disk's allocated KiB (du -k)") * KIB
    seconds = schedule["interval_seconds"] + schedule["slot_seconds"]
    allowed = metadata + int(rate * BYTES_PER_GIB * seconds / SECONDS_PER_HOUR)
    gap = allocated - used
    problem = ""
    if gap > allowed:
        problem = (
            f"The data disk's file holds {_gib_text(allocated)} GiB on the host while the guest uses {_gib_text(used)} GiB: {_gib_text(gap)} GiB apart, where the filesystem's own metadata and "
            f"{seconds} seconds of writes at {_number(rate)} GiB an hour ({WRITE_RATE_VARIABLE}) explain {_gib_text(allowed)} GiB. The scheduled trims are not returning the blocks the node frees. "
            "Either they are cut off before they finish (journalctl -u for the trim's service in the VM says so, and a first trim of a large disk catches up over a few runs), or the node writes faster than that."
        )
    return {"gap_bytes": gap, "allowed_bytes": allowed, "problem": problem}


class FilterModule:
    """Registers the Colima sizing filters with Ansible."""

    def filters(self) -> dict[str, Any]:
        """Return the filters this plugin provides."""
        return {
            "cluster_colima_memory": cluster_colima_memory,
            "cluster_colima_tart": cluster_colima_tart,
            "cluster_colima_budget": cluster_colima_budget,
            "cluster_colima_size": cluster_colima_size,
            "cluster_colima_resize": cluster_colima_resize,
            "cluster_colima_storage": cluster_colima_storage,
            "cluster_colima_trim_schedule": cluster_colima_trim_schedule,
            "cluster_colima_trim_dry_run": cluster_colima_trim_dry_run,
            "cluster_colima_trim_mount": cluster_colima_trim_mount,
            "cluster_colima_trim_gap": cluster_colima_trim_gap,
        }
