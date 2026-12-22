# The role controller's vote-only state (see scripts/fleet-role.sh, which gathers the inputs and carries out the actions this names): which servers keep their etcd vote and take no new pod because the host beneath them is overloaded, the path into them is slow or they keep dropping out. Pure: nothing here reads the cluster or the clock.
#
# Included with `include "fleet-role-vote-only";` and jq -L naming this directory. `vote_only($s)` takes one object:
# - config: `now` (epoch seconds), `election_timeout_ms`, `sample_seconds`, `voter_label` and `eligible_label` (the Node labels the controller reads) and `vote_only` (false lifts the state wherever the controller set it and sets it nowhere).
# - nodes: the Nodes, as `kubectl get nodes -o json` lists them (the `items`).
# - probes: each node's probe entry (scripts/fleet-role-probe.sh), by node name.
# - previous: what this returned as `hosts` on the last pass, or null.
#
# It returns {hosts, actions}. hosts holds, by node, what the next pass reads back (`ready`, `transition` and `spells`) and what an owner reads: whether the node is `held`, since when, the `reasons` to hold it, what a lift is `waiting` for and the figures. actions are {kind: "hold", node, since, reasons} and {kind: "release", node}.
#
# The state is a NoSchedule taint and not a cordon. A Node has one cordon flag with no owner, which a person, a regrade step, a VM resize and a role switch each set and clear, so none of them could tell another's from its own. A taint of this key and value is the controller's alone: nothing else lifts it, and lifting it leaves every cordon and every other taint as it was. NoSchedule leaves the pods already running there to finish.
#
# Every threshold is derived, and every constant below is a fact with its source.

include "fleet-role-stats";

def vote_only_taint_key: "github-runner.exadev.com/vote-only";
# Who set the taint, as its value.
def vote_only_taint_value: "fleet-role";
def vote_only_taint_effect: "NoSchedule";
# The annotation that says when the taint was set and why, as JSON.
def vote_only_annotation: vote_only_taint_key;

# How long a job may run by default, 360 minutes (timeout-minutes in GitHub's workflow syntax). Two spells within it mean a job that started after the first could not have finished.
def longest_default_job_seconds: 360 * 60;

# How many stalls of an election timeout or longer within a window are a burst: two, so that one never decides. A server that is not run for an election timeout has missed every heartbeat in it, and its peers hold an election or, when it leads, do without a leader.
def burst_stalls: 2;

# Overload is steady when half the readings of a window show it. Each reading is the longest hold-up in a whole election timeout, so this is a late heartbeat in every election timeout or so, the same as path_reading asks of single connects.
def sustained_percentile: 50;

def round2: if . == null then null else (. * 100 | round) / 100 end;

# A list of names as a sentence has it.
def listed: if length < 2 then join("") else "\(.[:-1] | join(", ")) and \(.[-1])" end;

def vote_only($s):
  $s.config as $c
  | $c.now as $now
  # A process that is not run for a heartbeat sends or answers that heartbeat a whole interval late, which is when etcd's own log says the server is likely overloaded. Overload holds at sustained_percentile and is over at tail_percentile.
  | ($c.election_timeout_ms / heartbeats_per_election) as $heartbeat_ms
  | ($c.sample_seconds * stale_after_samples) as $stale_seconds
  # The nodes whose probes report, or will again: a voter or an eligible host, and Ready.
  | [$s.nodes[] | select((.metadata.labels // {}) | .[$c.voter_label] == "true" or .[$c.eligible_label] == "true")
      | select((.status.conditions // []) | any(.type == "Ready" and .status == "True")) | .metadata.name] as $readers
  | ($c.sample_seconds * window_samples) as $window_seconds

  # The times the node stopped being Ready, within the longest a default job runs. A pass sees a spell while it lasts, or, when the node went and came back between two passes, by its Ready condition having changed since the last one. A change between two states that are both not Ready (False, then Unknown) is one spell.
  | def spells($previous; $ready; $transition):
      (($previous.spells // [])
       + (if ($ready | not) and ($previous == null or $previous.ready) then [$transition]
          elif $ready and $previous != null and $previous.ready and $previous.transition != $transition then [$transition]
          else [] end))
      | map(select(. > $now - longest_default_job_seconds));

  [$s.nodes[]
   | .metadata.name as $name
   | (.metadata.labels // {}) as $labels
   | ((.status.conditions // []) | map(select(.type == "Ready")) | .[0]) as $condition
   | ($condition.status == "True") as $ready
   | ($condition.lastTransitionTime | fromdateiso8601? // null) as $transition
   | ($labels[$c.voter_label] == "true") as $server
   | ([(.spec.taints // [])[] | select(.key == vote_only_taint_key)]) as $taints
   | ($taints | any(.value == vote_only_taint_value and .effect == vote_only_taint_effect)) as $held
   # The probe measures these alone, so on any other node nothing could ever say that the state may be lifted.
   | select($held or $server or $labels[$c.eligible_label] == "true")
   | ($server or $labels[$c.eligible_label] == "true") as $measured
   | spells($s.previous[$name]; $ready; $transition) as $spells
   | (if $ready and $transition != null then $now - $transition else 0 end) as $run
   # A run of Ready counts for something only when it is longer than each of the runs the host has already broken: one that drops out every forty minutes has shown nothing by staying up for thirty.
   | ([$window_seconds, (range(1; $spells | length) | $spells[.] - $spells[. - 1])] | max) as $run_needed
   | (($spells | length) > 1 and $run < $run_needed) as $flapping
   # The readings since the node last became Ready: those before an outage say nothing of the host that came back.
   | ([($s.probes[$name].samples // [])[] | select($transition == null or .t >= $transition)] | .[-window_samples:]) as $samples
   | [$samples[] | .late_ms | select(. != null)] as $late
   | ($samples[-1].t != null and $samples[-1].t >= $now - $stale_seconds and ($late | length) >= window_samples) as $read
   | [$samples[] | .stall_ms | select(. != null and . >= $c.election_timeout_ms)] as $stalls
   | ($late | nearest_rank(sustained_percentile)) as $late_typical
   | ($late | nearest_rank(tail_percentile)) as $late_tail
   # The path into the server as the other nodes find it (inbound_path). Connects made while the server was not Ready are left out, since they fail on any path.
   | (reduce ($readers[] | select(. != $name)) as $reader ({};
        .[$reader] = (($s.probes[$reader] // {}) | .samples = [(.samples // [])[] | select($transition == null or .t >= $transition)]))) as $readings
   | inbound_path(if $server then $readings else {} end; $name; $now; $stale_seconds; $c.election_timeout_ms) as $path
   # With no other node to read it, nothing could ever say the path is clear.
   | ($server and any($readers[]; . != $name)) as $path_read
   | [
       (if $flapping then "the node stopped being Ready \($spells | length) times in the last \(longest_default_job_seconds) s, the last \($now - $spells[-1]) s ago" else empty end),
       (if $read and $late_typical >= $heartbeat_ms then "the node's processes were held up for \($late_typical | round2) ms or more in half of \($late | length) samples, not under a heartbeat (\($heartbeat_ms) ms)" else empty end),
       (if ($stalls | length) >= burst_stalls then "the node's processes were not run for an election timeout (\($c.election_timeout_ms) ms) or longer in \($stalls | length) of the last \($samples | length) sample periods, the longest \($stalls | max | round2) ms" else empty end),
       (if $ready and $path.slow then "the path into the node is slow from \($path.by | keys | listed): each had late connects (a heartbeat, \($heartbeat_ms) ms, or more), at least \([$path.by[].late] | min) in a window" else empty end)
     ] as $reasons
   | [
       (if $flapping then "a run of Ready of \($run_needed) s, longer than any it has broken" elif $ready | not then "the node to be Ready" else empty end),
       (if $read | not then "a fresh window of \(window_samples) readings since the node became Ready"
        elif $late_tail >= $heartbeat_ms then "the \(tail_percentile)th percentile of how long processes are held up, \($late_tail | round2) ms, to be under a heartbeat (\($heartbeat_ms) ms)" else empty end),
       (if ($stalls | length) > 0 then "a window without a stall of an election timeout (\($c.election_timeout_ms) ms), of which the last holds \($stalls | length)" else empty end),
       (if $path_read and ($path.clear | not) then "another node to find the path into the node clear: the \(tail_percentile)th percentile of its connects, over a fresh window since the node became Ready, under a heartbeat (\($heartbeat_ms) ms)" else empty end)
     ] as $waiting
   | (if $held then
        (if $c.vote_only and $measured and ($waiting | length) > 0 then null else "release" end)
      elif $c.vote_only and $server and ($reasons | length) > 0 and ($taints | length) == 0 then "hold"
      else null end) as $action
   | {
       name: $name,
       action: $action,
       ready: $ready,
       transition: $transition,
       spells: $spells,
       held: ($action == "hold" or ($held and $action != "release")),
       since: (if $action == "hold" then $now elif $held and $action != "release" then ((.metadata.annotations // {})[vote_only_annotation] // "null" | fromjson? | .since?) else null end),
       reasons: $reasons,
       waiting: (if $action == "hold" or ($held and $action != "release") then $waiting else [] end),
       figures: {ready_run_seconds: $run, ready_run_needed_seconds: $run_needed, held_up_p50_ms: ($late_typical | round2), held_up_p99_ms: ($late_tail | round2), stalls: ($stalls | length), readings: ($late | length), paths: $path.by}
     }] as $hosts
  | {
      hosts: ($hosts | map({key: .name, value: del(.name, .action)}) | from_entries),
      actions: [$hosts[] | select(.action != null) | if .action == "hold" then {kind: "hold", node: .name, since, reasons} else {kind: "release", node: .name} end]
    };
