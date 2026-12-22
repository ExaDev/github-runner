# In-cluster reconciler

The reconciler deploys a fleet's ARC half (`playbooks/arc.yml`: the controller, the scale sets, the fleet-health platform) from inside the cluster, so a merge to the fleet's inventory repository deploys without an operator running Ansible from a control node. It is a CronJob in the platform namespace that runs `scripts/reconcile.sh` from the `ghcr.io/exadev/github-runner-reconciler` image; the ARC role installs it when `github_runner_arc_reconciler_enabled` is true, and it is off by default. The design, its failure cases and the options it was chosen over are in [#338](https://github.com/ExaDev/github-runner/issues/338).

## What a pass does

1. Fetches `github_runner_arc_reconciler_branch` of `github_runner_arc_reconciler_repository`, and only that branch, never a pull request's head.
2. Reads the last attempt from the `reconciler-status` ConfigMap and stops if that attempt applied the same commit in the same mode successfully less than `github_runner_arc_reconciler_resync_seconds` ago. A changed commit, a failed attempt, a change of mode or the resync interval runs the playbook again, so drift is corrected at least once per interval.
3. Installs the collections the repository's requirements file pins, into the pod's scratch volume.
4. Runs the playbook with `--limit` on `github_runner_arc_reconciler_limit`, the inventory host whose variables carry the orgs and the platform, over a local connection, with `github_runner_arc_kubeconfig_path` empty, so every `kubernetes.core` task, every `helm` call and the `/readyz` wait use the pod's ServiceAccount. With `github_runner_arc_reconciler_check_mode` true (the default) it runs with `--check` and changes nothing.
5. Records the commit, the mode, the result, the playbook, the host and the times in the ConfigMap's `status.json`, and fails the Job when the fetch or the playbook failed.

Read the last attempt with `kubectl -n github-runner-platform get configmap reconciler-status -o jsonpath='{.data.status\.json}'`, and a pass's output with `kubectl -n github-runner-platform logs job/<job>`.

## The reconciler never updates itself

A run the reconciler started sets `github_runner_arc_reconciler_running`, and the role then skips `tasks/install_reconciler.yml`, so a pass can never replace its own image or settings with ones that stop it, or remove itself. Its image and settings change only through an operator run of the playbook, which also serves as the break-glass path when the reconciler is broken: any k3s server host holds an admin kubeconfig and can run `arc.yml` against it.

## Who can change the cluster

The ServiceAccount is bound to `cluster-admin`: the ARC role installs CRDs, ClusterRoles, PriorityClasses, namespaces and node labels and taints, which no narrower role covers. So a merge to the watched branch is a cluster-admin action, and the fleet repository's branch rules and required checks are the gate. A change to this collection reaches a fleet only through a tag bump in the fleet's requirements file, which is a merge in the fleet repository too.

## Secrets

The 1Password adapter (`roles/github_runner_secrets_onepassword`) uses `OP_SERVICE_ACCOUNT_TOKEN` when it is set, with no desktop app and no prompt; the CronJob sets it from a Secret, so the playbook reads its secrets exactly as on an operator's machine. The ARC half only reads, so the service account needs read access only, to a vault holding only the fleet's items. Its read cache lives in the pod's scratch volume and goes with the pod.

The role never writes the two Secrets the reconciler reads, and never removes them; a person creates them once in the platform namespace:

```bash
# A 1Password service-account token, read-only on the fleet's vault, from a file only you can read.
kubectl -n github-runner-platform create secret generic github-runner-reconciler-op --from-file=token=<token file>
# A read-only deploy key on the fleet repository, and GitHub's host keys (ssh-keyscan github.com, checked against GitHub's published fingerprints).
kubectl -n github-runner-platform create secret generic github-runner-reconciler-git --from-file=ssh-privatekey=<key file> --from-file=known_hosts=<known_hosts file>
```

The deploy-key Secret is optional: a repository that can be fetched without a key needs none.

## Turning it on

1. Create the two Secrets.
2. In the inventory host's variables, set `github_runner_arc_reconciler_enabled: true`, `github_runner_arc_reconciler_repository` (the ssh URL) and `github_runner_arc_reconciler_limit` (that host's inventory name), leaving `github_runner_arc_reconciler_check_mode` true, and run the playbook once from an operator machine.
3. Read the first pass's status and log: it should have run the current commit with `--check` and succeeded, and its planned changes should match an operator's own `--check`.
4. Set `github_runner_arc_reconciler_check_mode: false`, merge, and run the playbook once more from an operator machine (the reconciler does not change its own settings). From then on a merge deploys.

## Placement

The CronJob takes the platform's node selector and PriorityClass, like the platform's other workloads, and prefers a node without k3s's etcd label, so a pass does not compete with a voter's etcd where another node can take it. `concurrencyPolicy: Forbid` keeps two passes from overlapping; an operator run at the same time as a pass is not excluded, so pause the CronJob (`kubectl -n github-runner-platform patch cronjob reconciler -p '{"spec":{"suspend":true}}'`) while running one by hand.
