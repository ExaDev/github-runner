# github_runner_macos_tart_runner

Runs a disposable virtual machine, macOS or Linux, for each GitHub Actions job on an Apple Silicon Mac, using [Tart](https://github.com/openai/tart). It sits beside the k3s cluster and never joins it: ARC pods are Linux containers, and a persistent host runner (`github_runner_macos_actions_runner`) is not an isolation boundary, whereas a VM that is deleted after one job is.

This role is for whoever maintains a fleet's Macs and wants jobs that need macOS to run in a throwaway VM rather than on the host. It needs an Apple Silicon Mac, a GitHub App installed on the repository or organisation, and a fleet repository with an Ansible inventory (see [docs/ansible.md](../../docs/ansible.md)).

## Enabling it

In the host's `host_vars` in the fleet repository, set the settings below, then run `ansible-playbook -i inventory.yml exadev.github_runner.macos_tart_runner --limit <host> --check` and, when the check looks right, the same without `--check`. The first real run downloads the base image and builds the template, which takes a while and several tens of gigabytes of disk. Before it, Homebrew must be installed on the Mac, because the role installs Tart through it, and the user Ansible connects as must be logged in at the console (see Security). The run has worked when it ends with no failed tasks, `launchctl print gui/$(id -u)/io.exadev.tart-runner` on the Mac shows the agent running, and the repository's runner list (`gh api repos/<organization>/<repository>/actions/runners`, or `gh api orgs/<organization>/actions/runners`) shows a runner carrying the label.

```yaml
github_runner_macos_tart_runner_enabled: true
github_runner_macos_tart_runner_organization: your-org
github_runner_macos_tart_runner_repository: your-repo
github_runner_macos_tart_runner_app_id: "123456"
github_runner_macos_tart_runner_installation_id: "7654321"
github_runner_macos_tart_runner_private_key_op_reference: op://vault/item/private-key
# Optional: read the key on another machine whose 1Password app is signed in, so its unlock prompt appears there.
github_runner_macos_tart_runner_op_ssh_host: laptop
github_runner_macos_tart_runner_op_ssh_account: example.1password.com
github_runner_macos_tart_runner_base_image: ghcr.io/cirruslabs/macos-tahoe-base@sha256:<64 hexadecimal digits>
```

The playbook runs on the hosts named by `github_runner_macos_tart_runner_hosts`, which defaults to the `github_runner_cluster` inventory group. To register for one repository, the GitHub App needs repository Administration read and write and Metadata read: create it by hand in the owning account's developer settings and install it on the repository. To register for a whole organisation, leave `github_runner_macos_tart_runner_repository` empty; the App then needs the organisation's Self-hosted runners read and write and Metadata read, which the App `github_app_setup.yml` makes has. Any repository the runner group admits can then use the VMs, so keep public repositories out of that group. In both cases the installation id is the number at the end of the installation's settings URL. To pin the image, pull it by tag once and read its digest, for example `tart pull ghcr.io/cirruslabs/macos-tahoe-base:latest` followed by `tart list --source oci --format json`, or `crane digest ghcr.io/cirruslabs/macos-tahoe-base:latest`, then use the `name@sha256:...` form.

A workflow job then selects the VM with `runs-on: exadev-macos-vm` (the label is `github_runner_macos_tart_runner_label`). `github_runner_macos_tart_runner_extra_labels` lists further labels the same runners carry, so that one host's VMs can serve jobs that ask for any of them. Each runner is also registered with `self-hosted`, `macOS` and `ARM64`, so a job written for a bare macOS runner, such as `runs-on: [self-hosted, macOS, <label>]`, selects it unchanged. The custom label is what separates these runners from any other macOS runner of the repository, including those of `github_runner_macos_actions_runner`, which carry `self-hosted` and `macOS` too: a job that lists only those two can land on either kind, so give a job the custom label to reach the VM and use the same label on both kinds to move a job between them. The supervisor logs to `supervisor.stderr.log` in `github_runner_macos_tart_runner_root`.

## A second instance on one host

`github_runner_macos_tart_runner_instances` adds supervisors beside the role's own, for example to serve a second organisation while the first keeps its repository. The role's own settings stay as they are, and a host that does not set the list behaves as before.

```yaml
github_runner_macos_tart_runner_instances:
  - name: second # lower-case letters, digits and hyphens
    organization: other-org
    repository: "" # empty: register at the organisation
    app_id: "234567"
    installation_id: "8765432"
    private_key_op_reference: op://vault/item/private-key # or private_key
    label: other-macos-vm
    cpu: 4 # optional, default the role's
    memory_mb: 8192 # optional, default the role's
```

The other keys an entry takes are `extra_labels`, `state`, `slots` (default 1), `disk_gb`, `min_free_disk_gib`, `max_load_per_core` and `admission` (default the role's, see Settings), `job_timeout_seconds`, `runner_group_id` (default 1), `op_ssh_host` and `op_ssh_account`. Everything that identifies the supervisor comes from the name: its state directory and logs are `<root>-<name>`, its launchd label `<launchd_label>.<name>`, and its VM prefix the role's prefix with `_<name>` before the final hyphen. GitHub may refuse a long runner name, so keep the name short.

The slots of the role's own supervisor and of every present instance add up to at most two, so a host with an instance has `github_runner_macos_tart_runner_slots: 1`. All of them share the programs, the Tart home, the base image and the one template, so an instance cannot have its own template commands: put what any instance's jobs need in `github_runner_macos_tart_runner_template_commands`. An instance adds no image or template to the disk, only what its running VM writes into its copy-on-write clone, up to `disk_gb`, which is freed when the VM is deleted.

To remove an instance, keep its entry and set `state: absent`. The role then stops it, and removes its launch agent and key; the state directory and logs remain. A run fails if it finds an instance's agent that the list no longer names.

## Linux guests

`github_runner_macos_tart_runner_guest_os: linux` runs an arm64 Linux guest for each job instead, for code the team does not trust, such as dependency updates and pull requests from outside it. The template gets the Linux runner, Docker, the GitHub CLI, current git from the git-core archive, jq and curl, and runners register with `self-hosted`, `Linux` and `ARM64` beside the label (`exadev-linux-vm` by default). Give a pinned Linux image that carries the Tart guest agent, such as `ghcr.io/cirruslabs/ubuntu@sha256:<64 hexadecimal digits>`.

The network limit is set outside the guest, so root inside it cannot lift it. Softnet drops IPv6 and non-public destinations, and `github_runner_macos_tart_runner_softnet_block` also refuses every private range, which covers the Mac's own side of the VM network. The supervisor refuses to start a Linux guest with any of those ranges open. The guest therefore asks public DNS servers. Public addresses, including the public address of the network the Mac is on, stay reachable.

macOS and Linux runners on one Mac are two applications of this role, one with each `guest_os`. Every default that names state on the host differs between them, so they share nothing: the state directory is `~/.exadev-tart-linux-runner` and the launch agent `io.exadev.tart-linux-runner`. Variables set in `host_vars` apply to both, so pass the Linux invocation's settings in the play:

```yaml
- hosts: linux_tart_runners
  roles:
    - role: exadev.github_runner.github_runner_macos_tart_runner
      vars:
        github_runner_macos_tart_runner_guest_os: linux
        github_runner_macos_tart_runner_instances: []
```

The two-VM limit is macOS's, so it does not count Linux guests; size CPU and memory for both.

## Changing a running host

Stopping a supervisor stops its VMs, so the role stops one only while none of its VMs has a job. It freezes the supervisor and each guest's runner listener, asks each guest for a job's worker process, and stops nothing if any has one or cannot answer. It asks every `github_runner_macos_tart_runner_drain_interval_seconds` for `github_runner_macos_tart_runner_drain_timeout_seconds`, then fails. A restart that is owed stays recorded in `restart.pending` in the state directory, and a later run makes it. The same applies to disabling the role, removing an instance and building a new template, which stops every supervisor first.

## How a job runs

A launchd agent in the connecting user's login session, one per instance, starts `supervisor.py`, which keeps up to `github_runner_macos_tart_runner_slots` VMs cycling. Each cycle:

1. registers a single-use runner for the repository or organisation through GitHub's just-in-time runner endpoint, using a GitHub App installation token;
2. clones the local template VM to a fresh VM named with `github_runner_macos_tart_runner_vm_prefix` and 32 hexadecimal digits, sets its CPU, memory and disk, and boots it headless on an isolated network;
3. waits for the Tart guest agent, then starts the guest's runner through `tart exec`, passing the runner configuration on standard input so it never appears in an argument list, a file or a log;
4. when the runner exits, stops and deletes the VM and removes the registration.

While the runner waits for a job, a declared disk need (`min_free_disk_gib`, see Settings) is checked again, just before the runner starts and then about once a minute. When the Tart storage volume no longer covers it together with the other running VMs' declarations, the supervisor removes the registration through GitHub's API and, only if that succeeds, stops and deletes the VM; the slot then waits the retry interval. GitHub refuses to remove a runner that has a job, so a running job is left to finish.

`job_timeout_seconds` bounds a job rather than the wait for one. A runner still waiting when it runs out is removed the same way and replaced. One GitHub will not remove has a job, which gets one further `job_timeout_seconds` from then before its VM is ended.

The supervisor only ever stops or deletes a VM, or deregisters a runner, whose name is its prefix plus 32 hexadecimal digits, and the prefix defaults to one that carries the host's inventory name so that supervisors on different hosts never touch each other's runners. A VM it could not delete keeps holding its slot, so a stuck VM can never let the host exceed its slot count. At start it deletes every such VM and offline registration a previous run left behind, and a reaper retries deletions every `github_runner_macos_tart_runner_reap_interval_seconds`. It records each prefix it has used in `vm-prefixes.json` beside its settings until no VM carries it, so after a prefix change the VMs left under the earlier one are still removed. A VM stranded before this record existed is not known to it.

## Settings

`github_runner_macos_tart_runner_enabled` is false by default. Enabling it needs an owner (`..._organization`), a repository of it (`..._repository`) unless the runners serve the whole organisation, a GitHub App with the permissions above installed there (`..._app_id`, `..._installation_id` and either `..._private_key` or `..._private_key_op_reference`), and `..._base_image`, an image reference pinned by digest (`name@sha256:...`). The role asserts the pin, because a template built from a moving tag would change under the fleet without a commit. Every other setting has a documented default in `defaults/main.yml`.

`github_runner_macos_tart_runner_slots` is at most two. Virtualization.framework runs at most two macOS guests at once on one host, and Apple's macOS licence allows two additional macOS instances per Apple-branded computer for software development and testing, so the limit is the host's, not the supervisor's.

Before registering or cloning a new VM, the supervisor checks one-minute host load, at most 3.0 per core by default (`github_runner_macos_tart_runner_max_load_per_core`), and any declared disk need. `github_runner_macos_tart_runner_min_free_disk_gib` is the host disk one job's VM is declared to need: a VM starts only when free space on the Tart storage volume covers it together with the declarations of the VMs already running from the same Tart home. It is zero by default, so no fixed amount of free space is required. Set either value to zero to disable that check. A deferred slot retries at the normal retry interval. The load and idle checks apply at admission only; the disk check also applies while a runner waits for a job (see How a job runs). Running jobs continue. Each instance checks for itself, before each VM of its own, with the role's limits unless its entry sets `min_free_disk_gib`, `max_load_per_core` or `admission`.

A load average counts waiting threads, so a host can be above the load limit while cores sit idle. `github_runner_macos_tart_runner_admission: idle_cpu` replaces the load check there: over several consecutive intervals the idle cores must cover the VM's vCPUs, and the VM's memory must be free, inactive or speculative, with normal memory pressure and nothing swapped out. The disk check still applies. The default is `load`.

## The template VM

On first run the role runs `prepare_base.sh`, which clones the pinned image, installs the checksummed runner package into it, turns off remote login and screen sharing (jobs reach the guest through the guest agent, never over the network), verifies both are off and clones the result to `github_runner_macos_tart_runner_template_name`. The role records a fingerprint of what the template is built from (the base image, the runner version and checksum, `github_runner_macos_tart_runner_template_commands` and `prepare_base.sh` itself) in `template.inputs` under its root directory, and a run that finds it changed deletes the template and builds a new one; to force a rebuild by hand, delete the template VM (`TART_HOME=<user dir>/.exadev-tart-runner/tart tart delete <template name>`, since the role keeps its VMs outside Tart's default home) and rerun the role.

The base image has Homebrew, Python and the Command Line Tools but no language toolchains. Put what a job needs in `github_runner_macos_tart_runner_template_commands`, a list of shell lines the template build runs once in the guest as its user, for example `curl -fsSL https://sh.rustup.rs | sh -s -- -y --profile minimal --default-toolchain none` for Rust. The guest's runner starts from a non-login shell, so a directory the job needs on its PATH goes in `github_runner_macos_tart_runner_guest_path` (the default is Homebrew's), for example `/opt/homebrew/bin:/opt/homebrew/sbin:/Users/admin/.cargo/bin`.

## Security

The supervisor runs as the user Ansible connects as, in that user's login session, so that user must be logged in at the console on each host. Virtualization.framework needs an unlocked login keychain to start a macOS guest (Tart's FAQ, headless machines), which a role account or a system daemon does not have. The App key is installed in that user's directory, owner-read-only, and is used only to mint installation tokens; it never enters a VM. The supervisor's programs live in a root-owned directory the user cannot rewrite. A VM's network is isolated with Tart's softnet mode. The disposable guest is the isolation boundary, so a job's code runs with the guest's administrator rights and cannot reach the user's files.

## Licensing

Tart is source-available. The licence file in its repository and the licensing page on its website describe different limits on free use, so read both, and Apple's macOS licence separately, before enabling this role on a fleet.

## Getting help

Open an issue on this repository. Include the role's settings with the App key left out and the end of `supervisor.stderr.log`; never paste the runner configuration or the key.
