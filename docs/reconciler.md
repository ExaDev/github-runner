# In-cluster reconciler

The reconciler deploys a fleet's ARC half (`playbooks/arc.yml`: the controller, the scale sets and the fleet-health platform) from inside the cluster. A merge to the fleet's inventory repository (the repository holding its inventory, `host_vars` and Helm values, which installs this collection) then deploys without anyone running Ansible from a control machine. It is a CronJob named `reconciler` in the platform namespace (`github_runner_arc_platform_namespace`, default `github-runner-platform`), running `scripts/reconcile.sh` from the `ghcr.io/exadev/github-runner-reconciler` image, which every release of this collection builds and publishes. The ARC role installs it when `github_runner_arc_reconciler_enabled` is true; it is off by default. The design, its failure cases and the options it was chosen over are in [#338](https://github.com/ExaDev/github-runner/issues/338).

The host half (`github_runner_cluster`: Compose files, the Colima VM, k3s, Tailscale) is not covered: a pod cannot apply it, so it stays an operator's run of `playbooks/site.yml`. A pass can publish each host's desired state and secrets for a later host-side agent ([desired-state.md](desired-state.md)), which changes nothing on a host.

## What a pass does

1. Fetches `github_runner_arc_reconciler_branch` of `github_runner_arc_reconciler_repository`, and only that branch, never a pull request's head.
2. Reads the last attempt from its status ConfigMap and stops if that attempt applied the same commit in the same mode successfully less than `github_runner_arc_reconciler_resync_seconds` ago. A new commit, a failed attempt, a change of mode or the end of the resync interval runs the playbook again, so drift is corrected at least once per interval.
3. Installs the collections the repository's requirements file pins, into the pod's scratch volume.
4. Runs the playbook with `--limit` on `github_runner_arc_reconciler_limit`, over a local connection inside the pod, with `github_runner_arc_kubeconfig_path` empty, so every Kubernetes call uses the pod's ServiceAccount. While `github_runner_arc_reconciler_check_mode` is true (the default) it runs with `--check` and changes nothing.
5. Records the attempt in the ConfigMap's `status.json` and fails the Job when the fetch or the playbook failed.

## Settings

Set these in the variables of the inventory host that installs ARC (the host `arc.yml` runs as, usually `host_vars/<host>.yml` in the fleet repository). Where several hosts of one cluster install ARC, set `github_runner_arc_reconciler_enabled` and its settings in the cluster's `group_vars`, since hosts that differ overwrite each other's CronJob on every run. Validation refuses hosts that disagree about whether it is enabled; it does not compare the other settings.

| Variable | Default | Meaning |
|---|---|---|
| `github_runner_arc_reconciler_enabled` | `false` | Install the reconciler; `false` removes the CronJob, its ServiceAccount and binding, and its status ConfigMap (never the two Secrets below). |
| `github_runner_arc_reconciler_repository` | (none, required) | The fleet repository's git URL: the ssh form (`git@github.com:<owner>/<repo>.git`) when a deploy key is used. |
| `github_runner_arc_reconciler_limit` | (none, required) | The inventory host the play runs as: this same host's inventory name, so its orgs and platform variables apply. |
| `github_runner_arc_reconciler_branch` | `main` | The only branch fetched and applied. |
| `github_runner_arc_reconciler_playbook` | `arc.yml` | The playbook in the repository a pass runs. |
| `github_runner_arc_reconciler_requirements` | `requirements.yml` | The requirements file in the repository a pass installs collections from. It must pin a release of this collection that includes the reconciler. |
| `github_runner_arc_reconciler_inventory` | empty | The inventory in the repository; empty lets the repository's `ansible.cfg` decide. |
| `github_runner_arc_reconciler_check_mode` | `true` | Run with `--check`, reporting only. |
| `github_runner_arc_reconciler_schedule` | `*/5 * * * *` | How often a pass looks for a new commit. |
| `github_runner_arc_reconciler_resync_seconds` | `3600` | How long an applied commit stands before it is applied again. |
| `github_runner_arc_reconciler_deadline_seconds` | `6600` | How long one pass may run before it is stopped; long enough to upgrade every scale set, and below the lock's expiry. |
| `github_runner_arc_reconciler_op_secret` | `github-runner-reconciler-op` | The Secret holding the 1Password token. |
| `github_runner_arc_reconciler_git_secret` | `github-runner-reconciler-git` | The Secret holding the deploy key. |
| `github_runner_arc_reconciler_status_configmap` | `reconciler-status` | Where each attempt is recorded. |
| `github_runner_arc_reconciler_image` | this release's image | The image the CronJob runs. |

`github_runner_arc_reconciler_running` is internal: the reconciler sets it on the run it starts, and the role refuses it anywhere else.

```yaml
# host_vars/<host>.yml in the fleet repository
github_runner_arc_reconciler_enabled: true
github_runner_arc_reconciler_repository: git@github.com:example/fleet.git
github_runner_arc_reconciler_limit: <host>
```

## Who can change the cluster

A job in a privileged profile (Docker-in-Docker or an image build) can reach the filesystem of the node it runs on, and so the tokens of a pass on that node: with such profiles, set `github_runner_arc_reconciler_node_selector` to nodes they cannot be scheduled on, or treat whoever can run a job in them as able to change the cluster.

The collection's own dependencies (`kubernetes.core`, `community.docker` and `community.general`) are version ranges, and a pass runs whatever the fleet's requirements file resolves to with `cluster-admin`, so pin an exact version of each there.

The ServiceAccount is bound to `cluster-admin`: the ARC role installs CRDs, ClusterRoles, PriorityClasses, namespaces and node labels and taints, which no narrower role covers. So a merge to the watched branch is a cluster-admin action, and the fleet repository's branch rules and required checks are the gate. A change to this collection reaches a fleet only through a tag bump in the fleet's requirements file, which is a merge in the fleet repository too.

## Secrets

The 1Password adapter (`roles/github_runner_secrets_onepassword`, whose README covers service accounts) uses `OP_SERVICE_ACCOUNT_TOKEN` when it is set, with no desktop app and no prompt; the CronJob sets it from a Secret, so the playbook reads its secrets exactly as on an operator's machine (the cluster role's fields too when it [publishes host state](desired-state.md)). The ARC half only reads, so the service account needs read access only, to a vault holding only the fleet's items ([1Password: service accounts](https://developer.1password.com/docs/service-accounts/get-started/)). Its read cache lives in the pod's scratch volume and goes with the pod.

The role never writes the two Secrets and never removes them. A person creates them once, in the platform namespace, under the names the two settings above give (shown here with their defaults):

```bash
kubectl create namespace github-runner-platform --dry-run=client -o yaml | kubectl apply -f -
# The 1Password service-account token, from a file only you can read.
kubectl -n github-runner-platform create secret generic github-runner-reconciler-op --from-file=token=<token file>
# A read-only deploy key added to the fleet repository (Settings > Deploy keys, write access off), and GitHub's host keys.
ssh-keyscan github.com > known_hosts   # compare with https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/githubs-ssh-key-fingerprints
kubectl -n github-runner-platform create secret generic github-runner-reconciler-git --from-file=ssh-privatekey=<key file> --from-file=known_hosts=known_hosts
```

The deploy-key Secret is optional: a repository that can be fetched without a key needs none, and its URL is then the https one.

## Turning it on

1. Pin a release of this collection that includes the reconciler in the fleet repository's requirements file.
2. Create the namespace and the two Secrets (above).
3. Add the settings above to the host's variables, leaving check mode on, and run `arc.yml` once from an operator machine, the same way the fleet runs it today. This run installs the CronJob.
4. Start a first pass now rather than waiting for the schedule, then read its log and status:
   ```bash
   kubectl -n github-runner-platform create job --from=cronjob/reconciler reconciler-first
   kubectl -n github-runner-platform logs -f job/reconciler-first
   kubectl -n github-runner-platform get configmap reconciler-status -o jsonpath='{.data.status\.json}'
   ```
   A good first pass ends with `"result":"succeeded","check_mode":true` and the commit at the tip of the branch, and the changes its log plans match an operator's own `arc.yml --check`.
5. Set `github_runner_arc_reconciler_check_mode: false`, merge, and run `arc.yml` once more from an operator machine. This last manual run is needed because the reconciler never changes its own settings (next section). From then on a merge deploys.

Scheduled passes are Jobs named `reconciler-` followed by a number the CronJob derives from the scheduled time; `kubectl -n github-runner-platform get jobs` lists them, newest last. A pass that found nothing to do logs `already applied` and records nothing.

## The reconciler never updates itself

A run the reconciler started sets `github_runner_arc_reconciler_running`, and the role then skips the reconciler's own install, so a pass can never replace its own image or settings with ones that stop it, or remove itself. Its image, schedule, mode and other settings change only through an operator run of `arc.yml`.

## One run at a time

Every run of the ARC role that changes the cluster holds the deploy lock, a Lease (`github_runner_arc_deploy_lock_namespace`/`github_runner_arc_deploy_lock_name`, default `kube-system/github-runner-arc-deploy`), from before its first change until it ends, whether an operator or the reconciler started it. The hosts of one run that install ARC share it. A run that finds the lock held by another fails before changing anything and names the holder; a reconciler pass that fails this way is simply tried again on its next schedule. Check-mode runs take no lock. `concurrencyPolicy: Forbid` also keeps two passes of the CronJob apart, and `activeDeadlineSeconds` (`github_runner_arc_reconciler_deadline_seconds`) stops a pass that hangs; the stopped pass ends its playbook, records the failure and gives the lock back. A run that dies holding the lock blocks others until it expires after `github_runner_arc_deploy_lock_seconds` (default 7200, which must exceed the reconciler's deadline); `kubectl -n kube-system delete lease github-runner-arc-deploy` frees it sooner once that run is known to be dead.

## When it is broken

A failed pass changes only what it reached; the releases it did not reach stay as they were. Its Job fails, and the status records `"result":"failed"` (or `fetch-failed` when the repository could not be fetched) with the commit. Then:

1. Suspend it, so it does not keep retrying while you work: `kubectl -n github-runner-platform patch cronjob reconciler -p '{"spec":{"suspend":true}}'`.
2. Read the failed Job's log. A bad commit is rolled back by reverting it on the branch. A broken reconciler (image, Secrets, settings) is fixed in the host's variables or the Secrets.
3. Run `arc.yml` from an operator machine. Any k3s server host holds an admin kubeconfig and can run it, so this does not depend on one particular machine. This run also reinstalls the CronJob from the current settings.
4. Resume it: `kubectl -n github-runner-platform patch cronjob reconciler -p '{"spec":{"suspend":false}}'`. The role's own apply leaves `suspend` as it found it.



## Placement

The CronJob takes the platform's node selector (`github_runner_arc_node_label_key`) and PriorityClass, like the platform's other workloads, and prefers a node without k3s's etcd label, so a pass does not compete with a voter's etcd where another node can take it.
