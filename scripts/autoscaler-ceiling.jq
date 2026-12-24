# How many runner pods of the autoscaler's pooled scale sets the nodes can place now, run by scripts/autoscaler.sh each poll. The input is a PodList of every pod that has not finished (the API server's field selector leaves out Succeeded and Failed, as the scheduler does); $nodes is a slurped NodeList, $templates the slurped runner pod specs, one per pooled scale set, and $pooled the namespaces those scale sets' runner pods run in.
#
# A node counts when some pooled scale set's runner pods could be placed on it: it carries that set's nodeSelector, is Ready, is not cordoned, and the set's tolerations match each of its NoSchedule and NoExecute taints. The sets may tolerate different taints (a voter tainted against privileged sets, say), so each counted node records which sets may use it. What a counted node has free for pooled runners is its allocatable cpu and memory less the requests of the pods on it that are not pooled runner pods, and its pod capacity less those pods. The pooled runner pods are left out so that the runners already running never lower the ceiling they are counted in. Each set counts at its own request (scripts/autoscaler-pack.jq).
#
# Any figure that is missing or is not a Kubernetes quantity stops the program with an error, so the autoscaler never acts on a ceiling worked out from part of the cluster.
#
# Output: {ceiling, capacity, nodes: [{name, runners}], skipped: [{name, reason}]}, where capacity is what autoscaler-pack.jq describes, its sets in the order of $templates, and ceiling and runners are what it holds with no particular mix of runners asked for.

# The quantity parsing shared with the usage program (scripts/autoscaler-quantity.jq), found through jq's -L, which the autoscaler points at its own directory.
include "autoscaler-quantity";
# What a pod requests and what the nodes can hold.
include "autoscaler-pack";
# Which nodes are Ready, shared with the autoscaler's memory check (scripts/autoscaler-node.jq).
include "autoscaler-node";

# Whether one of $tolerations matches $taint, by the rules of core/v1 Toleration: an empty key with operator Exists matches every taint; otherwise the keys are equal, an empty effect matches any effect, and operator Equal (the default) also needs equal values while Exists ignores them.
def tolerates($tolerations; $taint):
  any($tolerations[];
    (.key // "") as $key | (.operator // "Equal") as $operator
    | if $key == "" and $operator == "Exists" then true
      elif $key != $taint.key then false
      elif (.effect // "") != "" and .effect != $taint.effect then false
      else $operator == "Exists" or (.value // "") == ($taint.value // "") end);

# Why a node cannot take a runner pod of the template $spec now, or "" when it can.
def unplaceable($spec):
  (.metadata.labels // {}) as $labels
  | if any(($spec.nodeSelector // {}) | to_entries[]; $labels[.key] != (.value | tostring)) then "does not carry the runner pods' nodeSelector"
    elif is_ready | not then "is not Ready"
    elif .spec.unschedulable == true then "is cordoned"
    else [.spec.taints[]? | select(.effect == "NoSchedule" or .effect == "NoExecute") | select(tolerates($spec.tolerations // []; .) | not) | "has the taint \(.key):\(.effect)"] | first // ""
    end;

def allocatable($node; $resource):
  $node.status.allocatable[$resource] // error("node \($node.metadata.name) reports no allocatable \($resource)");

[$templates[] | {cpu: pod_request("cpu"), memory: pod_request("memory")}] as $sets
| if any($sets[]; .cpu <= 0 or .memory <= 0) then error("the runner pod requests no cpu or no memory, so how many fit on a node cannot be worked out") else . end
| [.items[] | select(.spec.nodeName != null and (.metadata.namespace as $namespace | $pooled | index($namespace) | not))] as $others
| [$nodes[0].items[] as $node
   | [$templates[] as $spec | $node | unplaceable($spec)] as $reasons
   | [$reasons | to_entries[] | select(.value == "") | .key] as $usable
   | if ($usable | length) == 0 then {skipped: {name: $node.metadata.name, reason: $reasons[0]}}
     else [$others[] | select(.spec.nodeName == $node.metadata.name) | .spec] as $on
       | {counted: {
           name: $node.metadata.name,
           cpu: ((allocatable($node; "cpu") | amount("cpu")) - ([$on[] | pod_request("cpu")] | add // 0)),
           memory: ((allocatable($node; "memory") | amount("memory")) - ([$on[] | pod_request("memory")] | add // 0)),
           pods: ((allocatable($node; "pods") | quantity | floor) - ($on | length)),
           sets: $usable
         }}
     end] as $results
| {sets: $sets, nodes: [$results[].counted // empty]} as $capacity
| ($capacity | pack([$sets[] | 0])) as $empty
| {
    ceiling: $empty.ceiling,
    capacity: $capacity,
    nodes: $empty.nodes,
    skipped: [$results[].skipped // empty]
  }
