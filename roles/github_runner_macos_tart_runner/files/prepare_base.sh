#!/usr/bin/env bash
# Builds the local template VM that every job's VM is cloned from.
#
# The source image must be pinned by digest, so a template is always built from known bytes. The script boots a throwaway clone, installs the pinned runner package into it with its checksum verified, turns off remote login (and on macOS screen sharing; jobs are reached through the guest agent, never over the network), checks that, and on Linux installs the job tools and points the resolver at public servers, since the host's side of the VM network is refused to jobs, and clones the result to the template name. The throwaway VM is deleted on every exit.
#
# Environment: TEMPLATE_COMMANDS (optional, shell lines run in the guest), TART_BIN, BASE_IMAGE (name@sha256:digest), TEMPLATE_NAME, RUNNER_VERSION, RUNNER_SHA256, RUNNER_DIR, GUEST_OS (macos, the default, or linux).
set -euo pipefail

: "${TART_BIN:?}" "${BASE_IMAGE:?}" "${TEMPLATE_NAME:?}" "${RUNNER_VERSION:?}" "${RUNNER_SHA256:?}" "${RUNNER_DIR:?}"

case "${BASE_IMAGE}" in
  *@sha256:????????????????????????????????????????????????????????????????) ;;
  *) echo "BASE_IMAGE must be pinned by digest (name@sha256:...), got: ${BASE_IMAGE}" >&2; exit 1 ;;
esac

work="${TEMPLATE_NAME}-prepare"
vm_pid=""

cleanup() {
  "${TART_BIN}" stop "${work}" >/dev/null 2>&1 || true
  if [[ -n "${vm_pid}" ]]; then wait "${vm_pid}" 2>/dev/null || true; fi
  "${TART_BIN}" delete "${work}" >/dev/null 2>&1 || true
}
trap cleanup EXIT

# An earlier build that was killed leaves its throwaway VM behind, and clone refuses a name that exists, so every build starts from none.
cleanup

"${TART_BIN}" clone "${BASE_IMAGE}" "${work}"
"${TART_BIN}" run --no-graphics --no-clipboard --no-audio "${work}" &
vm_pid=$!

ready=0
for _ in $(seq 1 90); do
  if "${TART_BIN}" exec "${work}" /usr/bin/true >/dev/null 2>&1; then ready=1; break; fi
  sleep 2
done
if [[ "${ready}" -ne 1 ]]; then echo "${work} never answered the guest agent" >&2; exit 1; fi

if [[ "${GUEST_OS:-macos}" == linux ]]; then
  package="actions-runner-linux-arm64-${RUNNER_VERSION}.tar.gz"
  "${TART_BIN}" exec -i "${work}" /bin/bash -s <<REMOTE
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
sudo apt-get update
# Hosted runners ship current git, which jobs rely on for subcommands the distribution's git lacks.
sudo apt-get install -y software-properties-common
sudo add-apt-repository -y ppa:git-core/ppa
# The distribution's gh lacks subcommands that hosted runners have, such as attestation.
curl -fsSL https://cli.github.com/packages/githubcli-archive-keyring.gpg | sudo tee /etc/apt/keyrings/githubcli.gpg >/dev/null
echo "deb [arch=arm64 signed-by=/etc/apt/keyrings/githubcli.gpg] https://cli.github.com/packages stable main" | sudo tee /etc/apt/sources.list.d/github-cli.list >/dev/null
sudo apt-get update
sudo apt-get install -y build-essential ca-certificates curl docker.io docker-buildx docker-compose-v2 gh git jq libatomic1 unzip zstd
sudo usermod -aG docker admin
mkdir -p "${RUNNER_DIR}"
curl -fsSL -o "/tmp/${package}" "https://github.com/actions/runner/releases/download/v${RUNNER_VERSION}/${package}"
echo "${RUNNER_SHA256}  /tmp/${package}" | sha256sum -c -
tar -xzf "/tmp/${package}" -C "${RUNNER_DIR}"
rm -f "/tmp/${package}"
sudo "${RUNNER_DIR}/bin/installdependencies.sh"
# The guest lives for one job, so it takes its updates here and never during the job: an upgrade that restarts the guest agent kills the runner, which is the agent's child.
sudo apt-get upgrade -y
sudo systemctl mask --now apt-daily.timer apt-daily-upgrade.timer apt-daily.service apt-daily-upgrade.service unattended-upgrades.service
echo '\$nrconf{restart} = "l";' | sudo tee /etc/needrestart/conf.d/list-only.conf >/dev/null
# The setup-* actions' prebuilt toolchains expect the hosted runners' tool cache path, which the job user must be able to write.
sudo install -d -o admin -g admin /opt/hostedtoolcache
echo AGENT_TOOLSDIRECTORY=/opt/hostedtoolcache >> "${RUNNER_DIR}/.env"
sudo systemctl disable --now ssh.socket 2>/dev/null || true
sudo systemctl disable --now ssh
if systemctl is-active --quiet ssh; then echo "remote login is still on" >&2; exit 1; fi
# Jobs cannot reach the host's resolver, which is what DHCP offers, so the guest takes none from DHCP and asks public ones.
sudo mkdir -p /etc/systemd/resolved.conf.d
printf '[Resolve]\nDNS=1.1.1.1 8.8.8.8\nDomains=~.\n' | sudo tee /etc/systemd/resolved.conf.d/public.conf >/dev/null
printf 'network:\n  version: 2\n  ethernets:\n    all-en:\n      match: {name: "en*"}\n      dhcp4: true\n      dhcp4-overrides:\n        use-dns: false\n' | sudo tee /etc/netplan/99-public-dns.yaml >/dev/null
sudo chmod 600 /etc/netplan/99-public-dns.yaml
sudo netplan generate
sync
REMOTE
else
package="actions-runner-osx-arm64-${RUNNER_VERSION}.tar.gz"
"${TART_BIN}" exec -i "${work}" /bin/bash -s <<REMOTE
set -euo pipefail
mkdir -p "${RUNNER_DIR}"
curl -fsSL -o "/tmp/${package}" "https://github.com/actions/runner/releases/download/v${RUNNER_VERSION}/${package}"
echo "${RUNNER_SHA256}  /tmp/${package}" | shasum -a 256 -c -
tar -xzf "/tmp/${package}" -C "${RUNNER_DIR}"
rm -f "/tmp/${package}"
for service in com.openssh.sshd com.apple.screensharing; do
  sudo launchctl disable "system/\${service}"
  sudo launchctl bootout "system/\${service}" || true
  sudo launchctl print-disabled system | grep -q "\"\${service}\" => disabled"
done
REMOTE

fi

if [[ -n "${TEMPLATE_COMMANDS:-}" ]]; then
  "${TART_BIN}" exec -i "${work}" /bin/bash -s <<<"set -euo pipefail"$'\n'"${TEMPLATE_COMMANDS}"
fi

"${TART_BIN}" stop "${work}"
wait "${vm_pid}" || true
vm_pid=""
"${TART_BIN}" clone "${work}" "${TEMPLATE_NAME}"
