# github_runner_linux_vm_runner

Runs a disposable QEMU virtual machine for each GitHub Actions job on a Linux host, and only while such a job is queued. It is for jobs that must not share a network with the cluster, such as Dependabot's, which run package managers over other people's packages.

This role is for whoever maintains a fleet's Linux hosts. To get help or report a problem, [open an issue](https://github.com/ExaDev/github-runner/issues).

## What you need

- **A host** running Ubuntu 24.04 on x86-64, with KVM (`/dev/kvm` exists). The user Ansible connects as needs `sudo`. The role installs QEMU and its image tools.
- **Room on it** for one guest at a time: 2 CPUs, 4 GB of memory plus 1 GB for QEMU, and up to 24 GB of disk, beside the template. `github_runner_linux_vm_runner_slots`, `..._cpu`, `..._memory_mb` and `..._disk_gb` change that.
- **A GitHub App** installed on the repository, with these repository permissions: Administration read and write (to register runners), Actions read (to see whether a job is queued) and Metadata read. The App ID is on the App's settings page, and the installation ID is the number at the end of the installation's address, under Settings, GitHub Apps, Configure.
- **The App's private key.** Either set `github_runner_linux_vm_runner_private_key` to the PEM text from whatever secret store the fleet uses, or set `..._private_key_op_reference` to a 1Password field that holds it. The second needs the 1Password CLI (`op`) installed and signed in on the control machine.
- **A fleet repository** with an Ansible inventory that includes the host, and this collection installed there (see [docs/ansible.md](../../docs/ansible.md)).

## Enabling it

1. Set these in the host's `host_vars`:

   ```yaml
   github_runner_linux_vm_runner_enabled: true
   github_runner_linux_vm_runner_organization: your-org
   github_runner_linux_vm_runner_repository: your-repo
   github_runner_linux_vm_runner_app_id: "123456"
   github_runner_linux_vm_runner_installation_id: "7654321"
   github_runner_linux_vm_runner_private_key_op_reference: op://vault/item/private-key
   # From a dated directory, never `current`, whose contents change. The checksum is in SHA256SUMS in the same directory.
   github_runner_linux_vm_runner_image_url: https://cloud-images.ubuntu.com/noble/<date>/noble-server-cloudimg-amd64.img
   github_runner_linux_vm_runner_image_sha256: <64 hexadecimal digits>
   ```

2. See what would change, then make the change:

   ```sh
   ansible-playbook -i inventory.yml exadev.github_runner.linux_vm_runner --limit <host> --check
   ansible-playbook -i inventory.yml exadev.github_runner.linux_vm_runner --limit <host>
   ```

   The first real run downloads the cloud image and builds the template, which boots a guest and installs Docker and the runner in it. Later runs reuse the template.

   The playbook runs on the `github_runner_cluster` inventory group. For a host outside it, add `-e github_runner_linux_vm_runner_hosts=<host or group>`. It has to be on the command line: Ansible chooses a play's hosts before it reads inventory variables.

3. For Dependabot, open the repository's Settings, then Advanced Security, and turn on "Dependabot on self-hosted runners". GitHub sends its jobs to runners labelled `dependabot`, which is the default `github_runner_linux_vm_runner_label`.

## Checking that it works

On the host, the service should be active, and its log should have no errors:

```sh
systemctl status exadev-linux-vm-runner
journalctl -u exadev-linux-vm-runner -f
```

It registers no runner until a job is waiting, so the repository's list of runners is normally empty. Start a job that asks for the label, with "Check for updates" under the repository's Insights, Dependency graph, Dependabot, or with a workflow:

```yaml
on: workflow_dispatch
jobs:
  try:
    runs-on: dependabot
    steps:
      - run: uname -a
```

The supervisor looks for queued jobs every minute. While the job runs, a runner whose name starts with `exadev-vm-` is listed under the repository's Settings, Actions, Runners. When it ends, the log says `ended with status 0` and the runner disappears. A guest's own output is in `console.log`, in its directory under `/var/lib/exadev-linux-vm-runner/vms`, until the guest is deleted.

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
