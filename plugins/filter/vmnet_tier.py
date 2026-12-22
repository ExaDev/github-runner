"""Filters the github_runner_cluster role reads a Colima profile's network bridge with: which running socket_vmnet serves the profile, and whether that process runs in the darwin background tier, where Apple silicon runs it only on the efficiency cores."""

from __future__ import annotations

import posixpath
import re
from typing import Any

from ansible.errors import AnsibleFilterError

# The bridge Colima runs for a profile with a reachable address. It is started through sudo, which stays its parent with the same arguments, so the program name tells the two apart.
SOCKET_VMNET = "socket_vmnet"
# taskinfo's lines for the task's requested app type and its effective darwin background state (taskinfo prints them under "requested policy" and "effective policy").
APPTYPE_LINE = re.compile(r"^\s*req apptype:\s*(\S+)\s*$", re.MULTILINE)
DARWIN_BG_LINE = re.compile(r"^\s*eff darwin BG:\s*(YES|NO)\s*$", re.MULTILINE)
# The app type launchd gives a job whose ProcessType is Background (launchd.plist(5)), which every process it starts inherits.
BACKGROUND_APPTYPE = "TASK_APPTYPE_DAEMON_BACKGROUND"


def cluster_socket_vmnet_pids(listing: Any, socket: Any) -> list[int]:
    """Return the ids of the socket_vmnet processes that serve this socket.

    :param listing: ``ps -axww -o pid=,args=``: a process id and its full command line per line.
    :param socket: The absolute path of the profile's vmnet socket, ``<COLIMA_HOME>/<profile>/daemon/vmnet.sock``, which socket_vmnet takes as its last argument.
    :returns: The ids, in the listing's order; empty when none runs, as with a profile that has no reachable address.
    :raises AnsibleFilterError: either value is not a string, or the socket is not an absolute path.
    """
    if not isinstance(listing, str) or not isinstance(socket, str):
        raise AnsibleFilterError("The process listing and the socket must be strings.")
    if not posixpath.isabs(socket):
        raise AnsibleFilterError(f"The vmnet socket {socket!r} is not an absolute path.")
    found = []
    for line in listing.splitlines():
        fields = line.split()
        if len(fields) >= 3 and fields[0].isdigit() and posixpath.basename(fields[1]) == SOCKET_VMNET and fields[-1] == socket:
            found.append(int(fields[0]))
    return found


def cluster_task_tier(report: Any) -> dict[str, Any]:
    """Return the app type and background state ``taskinfo <pid>`` reports for a process.

    :param report: What ``taskinfo <pid>`` printed.
    :returns: ``apptype`` (the requested app type), ``darwin_bg`` (the effective darwin background state) and ``background``, true when either puts the process in the background tier.
    :raises AnsibleFilterError: the report lacks either line, as when the process has exited or taskinfo's layout has changed, so that a report that cannot be read is never taken for a process outside the tier.
    """
    if not isinstance(report, str):
        raise AnsibleFilterError("The taskinfo report must be a string.")
    apptype = APPTYPE_LINE.search(report)
    darwin_bg = DARWIN_BG_LINE.search(report)
    if apptype is None or darwin_bg is None:
        raise AnsibleFilterError(f"taskinfo's report has no 'req apptype' or no 'eff darwin BG' line, so the process's tier cannot be read: {report.strip()[:200]!r}")
    background = darwin_bg.group(1) == "YES"
    return {"apptype": apptype.group(1), "darwin_bg": background, "background": background or apptype.group(1) == BACKGROUND_APPTYPE}


class FilterModule:
    """The vmnet tier filters."""

    def filters(self) -> dict[str, Any]:
        """Return the filters this plugin provides."""
        return {"cluster_socket_vmnet_pids": cluster_socket_vmnet_pids, "cluster_task_tier": cluster_task_tier}
