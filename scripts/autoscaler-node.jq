# What the autoscaler's jq programs and shell share about a Node object (scripts/autoscaler-ceiling.jq, and the memory check in scripts/autoscaler.sh), found through jq's -L, which the autoscaler points at its own directory, and pulled in with `include "autoscaler-node";`.

# Whether the node's Ready condition is True. A node whose kubelet has stopped reporting (Unknown) or has reported a fault (False) is not Ready, and so is a node with no Ready condition at all: the scheduler places no pod on it and metrics-server has no figures for it, so it is left out of every count of where runner pods can go.
def is_ready: ([.status.conditions[]? | select(.type == "Ready") | .status] | first) == "True";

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
