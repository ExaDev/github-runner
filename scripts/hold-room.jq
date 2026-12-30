# Which node each Pending runner pod of the room-holding PriorityClass should be nominated to, run by scripts/hold-room.sh each poll. The input is a PodList of every pod that has not finished; $nodes is a slurped NodeList.
#
# A pod larger than the runner pods around it can wait without limit on a busy cluster: each time a small pod finishes, another small one takes its place before enough is free at once for the large one. kube-scheduler holds room for a pod whose status.nominatedNodeName is set: when it filters that node for a pod of equal or lower priority, it counts the nominated pod as already there (pkg/scheduler/framework/runtime/framework.go, addNominatedPods). Nothing is preempted and nothing is reserved while no such pod waits. The class must have preemptionPolicy Never: the preemption plugin clears the nomination of a pod that could preempt and finds no victim.
#
# Output: [{namespace, name, node}] for each pod whose nomination should change; node is "" to withdraw one.

include "autoscaler-quantity";
include "autoscaler-pack";
include "autoscaler-node";

def request: {cpu: pod_request("cpu"), memory: pod_request("memory")};

def total($pods): reduce ($pods[] | .spec | request) as $r ({cpu: 0, memory: 0}; .cpu += $r.cpu | .memory += $r.memory);

# Whether the node satisfies the pod's required node affinity, for the label operators a runner template can use. Any other operator or a matchFields term stops the program: a node wrongly taken as usable would hold room the pod can never have.
def expression_holds($labels):
  .key as $key
  | if .operator == "In" then ($labels | has($key)) and (.values | index($labels[$key])) != null
    elif .operator == "NotIn" then ($labels | has($key) | not) or (.values | index($labels[$key])) == null
    elif .operator == "Exists" then $labels | has($key)
    elif .operator == "DoesNotExist" then $labels | has($key) | not
    else error("unsupported node affinity operator \(.operator)") end;

def term_holds($labels):
  if .matchFields then error("unsupported node affinity matchFields") else all(.matchExpressions[]?; expression_holds($labels)) end;

def affinity_holds($spec):
  (.metadata.labels // {}) as $labels
  | $spec.affinity.nodeAffinity.requiredDuringSchedulingIgnoredDuringExecution.nodeSelectorTerms as $terms
  | $terms == null or any($terms[]; term_holds($labels));

def preference($spec):
  (.metadata.labels // {}) as $labels
  | [$spec.affinity.nodeAffinity.preferredDuringSchedulingIgnoredDuringExecution[]? | select(.preference | term_holds($labels)) | .weight] | add // 0;

def is_holder: .spec.priorityClassName == $class;

def is_runner: .metadata.labels["actions-ephemeral-runner"] == "True";

def unschedulable: any(.status.conditions[]?; .type == "PodScheduled" and .status == "False" and .reason == "Unschedulable");

.items as $pods
| [$pods[] | select(is_holder and .spec.nodeName == null and .metadata.deletionTimestamp == null and unschedulable)]
| sort_by(.metadata.creationTimestamp, .metadata.name)
| reduce .[] as $pod ({held: {}, changes: []};
    ($pod.spec | request) as $want
    | ($pod.status.nominatedNodeName // "") as $current
    | .held as $held
    | [$nodes[0].items[]
       | select(unplaceable($pod.spec) == "" and affinity_holds($pod.spec))
       | .metadata.name as $node
       | [$pods[] | select(.spec.nodeName == $node)] as $on
       # What stays whatever happens: every pod that is not an ephemeral runner, and the large pods already running here.
       | total([$on[] | select(is_holder or (is_runner | not))]) as $fixed
       | total($on) as $now
       | ($held[$node] // {cpu: 0, memory: 0}) as $taken
       | {cpu: (.status.allocatable.cpu | amount("cpu")), memory: (.status.allocatable.memory | amount("memory"))} as $all
       | select($all.cpu - $fixed.cpu - $taken.cpu >= $want.cpu and $all.memory - $fixed.memory - $taken.memory >= $want.memory)
       | {node: $node,
          # The share of the request free now: the node nearest to taking the pod.
          free: ([(if $want.cpu > 0 then ($all.cpu - $now.cpu - $taken.cpu) / $want.cpu else empty end), (if $want.memory > 0 then ($all.memory - $now.memory - $taken.memory) / $want.memory else empty end), 1] | min),
          preference: preference($pod.spec)}
     ] as $feasible
    # A nomination that can still be met stays, so that the room drained for it is not given up for a node that looks freer for one poll.
    | (if any($feasible[]; .node == $current) then $current
       else ($feasible | sort_by(.free, .preference, .node) | last | .node) // "" end) as $node
    | if $node != "" then .held[$node] = {cpu: ((.held[$node].cpu // 0) + $want.cpu), memory: ((.held[$node].memory // 0) + $want.memory)} else . end
    | if $node != $current then .changes += [{namespace: $pod.metadata.namespace, name: $pod.metadata.name, node: $node}] else . end)
| .changes
