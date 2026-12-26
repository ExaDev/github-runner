# github_runner_linux_vm_runner

Runs a disposable QEMU virtual machine for each GitHub Actions job on a Linux host, and only while such a job is queued. It is for jobs that must not share a network with the cluster, such as Dependabot's, which run package managers over other people's packages.

This role is for whoever maintains a fleet's Linux hosts. It needs an Ubuntu host with KVM, a GitHub App installed on the repository, and a fleet repository with an Ansible inventory (see [docs/ansible.md](../../docs/ansible.md)).

## Enabling it

Set these in the host's `host_vars` in the fleet repository, then run `ansible-playbook -i inventory.yml exadev.github_runner.linux_vm_runner --limit <host>`. The first run downloads the cloud image and builds the template.

```yaml
github_runner_linux_vm_runner_enabled: true
github_runner_linux_vm_runner_organization: your-org
github_runner_linux_vm_runner_repository: your-repo
github_runner_linux_vm_runner_app_id: "123456"
github_runner_linux_vm_runner_installation_id: "7654321"
github_runner_linux_vm_runner_private_key_op_reference: op://vault/item/private-key
# From a dated directory, never `current`, whose contents change.
github_runner_linux_vm_runner_image_url: https://cloud-images.ubuntu.com/noble/<date>/noble-server-cloudimg-amd64.img
github_runner_linux_vm_runner_image_sha256: <64 hexadecimal digits>
```

The playbook runs on the hosts named by `github_runner_linux_vm_runner_hosts`, which defaults to the `github_runner_cluster` inventory group. The App needs repository Administration read and write (to register runners), Actions read (to see whether a job is queued) and Metadata read.

For Dependabot, also turn on "Dependabot on self-hosted runners" for the repository. GitHub sends its jobs to runners labelled `dependabot`, which is the default `github_runner_linux_vm_runner_label`.

## How a job runs

A systemd service runs `linux_vm_supervisor.py` as root. While a job that asks for the label is queued, it registers a single-use runner, copies the template disk on write, puts the runner configuration on the guest's seed disk and boots the guest in its own systemd unit. The guest runs one job and powers itself off, and the supervisor deletes its disk and registration.

A guest whose job outlives `github_runner_linux_vm_runner_job_timeout_seconds` is stopped, and its job fails.

## Isolation

The guest's unit carries the network filter, not the guest. QEMU's user-mode network turns every connection the guest makes into one made by the QEMU process, so systemd's `IPAddressDeny` applies whatever address, route or privilege a job gives itself. `github_runner_linux_vm_runner_denied_networks` lists what is refused: every private, loopback, link-local and carrier-grade range, and all of IPv6. The guest therefore uses public name servers. QEMU runs as an unprivileged user with its own sandbox on.

The template is built inside the same filter.

## Changing a running host

Restarting the supervisor deletes its VMs, so the role restarts it only while it runs none. It asks every `github_runner_linux_vm_runner_drain_interval_seconds` for `github_runner_linux_vm_runner_drain_timeout_seconds`, then fails. The restart stays recorded in `restart.pending` in the configuration directory, and a later run makes it.

The template is named after everything it is built from, so a changed image, runner version or disk size builds a new one. Templates and images no longer used stay in the state directory until you delete them.

To remove the runner, set `github_runner_linux_vm_runner_enabled: false`. The role stops the service, and removes its unit and App key.
