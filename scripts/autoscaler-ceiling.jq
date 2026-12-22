# How many runner pods of the autoscaler's pooled scale sets the nodes can place now, run by scripts/autoscaler.sh each poll. The input is a PodList of every pod that has not finished (the API server's field selector leaves out Succeeded and Failed, as the scheduler does); $nodes is a slurped NodeList, $templates the slurped runner pod specs, one per pooled scale set, and $pooled the namespaces those scale sets' runner pods run in.
#
# A node counts when some pooled scale set's runner pods could be placed on it: it carries that set's nodeSelector, is Ready, is not cordoned, and the set's tolerations match each of its NoSchedule and NoExecute taints. The sets may tolerate different taints (a voter tainted against privileged sets, say), so a node is counted for the sets that can use it, and its runner pod is taken as the largest request among those sets' templates, per resource; a slot a set cannot use leaves its pod Pending, which the autoscaler lowers the pool on. On each counted node, its allocatable cpu and memory less the requests of the pods on it that are not pooled runner pods, divided by that request, and its pod capacity less those pods, give how many fit; the smallest of the three, floored, is the node's figure, and the ceiling is their sum. The pooled runner pods are left out of each node's requests so that the runners already running never lower the ceiling they are counted in.
#
# Any figure that is missing or is not a Kubernetes quantity stops the program with an error, so the autoscaler never acts on a ceiling worked out from part of the cluster.
#
# Output: {ceiling, pod: {cpu_millicores, memory_bytes}, nodes: [{name, by_cpu, by_memory, by_pods, runners}], skipped: [{name, reason}]}, where pod is the largest request among every pooled template and a node's figures use the largest among the templates placeable on it.

# The quantity parsing shared with the usage program (scripts/autoscaler-quantity.jq), found through jq's -L, which the autoscaler points at its own directory.
include "autoscaler-quantity";
# Which nodes are Ready, shared with the autoscaler's memory check (scripts/autoscaler-node.jq).
include "autoscaler-node";

# A container's request for one resource. A container that sets only a limit is given that limit as its request when its pod is created, which a scale set's template has not been yet; a running pod already carries the request, so the fallback changes nothing there.
def container_request($resource): (.resources.requests[$resource] // .resources.limits[$resource] // 0) | amount($resource);

# What the scheduler counts a pod spec as requesting for one resource: the larger of its app and sidecar containers' sum and its largest ordinary init container (each running beside the sidecars started before it), plus the pod's overhead.
def pod_request($resource):
  (reduce (.initContainers // [])[] as $container ({sidecars: 0, init_peak: 0};
    ($container | container_request($resource)) as $request
    | if $container.restartPolicy == "Always" then .sidecars += $request
      else .init_peak = ([.init_peak, $request + .sidecars] | max) end)) as $init
  | ([(.containers // [])[] | container_request($resource)] | add // 0) as $apps
  | ([$apps + $init.sidecars, $init.init_peak] | max) + ((.overhead[$resource] // 0) | amount($resource));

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

def at_least_zero: if . < 0 then 0 else . end;

# The largest request among $specs, per resource.
def largest_pod($specs): {cpu_millicores: ([$specs[] | pod_request("cpu")] | max), memory_bytes: ([$specs[] | pod_request("memory")] | max)};

largest_pod($templates) as $pod
| if any($templates[]; (pod_request("cpu") <= 0) or (pod_request("memory") <= 0)) then error("the runner pod requests no cpu or no memory, so how many fit on a node cannot be worked out") else . end
| [.items[] | select(.spec.nodeName != null and (.metadata.namespace as $namespace | $pooled | index($namespace) | not))] as $others
| [$nodes[0].items[] as $node
   | [$templates[] as $spec | {spec: $spec, reason: ($node | unplaceable($spec))}] as $fits
   | [$fits[] | select(.reason == "") | .spec] as $placeable
   | if ($placeable | length) == 0 then {skipped: {name: $node.metadata.name, reason: $fits[0].reason}}
     else largest_pod($placeable) as $node_pod
       | [$others[] | select(.spec.nodeName == $node.metadata.name) | .spec] as $on
       | ((allocatable($node; "cpu") | amount("cpu")) - ([$on[] | pod_request("cpu")] | add // 0)) as $free_cpu
       | ((allocatable($node; "memory") | amount("memory")) - ([$on[] | pod_request("memory")] | add // 0)) as $free_memory
       | {
           name: $node.metadata.name,
           by_cpu: ($free_cpu / $node_pod.cpu_millicores | floor | at_least_zero),
           by_memory: ($free_memory / $node_pod.memory_bytes | floor | at_least_zero),
           by_pods: ((allocatable($node; "pods") | quantity | floor) - ($on | length) | at_least_zero)
         }
       | {placed: (. + {runners: ([.by_cpu, .by_memory, .by_pods] | min)})}
     end] as $results
| {
    ceiling: ([$results[].placed.runners // empty] | add // 0),
    pod: $pod,
    nodes: [$results[].placed // empty],
    skipped: [$results[].skipped // empty]
  }
