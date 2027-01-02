"""Filters the github_runner_cluster role uses to keep a Colima node VM's shared folders to the ones something in the VM needs (tasks/colima_mounts.yml): the list of folders, how the VM's own differs from it, and the containers a change would cut off.

Colima shares the whole home, writable, when a profile names no folder. Each folder named is a mount of its own (a virtiofs device of its own under Apple's Virtualization.framework), at the same path in the VM."""

from __future__ import annotations

import json
import posixpath
import re
from typing import Any

import yaml

from ansible.errors import AnsibleFilterError

EXTRA_VARIABLE = "github_runner_cluster_colima_extra_mounts"
# What `colima start --mount` gives a meaning of its own: a comma separates values and a quote groups them (pflag's StringSlice reads CSV), a colon separates the path from its flag (mountsFromFlag in abiosoft/colima cmd/start.go), and $ and ~ are expanded (CleanPath in util/util.go).
MISREAD = re.compile(r'[,:"$~\x00-\x1f]')


# What no quoting passes through `colima start --mount` as it is: the colon that ends the path, the variable Colima expands, and a control character, which the file the role saves the folders in could not hold either.
UNRESTORABLE = re.compile(r'[:$\x00-\x1f]')
VARIABLE = re.compile(r"\$(?:\$|\{(\w+)(?::?-([^}]*))?\}|(\w+))")


def _inside(path: str, folder: str) -> bool:
    return path == folder or path.startswith(folder.rstrip("/") + "/")


def _folder(path: Any, home: str) -> str:
    """A folder's path without a trailing slash, checked."""
    if not isinstance(path, str) or not path.startswith("/"):
        raise AnsibleFilterError(f"A folder the Colima VM shares must be an absolute path, not {path!r} ({EXTRA_VARIABLE}).")
    if MISREAD.search(path):
        raise AnsibleFilterError(f"Colima cannot be given the folder {path!r}: a path with a comma, colon, double quote, dollar sign, tilde or control character means something else to colima start --mount ({EXTRA_VARIABLE}).")
    cleaned = "/" + path.strip("/")
    if posixpath.normpath(cleaned) != cleaned:
        raise AnsibleFilterError(f"The folder {path!r} must be written without '.', '..' or empty parts ({EXTRA_VARIABLE}).")
    if _inside(home.rstrip("/"), cleaned):
        raise AnsibleFilterError(f"The folder {path!r} would share the whole home ({home}) with the Colima VM. Name the folders under it that the VM needs ({EXTRA_VARIABLE}).")
    return cleaned


def cluster_colima_mounts(role_folders: Any, extra: Any, home: str) -> list[dict[str, Any]]:
    """Work out the folders a Colima node VM is to share with its host.

    :param role_folders: the absolute paths the role's own containers bind from, shared writable. :param extra: github_runner_cluster_colima_extra_mounts: a list of ``{"path": <absolute path>, "writable": <bool, false when left out>}``. :param home: the home directory of the user the VM runs as.
    :returns: ``[{"path": str, "writable": bool}, ...]`` by path, without the folders that lie inside another one of the list, which reach the VM through it (Colima refuses to start with overlapping mounts).
    :raises AnsibleFilterError: if an entry has another shape, a path is not one Colima takes as it is written, a path is the home or above it, or a writable folder lies inside a read-only one.
    """
    if not isinstance(extra, list):
        raise AnsibleFilterError(f"{EXTRA_VARIABLE} must be a list of folders, each with a path and optionally writable, not {extra!r}.")
    folders = [{"path": _folder(path, home), "writable": True} for path in role_folders]
    for entry in extra:
        if not isinstance(entry, dict) or "path" not in entry or set(entry) - {"path", "writable"} or not isinstance(entry.get("writable", False), bool):
            raise AnsibleFilterError(f"Each entry of {EXTRA_VARIABLE} must have a path and may have writable (true or false), and nothing else, not {entry!r}.")
        folders.append({"path": _folder(entry["path"], home), "writable": entry.get("writable", False)})
    # By path, a writable entry first among those of one path, so the folder kept is the one that covers the rest.
    folders.sort(key=lambda folder: (folder["path"], not folder["writable"]))
    kept: list[dict[str, Any]] = []
    for folder in folders:
        around = next((other for other in kept if _inside(folder["path"], other["path"])), None)
        if around is None:
            kept.append(folder)
        elif folder["writable"] and not around["writable"]:
            raise AnsibleFilterError(f"The folders {around['path']} (read-only) and {folder['path']} (writable) overlap, which Colima does not take. Make {around['path']} writable or name its parts ({EXTRA_VARIABLE}).")
    return kept


def _shared(record: dict[str, Any], home: str) -> list[dict[str, Any]]:
    """The folders a VM was started with, from files/colima_vm.pl's reading; `at` is where a folder is in the VM when that is not its own path."""
    found = []
    for mount in record["mounts"]:
        paths = [re.sub(r"^~", home, mount.get(key) or "").rstrip("/") or "/" for key in ("location", "mountPoint")]
        folder = {"path": paths[0], "writable": mount["writable"]}
        if mount.get("mountPoint") and paths[1] != paths[0]:
            folder["at"] = paths[1]
        found.append(folder)
    return sorted(found, key=lambda folder: str(folder["path"]))


def _argument(folder: dict[str, Any]) -> str:
    """A folder as `colima start --mount` takes it, quoted as CSV does when its path holds a comma or a double quote."""
    value = str(folder["path"]) + (f":{folder['at']}" if "at" in folder else "") + (":w" if folder["writable"] else "")
    return '"' + value.replace('"', '""') + '"' if re.search('[,"]', value) else value


def _text(folders: list[dict[str, Any]]) -> str:
    return ", ".join(f"{folder['path']}{' at ' + folder['at'] if 'at' in folder else ''} ({'writable' if folder['writable'] else 'read-only'})" for folder in folders) or "none"


def cluster_colima_mounts_plan(listing: Any, profile: str, wanted: list[dict[str, Any]], home: str) -> dict[str, Any]:
    """Compare the folders a profile's VM shares with the ones wanted.

    :param listing: what files/colima_vm.pl printed for the profile: the folders are those of the instance's lima.yaml, which Colima writes at each start, so a change written to the profile's configuration and not applied yet still counts. Empty for a profile with no instance. :param profile: the Colima profile. :param wanted: what cluster_colima_mounts returned. :param home: the home directory of the user the VM runs as.
    :returns: ``{"exists": <the profile has a VM>, "shared": [...], "wanted": [...], "changes": [<a sentence part, when they differ>], "arguments": [<the colima start arguments that set the folders wanted>], "previous": [<the value of each --mount that sets the folders shared now, none for a VM that shares nothing>], "unrestorable": [<the folders shared now that no --mount can name>]}``.
    :raises AnsibleFilterError: if the listing is not JSON.
    """
    try:
        records = [json.loads(line) for line in str(listing).splitlines() if line.strip()]
    except ValueError as error:
        raise AnsibleFilterError(f"The reading of the Colima VM (files/colima_vm.pl) printed something that is not JSON: {error}") from error
    record = next((item for item in records if item["name"] == profile), None)
    shared = _shared(record, home) if record is not None else []
    return {
        "exists": record is not None,
        "shared": shared,
        "wanted": wanted,
        "changes": [] if shared == sorted(wanted, key=lambda folder: str(folder["path"])) else [f"shared folders from {_text(shared)} to {_text(wanted)}"],
        "arguments": [argument for folder in wanted for argument in ("--mount", _argument(folder))],
        "previous": [_argument(folder) for folder in shared] or ["none"],
        "unrestorable": [folder["path"] for folder in shared if any(UNRESTORABLE.search(folder.get(key, "")) for key in ("path", "at"))],
    }


class _ComposeLoader(yaml.SafeLoader):
    """Reads a Compose file's own tags (!reset, !override) as the value they stand on."""


def _untagged(loader: yaml.SafeLoader, _suffix: str, node: yaml.Node) -> Any:
    if isinstance(node, yaml.MappingNode):
        return loader.construct_mapping(node, deep=True)
    if isinstance(node, yaml.SequenceNode):
        return loader.construct_sequence(node, deep=True)
    return loader.construct_object(yaml.ScalarNode("tag:yaml.org,2002:null", ""))


_ComposeLoader.add_multi_constructor("!", _untagged)


def cluster_colima_compose_binds(text: str, name: str, directory: str, home: str) -> list[str]:
    """Find what an operator's Compose file binds from the host: bind mounts, local volumes whose device is a folder, and the files of secrets and configs.

    :param text: the file. :param name: what to call it in a message. :param directory: the project directory, which a relative path starts from. :param home: what ~ and HOME stand for.
    :returns: one line each, ``<true when writable, else false> <absolute path>``, as cluster_colima_mounts_cut_off takes them.
    :raises AnsibleFilterError: if a path holds a variable other than HOME that has no default, whose value only Compose knows.
    """

    def resolved(source: str) -> str:
        def value(match: re.Match[str]) -> str:
            variable = match[1] or match[3]
            if variable is None:
                return "$"
            if variable == "HOME":
                return home
            if match[2] is None:
                raise AnsibleFilterError(f"{name} binds {source!r} from the host, and only Compose knows its {variable}, so whether the Colima VM shares the folder cannot be checked. Write the path out.")
            return match[2]

        return VARIABLE.sub(value, source)

    def absolute(path: str) -> str:
        return posixpath.normpath(posixpath.join(directory, re.sub(r"^~(?=/|$)", home, path)))

    found: list[str] = []

    def bind(path: str, writable: bool) -> None:
        found.append(f"{'true' if writable else 'false'} {absolute(path)}")

    document = yaml.load(text, Loader=_ComposeLoader) or {}  # noqa: S506 - a subclass of SafeLoader
    for service in (document.get("services") or {}).values():
        for volume in (service or {}).get("volumes") or []:
            if isinstance(volume, dict):
                if volume.get("type") == "bind":
                    bind(resolved(volume["source"]), not volume.get("read_only", False))
                continue
            source, _, rest = resolved(volume).partition(":")
            if rest and source.startswith(("/", ".", "~")):
                bind(source, "ro" not in rest.partition(":")[2].split(","))
    for volume in (document.get("volumes") or {}).values():
        options = (volume or {}).get("driver_opts") or {}
        if "bind" in str(options.get("o", "")).split(","):
            bind(resolved(options["device"]), True)
    for kind in ("secrets", "configs"):
        for entry in (document.get(kind) or {}).values():
            if entry.get("file"):
                bind(resolved(entry["file"]), False)
    return found


def cluster_colima_mounts_cut_off(binds: list[str], plan: dict[str, Any], home: str = "") -> list[str]:
    """Find the host folders containers bind-mount that the VM shares now and would no longer share, or only read-only.

    :param binds: one line per bind mount, ``<true when writable, else false> <source>``. :param plan: what cluster_colima_mounts_plan returned. :param home: the home directory, for binds no container has yet, which count under it whatever the VM shares now; left out for those of containers that exist.
    :returns: the sources, sorted, each once. A source outside every folder shared now, and the home when it is given, is one of the VM's own paths and is left out.
    """
    lost = set()
    for line in binds:
        writable, _, source = line.strip().partition(" ")
        if not any(_inside(source, folder) for folder in [*(folder.get("at", folder["path"]) for folder in plan["shared"]), *([home] if home else [])]):
            continue
        around = next((folder for folder in plan["wanted"] if _inside(source, folder["path"])), None)
        if around is None:
            lost.add(source)
        elif writable == "true" and not around["writable"]:
            lost.add(f"{source} (writable)")
    return sorted(lost)


class FilterModule:
    """Registers the Colima shared folder filters with Ansible."""

    def filters(self) -> dict[str, Any]:
        """Return the filters this plugin provides."""
        return {"cluster_colima_mounts": cluster_colima_mounts, "cluster_colima_mounts_plan": cluster_colima_mounts_plan, "cluster_colima_mounts_cut_off": cluster_colima_mounts_cut_off, "cluster_colima_compose_binds": cluster_colima_compose_binds}
