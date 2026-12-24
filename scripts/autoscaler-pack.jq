# What a runner pod requests, and which pooled runners the nodes can hold, shared by the ceiling program (scripts/autoscaler-ceiling.jq) and by scripts/autoscaler.sh, which asks it about each change to the slots before making it.
#
# A capacity is {sets: [{cpu, memory}], nodes: [{name, cpu, memory, pods, sets}]}: each pooled scale set's runner pod request (cpu in millicores, memory in bytes), and for each counted node what it has free for pooled runners and the indices of the sets whose pods may be placed there.

include "autoscaler-quantity";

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

# How many more pods of $size a node with this free room holds.
def room($size): [(.cpu / $size.cpu | floor), (.memory / $size.memory | floor), .pods] | min | if . < 0 then 0 else . end;

# The node with up to $wanted pods of set $i placed on it, counted in .placed.
def place($i; $size; $wanted):
  (if any(.sets[]; . == $i) then [room($size), ([$wanted, 0] | max)] | min else 0 end) as $count
  | .cpu -= $count * $size.cpu | .memory -= $count * $size.memory | .pods -= $count | .placed += $count;

# $demand[i] pods of each set placed first-fit, the sets taken in $order.
def first_fit($demand; $order):
  . as $capacity
  | reduce $order[] as $i ({nodes: [$capacity.nodes[] | . + {placed: 0}], unplaced: 0};
      reduce range(.nodes | length) as $n (.left = $demand[$i];
        .left as $left
        | (.nodes[$n] | place($i; $capacity.sets[$i]; $left)) as $node
        | .left = $left - ($node.placed - .nodes[$n].placed)
        | .nodes[$n] = $node)
      | .unplaced += .left);

# Whether $demand[i] runners of each set can all be held at once, and what else then fits. The pods are placed one by one on particular nodes, so free room on two nodes is never added together, and unplaced 0 is a placement that exists. First-fit can miss a placement that exists, so the sets are tried in several orders (the fewest usable nodes first, then the larger request by memory, or by cpu) and the best kept. With every request equal it places exactly as many as the sum of what each node holds.
# Output: {unplaced, ceiling, nodes: [{name, runners}]}: the demand that found no node, and how many runners the nodes then hold, the placed demand filled up with whichever sets still fit, the smallest first.
def pack($demand):
  . as $capacity
  | [range(.sets | length)] as $all
  | ($all | map(. as $i | [$capacity.nodes[] | select(any(.sets[]; . == $i))] | length)) as $usable
  | [
      ($all | sort_by([$usable[.], - $capacity.sets[.].memory, - $capacity.sets[.].cpu])),
      ($all | sort_by([$usable[.], - $capacity.sets[.].cpu, - $capacity.sets[.].memory])),
      ($all | sort_by([- $capacity.sets[.].memory, - $capacity.sets[.].cpu]))
    ]
  | map(. as $order | $capacity | first_fit($demand; $order))
  | min_by(.unplaced) as $best
  | ($all | sort_by([$capacity.sets[.].memory, $capacity.sets[.].cpu])) as $smallest
  | [$best.nodes[] | reduce $smallest[] as $i (.; place($i; $capacity.sets[$i]; .pods))] as $filled
  | {unplaced: $best.unplaced, ceiling: ([$filled[].placed] | add // 0), nodes: [$filled[] | {name, runners: .placed}]};
