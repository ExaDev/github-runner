# github_runner_macos_tart_runner

Runs a disposable macOS virtual machine for each GitHub Actions job on an Apple Silicon Mac, using [Tart](https://github.com/openai/tart). It sits beside the k3s cluster and never joins it: ARC pods are Linux containers, and a persistent host runner (`github_runner_macos_actions_runner`) is not an isolation boundary, whereas a VM that is deleted after one job is.

## How a job runs

A launchd daemon starts `supervisor.py`, which keeps up to `github_runner_macos_tart_runner_slots` VMs cycling. Each cycle:

1. registers a single-use runner for the repository through GitHub's just-in-time runner endpoint, using a GitHub App installation token;
2. clones the local template VM to a fresh VM named with `github_runner_macos_tart_runner_vm_prefix` and 32 hexadecimal digits, sets its CPU, memory and disk, and boots it headless on an isolated network;
3. waits for the Tart guest agent, then starts the guest's runner through `tart exec`, passing the runner configuration on standard input so it never appears in an argument list, a file or a log;
4. when the runner exits, stops and deletes the VM and removes the registration.

The supervisor only ever stops or deletes a VM whose name is its prefix plus 32 hexadecimal digits. A VM it could not delete keeps holding its slot, so a stuck VM can never let the host exceed its slot count. At start it deletes every such VM and offline registration a previous run left behind, and a reaper retries deletions every `github_runner_macos_tart_runner_reap_interval_seconds`.

## Settings

`github_runner_macos_tart_runner_enabled` is false by default. Enabling it needs a repository (`..._organization`, `..._repository`), a GitHub App with repository Administration read and write and Metadata read installed on it (`..._app_id`, `..._installation_id` and either `..._private_key` or `..._private_key_op_reference`), and `..._base_image`, an image reference pinned by digest (`name@sha256:...`). The role asserts the pin, because a template built from a moving tag would change under the fleet without a commit. Every other setting has a documented default in `defaults/main.yml`.

`github_runner_macos_tart_runner_slots` is at most two. Virtualization.framework runs at most two macOS guests at once on one host, and Apple's macOS licence allows two additional macOS instances per Apple-branded computer for software development and testing, so the limit is the host's, not the supervisor's.

## The template VM

On first run the role runs `prepare_base.sh`, which clones the pinned image, installs the checksummed runner package into it, turns off remote login and screen sharing (jobs reach the guest through the guest agent, never over the network), verifies both are off and clones the result to `github_runner_macos_tart_runner_template_name`. Changing the base image or runner version does not rebuild an existing template: delete the template VM on the host and rerun the role.

## Security

The App key is installed owner-read-only for the supervisor's account and is used only to mint installation tokens; it never enters a VM. The supervisor's programs live in a root-owned directory outside the account's own. A VM's network is isolated with Tart's softnet mode. The disposable guest is the isolation boundary, so a job's code runs with the guest's administrator rights.

## Licensing

Tart and Orchard are source-available under their own licence terms, which limit free use by the total CPU cores of the hosts running them. Read the licence before enabling this role on a fleet.
