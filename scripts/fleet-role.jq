# The role controller's decision (see scripts/fleet-role.sh, which gathers the inputs and publishes the result): which hosts are fit to hold an etcd vote, and the swap the controller would make. Pure: nothing here reads the cluster or the clock.
#
# Inputs, as jq named arguments:
# - $config: the controller's settings (see scripts/fleet-role.sh for each), with `now` the time of the pass in epoch seconds, `expected_voters` the number of voters the cluster should hold at this moment (the target, or one more while a swap holds a new voter beside the old) `ignored_voters`, optional, the voters a swap in progress is taking out, which the gates do not hold to their health (a voter stepped down to etcd-only, or one that is down), and whose connections the others may lack, and `outgoing_voter`, optional, the voter a swap in progress is taking out whatever its state, which the gates also leave out while it is cut off (see cut_off below).
# - $nodes_file: the output of `kubectl get nodes -o json`, as --slurpfile gives it (a one-element array).
# - $probes_file: each node's probe entry (scripts/fleet-role-probe.sh), by node name, likewise: the summary of the probe's window of samples (window_summary in scripts/fleet-role-stats.jq), which the probe keeps to itself.
# - $previous_file: the status this program published on the last pass, or null on the first, likewise.
#
# Every threshold is derived, and every constant below is a fact about etcd or k3s with its source. The figures are read over a window of window_samples samples per peer pair, every one taken since the last membership change; a host with fewer, or whose window began before the change, is "unknown", never fit or unfit.

include "fleet-role-stats";

# etcd's tuning guide: the election timeout must be at least ten times the round trip between members, so a voter whose tail round trip passes a tenth of it is unfit.
def unfit_rtt_divisor: 10;

# etcd's tuning guide: the heartbeat interval is best at about 0.5 to 1.5 times the round trip. A candidate is fit only at the 0.5 end, where the heartbeat is twice the round trip, a twentieth of the election timeout since the election timeout is ten heartbeats. The gap between this and the unfit limit is the hysteresis, so a host does not alternate between the two on one noisy window.
def fit_rtt_divisor: 20;

# etcd's FAQ: a disk is fast enough when the WAL fsync tail is under 10 ms and the backend commit tail under 25 ms.
def wal_fsync_limit_ms: 10;
def backend_commit_limit_ms: 25;

# Linux's byte count of one kibibyte, MemAvailable being reported in kB that are kibibytes.
def kib: 1024;

# The Node condition k3s sets True on a member of etcd that votes (setEtcdStatusCondition in pkg/etcd/etcd.go). k3s labels a server as an etcd node when it joins, as a learner that does not vote until the leader promotes it, and does not remove the label when a member is removed, so the label alone is no evidence of a vote.
def voter_condition: "EtcdIsVoter";

def link_rank: {"wired": 0, "wifi": 1, "unknown": 2};

def round2: if . == null then null else (. * 100 | round) / 100 end;

def ready_condition: ((.status.conditions // []) | map(select(.type == "Ready")) | .[0]);

def condition_true($type): ((.status.conditions // []) | map(select(.type == $type)) | .[0].status) == "True";

# The pair figure of one observer towards one peer over the observer's window ($summary, its probe's entry): the worse of the TCP connect tail and etcd's own round trip tail (only a voter has the latter, keyed by the peer's etcd id), in milliseconds, with how many TCP readings it rests on.
def pair($summary; $peer; $peer_id):
  ($summary.tcp[$peer] // {p99_ms: null, readings: 0}) as $tcp
  | (if $peer_id == null then null else $summary.etcd_rtt_p99_ms[$peer_id] end) as $etcd_ms
  | {peer: $peer, readings: $tcp.readings,
     tcp_ms: $tcp.p99_ms,
     etcd_ms: $etcd_ms,
     ms: ([$tcp.p99_ms, $etcd_ms] | map(select(. != null)) | max)};

$config as $c
| $nodes_file[0] as $nodes
# An entry that is not a summary (one a probe from before summaries published, holding its raw samples) is no report: its host is unknown and a voter's gates do not hold until its probe publishes a summary.
| ($probes_file[0] | map_values(select(type == "object" and (.samples | type) == "number"))) as $probes
| $previous_file[0] as $previous
| $c.now as $now
| ($c.sample_seconds * window_samples) as $window_seconds
| ($c.election_timeout_ms / unfit_rtt_divisor) as $unfit_rtt_ms
| ($c.election_timeout_ms / fit_rtt_divisor) as $fit_rtt_ms
| (learner_stall_seconds + $window_seconds) as $cooldown_seconds
| ($c.sample_seconds * stale_after_samples) as $stale_seconds

# The nodes, with what the decision reads off each.
| [$nodes.items[]
   | (.metadata.labels // {}) as $labels
   | ($labels[$c.voter_label] == "true") as $labelled
   | ready_condition as $ready
   | {name: .metadata.name,
      ready: ($ready.status == "True"),
      ready_since: ($ready.lastTransitionTime | fromdateiso8601? // null),
      labelled: $labelled,
      voter: ($labelled and condition_true(voter_condition) and ((.metadata.annotations // {})[removed_annotation] // "") == ""),
      eligible: ($labels[$c.eligible_label] == "true"),
      pinned: ($labels[$c.pinned_label] == "true"),
      cordoned: (.spec.unschedulable // false),
      removed: (((.metadata.annotations // {})[removed_annotation] // "") != ""),
      agent_restarted_at: ((.metadata.annotations // {})[agent_restarted_annotation] // "" | fromdateiso8601? // null),
      regrade_level: $labels[$c.level_label]}] as $all
| ($all | map(select(.voter)) | sort_by(.name)) as $voters
| ($voters | map(.name)) as $voter_names

# The membership, and when it last changed: a voter set that differs from the last pass's. The first pass has nothing to compare with and treats the membership as settled, so its first window is not held back by a change it did not see.
| (if $previous == null then null
   elif $previous.membership.voters != $voter_names then $now
   else $previous.membership.changed_at end) as $changed_at
| (if $changed_at == null then null else $changed_at + $cooldown_seconds end) as $cooldown_until

# The storage quota a voter's etcd reports, the largest of them, or etcd's own default when no voter reports one.
| ([$voters[] | $probes[.name].etcd.quota_bytes | select(. != null)] | max // $c.default_quota_bytes) as $quota_bytes

# The voters every other voter has found cut off: each other voter's probe reported in the last stale_after_samples periods and holds a whole window of readings towards it, the last window_samples whether or not the membership changed among them, since a connect to a host's supervisor port says the same of it under any membership (a swap's own promotion changes it, and a window measured only since then would leave the voter it is taking out uncounted for a whole window), whose tail is the election timeout, the reading a connect that never completes gets, so at least two of its window's connects to it never completed (the tail of a whole window is its second largest reading). Only a host whose own path has failed is cut off from every peer at once; a slow link between two voters shows from those two alone. Read from its peers alone, so it stands when the voter's own probe cannot report, which a host starved of CPU or memory is the first to lose: its connections time out in both directions and so do its calls to the API. By name, with the voters that found it so.
| ($voter_names | map(. as $v
     | ($voter_names | map(select(. != $v))) as $others
     | ($others | map(select(. as $o | ($probes[$o].t // 0) >= ($now - $stale_seconds)
                                   and (pair($probes[$o]; $v; null) | .readings >= window_samples and .tcp_ms >= $c.election_timeout_ms)))) as $found
     | select(($others | length) > 0 and ($found | length) == ($others | length))
     | {key: $v, value: $found}) | from_entries) as $cut_off

| def measure($node):
    $node.name as $name
    | ($probes[$name] // {samples: 0, restarts: 0, over_limit_samples: 0, pressure_samples: 0, leader_changes: 0}) as $s
    # A window that began before the last membership change holds readings of the old membership; it is not judged until it has rolled past the change, which a full window does once window_samples samples have been taken since.
    | ($changed_at != null and $s.since != null and $s.since < $changed_at) as $predates
    | (if $node.voter then ($voter_names | map(select(. != $name))) else $voter_names end) as $peers
    | [$peers[] as $peer | pair($s; $peer; $probes[$peer].etcd_id)] as $pairs
    | ($pairs | map(.ms) | map(select(. != null)) | max) as $rtt_ms
    | ($pairs | max_by(.ms // 0) | .peer) as $rtt_peer
    | ($node.ready | not) as $not_ready
    | ($node.ready_since != null and $node.ready_since >= ($now - $window_seconds)) as $spell
    | {
        node: $node,
        reported_at: $s.t,
        fresh: ($s.t != null and $s.t >= ($now - $stale_seconds)),
        samples: $s.samples,
        predates_change: $predates,
        link: ($s.link // "unknown"),
        link_source: $s.link_source,
        interface: $s.iface,
        pairs: $pairs,
        rtt_ms: $rtt_ms,
        rtt_peer: $rtt_peer,
        pairs_complete: ($pairs | all(.readings >= window_samples)),
        wal_p99_ms: $s.wal_p99_ms,
        commit_p99_ms: $s.commit_p99_ms,
        fsync_p99_ms: $s.fsync_p99_ms,
        over_limit_samples: $s.over_limit_samples,
        pressure_max: $s.pressure_max,
        pressure_samples: $s.pressure_samples,
        min_available_bytes: (if $s.min_avail_kb == null then null else $s.min_avail_kb * kib end),
        restarts: $s.restarts,
        not_ready: $not_ready,
        not_ready_spell: $spell,
        leader_changes: $s.leader_changes,
        etcd: $s.etcd,
        cut_off_by: $cut_off[$name]
      };

  # What makes a measured host unfit, as sentences carrying their numbers; empty when nothing does. A voter is judged by the unfit round trip limit and the disk it serves etcd from, a candidate by the stricter fit limit and a disk probe. The round trip is a link's, and another node may be at fault for it; every other fault is the host's own.
  def rtt_faults($m):
    $m.node as $node
    | [
        (if $m.rtt_ms != null and $m.rtt_ms > (if $node.voter then $unfit_rtt_ms else $fit_rtt_ms end)
         then "round trip p99 to \($m.rtt_peer) is \($m.rtt_ms | round2) ms, over \(if $node.voter then $unfit_rtt_ms else $fit_rtt_ms end) ms (a \(if $node.voter then "tenth" else "twentieth" end) of the \($c.election_timeout_ms) ms election timeout)"
         else empty end)
      ];

  def own_faults($m):
    $m.node as $node
    | [
        (if $node.voter then
           (if $m.wal_p99_ms != null and $m.wal_p99_ms >= wal_fsync_limit_ms then "WAL fsync p99 is \($m.wal_p99_ms | round2) ms, not under \(wal_fsync_limit_ms) ms" else empty end),
           (if $m.commit_p99_ms != null and $m.commit_p99_ms >= backend_commit_limit_ms then "backend commit p99 is \($m.commit_p99_ms | round2) ms, not under \(backend_commit_limit_ms) ms" else empty end)
         else
           (if $m.fsync_p99_ms != null and $m.fsync_p99_ms >= wal_fsync_limit_ms then "fdatasync p99 is \($m.fsync_p99_ms | round2) ms, not under \(wal_fsync_limit_ms) ms" else empty end)
         end),
        (if $m.over_limit_samples > 0 then "memory was over the regrade limit in \($m.over_limit_samples) of \($m.samples) samples" else empty end),
        (if $m.min_available_bytes != null and $m.min_available_bytes < $quota_bytes then "MemAvailable fell to \(($m.min_available_bytes / 1048576) | round) MiB, under etcd's \(($quota_bytes / 1048576) | round) MiB storage quota" else empty end),
        (if $m.not_ready then "the node is not Ready" elif $m.not_ready_spell then "the node was not Ready within the last \($window_seconds) s" else empty end),
        (if $m.restarts > 0 then "k3s restarted \($m.restarts) time(s) in the window" else empty end),
        (if $m.cut_off_by != null then "every other voter's connects to it timed out in the tail of a whole window (\($m.cut_off_by | join(", ")))" else empty end)
      ];

  def faults($m): rtt_faults($m) + own_faults($m);

  # The signals no sample of the window could read but that do not withhold a verdict, by name: memory pressure, on a kernel without pressure stall information, where the regrade limit (which needs both pressure and a low MemAvailable) cannot be reached and MemAvailable is judged against the storage quota alone.
  def unknown_signals($m): if $m.samples > 0 and $m.pressure_samples == 0 then ["memory pressure"] else [] end;

  # What is missing for a verdict, as sentences; empty when the readings are all there.
  def gaps($m):
    $m.node as $node
    | [
        (if $m.reported_at == null then "no probe report" elif ($m.fresh | not) then "the probe's last report is \($now - $m.reported_at) s old" else empty end),
        (if $m.predates_change then "the probe's window began before the last membership change at \($changed_at)"
         elif $m.samples < window_samples then "\($m.samples) of \(window_samples) samples since the last membership change" else empty end),
        (if ($m.pairs | length) == 0 then "no voter to measure against"
         elif ($m.pairs_complete | not) then "fewer than \(window_samples) round trip readings to some voter" else empty end),
        (if $node.voter and ($m.wal_p99_ms == null or $m.commit_p99_ms == null) then "no etcd disk readings" else empty end),
        (if ($node.voter | not) and $m.fsync_p99_ms == null then "no fdatasync reading yet" else empty end)
      ];

  def disk_ms($m): $m.node.voter as $voter | if $voter then $m.wal_p99_ms else $m.fsync_p99_ms end;

  def rank($m): [(link_rank[$m.link] // link_rank.unknown), ($m.rtt_ms // infinite), (disk_ms($m) // infinite), $m.node.name];

  # A measurement as if $peer were not a voter: a candidate is judged against the voters that would remain, since a slow link to the very voter it would replace says nothing against it.
  def without($peer):
    .pairs |= map(select(.peer != $peer))
    | (.pairs | map(.ms) | map(select(. != null)) | max) as $rtt
    | .rtt_ms = $rtt
    | .rtt_peer = (.pairs | max_by(.ms // 0) | .peer)
    | .pairs_complete = (.pairs | all(.readings >= window_samples));

  def host($node):
    measure($node) as $m
    | gaps($m) as $gaps
    | faults($m) as $faults
    | {name: $node.name,
       role: (if $node.voter then "voter" else "standby" end),
       eligible: $node.eligible,
       pinned: $node.pinned,
       cordoned: $node.cordoned,
       # A voter its peers have found cut off is unfit on their readings, whatever its own probe has failed to report: being cut off is what keeps that probe from reporting.
       verdict: (if $m.cut_off_by != null then "unfit" elif ($gaps | length) > 0 then "unknown" elif ($faults | length) > 0 then "unfit" else "fit" end),
       reasons: (if $m.cut_off_by == null and ($gaps | length) > 0 then $gaps else $faults end),
       link: $m.link,
       link_source: $m.link_source,
       samples: $m.samples,
       unknown_signals: unknown_signals($m),
       figures: {rtt_p99_ms: ($m.rtt_ms | round2), rtt_peer: $m.rtt_peer,
                 wal_fsync_p99_ms: ($m.wal_p99_ms | round2), backend_commit_p99_ms: ($m.commit_p99_ms | round2), fdatasync_p99_ms: ($m.fsync_p99_ms | round2),
                 psi_avg300_max: ($m.pressure_max | round2),
                 min_available_mib: (if $m.min_available_bytes == null then null else ($m.min_available_bytes / 1048576 | round) end),
                 leader_changes: $m.leader_changes, restarts: $m.restarts},
       rank: rank($m),
       m: $m};

  # Hosts reported: every voter, and every eligible host that is not one.
  ([$all[] | select(.voter or .eligible)] | sort_by(.name) | map(host(.))) as $measured

# Every link a probe measured, between two hosts, as the worse of the two ends' tails (a standby measures its links to the voters alone, so those have one end's).
| ([$measured[] | .name as $a | .m.pairs[] | select(.ms != null) | {ends: ([$a, .peer] | sort), ms}]
   | group_by(.ends) | map({ends: .[0].ends, ms: (map(.ms) | max)})) as $links

# The best of a host's links to the voters other than $excluded, in milliseconds: how fast its path is where the link in question plays no part. Links to the voters alone, since every host measures those (a voter's to a standby is the standby's one-sided reading). Null when it has no other.
| def elsewhere($host; $excluded):
    [$links[] | select((.ends | index($host)) != null and (.ends | index($excluded)) == null)
     | select(.ends | map(select(. != $host)) | .[0] as $other | $voter_names | index($other) != null) | .ms] | min;

  # The end at fault for a slow link between $host and $peer: the one whose other links are slower too, since a node on a poor path is slow to every peer and a node on a good one is fast to its others. Both ends when their other links are as fast as each other's, or one has none to compare.
  def at_fault($host; $peer):
    elsewhere($host; $peer) as $own
    | elsewhere($peer; $host) as $theirs
    | if $own == null or $theirs == null or $own == $theirs then [$host, $peer] | sort
      elif $theirs > $own then [$peer]
      else [$host] end;

  # The nodes an unfit verdict is attributed to: for its round trip, the end at fault for the slow link to its worst peer; for any other fault (its own disk, memory, readiness or restarts), the host itself. Empty for a verdict that is not unfit.
  def attributed($h):
    if $h.verdict != "unfit" then []
    else (if (rtt_faults($h.m) | length) > 0 then at_fault($h.name; $h.m.rtt_peer) else [] end) + (if (own_faults($h.m) | length) > 0 then [$h.name] else [] end) | unique end;

  ($measured | map(. + {attributed_to: attributed(.)})) as $hosts
| ([$hosts[] | select(.eligible)] | length) as $eligible_count
| ($all | map(select(.voter))) as $voter_nodes

# Why no swap may start now whatever the hosts' fitness: the epic's conditions on the cluster as a whole, as `gates`, which hold for a swap by command as well as by decision, and the cooldown after a membership change or a voter's restart by its host agent, which only a decision waits out. A voter a swap in progress is taking out (`ignored_voters`) is held to none of the gates on its own health, and its peers may lack their connection to it. It is still an etcd member until k3s removes it, whether or not its Node still says EtcdIsVoter (a server stepped down to etcd-only runs no kubelet), so the members etcd lists include it.
# The gates with $ignored left out of the health checks, with the membership figures they rest on, as {gates, known_members, departed}.
| def gate_state($ignored):
    # How many members each voter's fresh probe report says etcd lists, by voter, null for a voter with no fresh report or no reading: a rollback is settled once every voter lists the target and no more.
    ($voter_names | map({key: ., value: (if ($probes[.].t // 0) >= ($now - $stale_seconds) then $probes[.].etcd.known_members else null end)}) | from_entries) as $known_members
  | ($voter_names | map(select(. as $v | $ignored | index($v) | not))) as $judged
  # A voter a swap is taking out that no longer says EtcdIsVoter has left etcd once every voter it does not ignore reports, fresh, that etcd lists as many members as there are voters: each voter is a member, so those members are the voters and nothing else. Its Node's etcd label and the absence of k3s's removed-node-name annotation say nothing then, since a server that is still running sets the label again and k3s clears the annotation when a server rejoins under a new name (pkg/etcd/metadata_controller.go and member_controller.go); counting it there would expect a member etcd does not have, for ever.
  | (($judged | length) > 0 and ($judged | all(. as $v | $known_members[$v] == ($voters | length)))) as $etcd_lists_the_voters
  | ([$all[] | select(.name as $n | $ignored | index($n)) | select(.labelled and (.removed | not))]) as $ignored_labelled
  | (if $etcd_lists_the_voters then $ignored_labelled | map(select(.voter | not) | .name) else [] end) as $departed
  | ($ignored_labelled | map(select(.name as $n | $departed | index($n) | not))) as $ignored_members
  | ($ignored_members | map(select(.voter | not)) | length) as $held_members
  | (($voters | length) + $held_members) as $members_expected
  # The voters expected, as the controller was told, less a departed voter, which it counted as one of the swap's two.
  | ($c.expected_voters - ($departed | length)) as $expected_voters
  | ([
      (if $members_expected != $expected_voters then "there are \($members_expected) voters, not the \(if $expected_voters == $c.target then "target \($c.target)" else "expected \($expected_voters) (the target \($c.target) and the new voter a swap holds)" end)" else empty end),
      ($all[] | select(.name as $n | $ignored | index($n) | not) | select(.labelled and (.voter | not)) | if .removed then "node \(.name) is a member k3s has removed: it still carries the etcd label" else "node \(.name) is a member but not a voter: it carries the etcd label without \(voter_condition)=True" end),
      ($voter_nodes[] | select(.name as $n | $ignored | index($n) | not) | select(.regrade_level != null) | "voter \(.name) is at regrade level \(.regrade_level), below full"),
      ($voter_nodes[] | select(.name as $n | $ignored | index($n) | not) | select(.ready | not) | "voter \(.name) is not Ready"),
      ($judged[] as $v | $probes[$v] as $last | $last.etcd as $e
         | if $last == null or $last.t == null or $last.t < ($now - $stale_seconds) then "voter \($v) has no probe report in the last \($stale_seconds) s"
           elif $e == null then "etcd's state on voter \($v) is unknown"
           elif ($e.has_leader | not) then "voter \($v) reports no leader"
           elif $e.is_learner then "voter \($v) is a learner"
           elif $e.known_members != $members_expected then "voter \($v) knows \($e.known_members) members, not the \($members_expected) voters: a learner or a member that has not started"
           elif $e.active_peers > ($members_expected - 1) or $e.active_peers < ($members_expected - 1 - ($ignored_members | length)) then "voter \($v) is connected to \($e.active_peers) of its \($members_expected - 1) peers"
           else empty end)
    ]) as $gates
  | {gates: $gates, known_members: $known_members, departed: $departed};

([
    (if $cooldown_until != null and $now < $cooldown_until then "the membership changed at \($changed_at), and the cooldown lasts until \($cooldown_until)" else empty end),
    # A voter its host agent has just recreated was away on purpose. Its own restart and its peers' connects to it that timed out stay in every window until a window has passed, and would have a healthy voter, or a peer of it, swapped out for them.
    ($voters[] | select(.agent_restarted_at != null and $now < .agent_restarted_at + $window_seconds) | "voter \(.name) was restarted by its host agent at \(.agent_restarted_at), and no swap is decided until a window has passed, at \(.agent_restarted_at + $window_seconds)")
  ]) as $cooldown_blocks

# Which hosts' unfit verdicts each node accounts for, by node.
| ([$hosts[] | .name as $h | .attributed_to[] | {node: ., host: $h}] | group_by(.node) | map({key: .[0].node, value: map(.host)}) | from_entries) as $attribution

# The swap. A slow link makes both of its ends unfit, since a voter is unfit when its round trip to any other voter is, so the voter to replace is the one at fault: the unfit voter the most hosts' unfit verdicts are attributed to, the worst-ranked among those with as many. It goes out only if it is eligible and not pinned; when it is not, replacing a voter that shares a slow link with it would fix nothing, so nothing is swapped. The best fit eligible standby that ranks above it comes in, judged against the voters that would remain.
| ([$hosts[] | select(.role == "voter" and .verdict == "unfit") | . + {accounts_for: ($attribution[.name] // [] | length)}] | sort_by(.rank) | reverse | sort_by(-.accounts_for) | first) as $culprit
| (if $culprit != null and $culprit.eligible and ($culprit.pinned | not) then $culprit else null end) as $out
# The gates leave out, beside the voters a swap in progress ignores, a voter its peers have found cut off when it is the one to go, or the one a swap in progress is taking out: its own health is what it is going out for, and holding a swap to it would keep a cut-off voter in for as long as it stays cut off. The other voters are still held to every gate, and a swap still holds at most one more voter than the target.
| (($c.ignored_voters // []) + ([$out.name, $c.outgoing_voter] | map(select(. != null and $cut_off[.] != null))) | unique) as $ignored
| gate_state($ignored) as $gate_state
| $gate_state.gates as $gates
| ($gates + $cooldown_blocks) as $blocks
| ([$hosts[] | select(.role == "standby" and .eligible and (.cordoned | not))
    | (if $out == null then .m else (.m | without($out.name)) end) as $m
    | select((gaps($m) | length) == 0 and (faults($m) | length) == 0)
    | . + {rank: rank($m)}] | sort_by(.rank)) as $fit_candidates
| ($fit_candidates | map(select($out != null and .rank < $out.rank)) | first) as $in
| (if $eligible_count == 0 then ["no host is marked eligible"]
   elif $eligible_count < $c.target then ["\($eligible_count) hosts are eligible, fewer than the target \($c.target)"]
   else [] end) as $shortfall
| (if $culprit == null then
     {action: "none", swap: null, because: (["no voter is unfit"] + $shortfall)}
   elif $out == null then
     {action: "none", swap: null, because: (["voter \($culprit.name) is the most at fault and is pinned or not marked eligible, so it is not replaced"] + $shortfall)}
   elif $in == null then
     {action: "none", swap: null, because: (["voter \($out.name) is unfit and no eligible standby is fit and ranks above it"] + $shortfall)}
   elif ($blocks | length) > 0 or ($shortfall | length) > 0 then
     {action: "none", swap: null, because: ($blocks + $shortfall), wanted: {out: $out.name, in: $in.name}}
   else
     {action: "swap", swap: {out: $out.name, in: $in.name}, because: ["voter \($out.name) is unfit (\($out.reasons | join("; "))) and \($in.name) is fit against the voters that would remain and ranks above it"]}
   end) as $decision

| {
    config: {target: $c.target, max_servers: $c.max_servers, election_timeout_ms: $c.election_timeout_ms,
             unfit_rtt_ms: $unfit_rtt_ms, fit_rtt_ms: $fit_rtt_ms, wal_fsync_limit_ms: wal_fsync_limit_ms, backend_commit_limit_ms: backend_commit_limit_ms,
             window_samples: window_samples, sample_seconds: $c.sample_seconds, window_seconds: $window_seconds, cooldown_seconds: $cooldown_seconds,
             quota_bytes: $quota_bytes},
    membership: {voters: $voter_names, known_members: $gate_state.known_members, departed: $gate_state.departed, changed_at: $changed_at, cooldown_until: $cooldown_until},
    hosts: ($hosts | map({key: .name, value: del(.name, .rank, .m)}) | from_entries),
    attribution: $attribution,
    # The path into each voter from the other nodes (inbound_path in scripts/fleet-role-stats.jq), which shows a voter whose VM's network holds its frames while the host and the node in it see nothing.
    paths: ($voter_names | map({key: ., value: inbound_path($probes; .; $now; $stale_seconds; $c.election_timeout_ms; del(.since_ready))}) | from_entries),
    ranking: ($hosts | map(select(.verdict == "fit")) | sort_by(.rank) | map(.name)),
    gates: $gates,
    blocks: $blocks,
    decision: $decision
  }
