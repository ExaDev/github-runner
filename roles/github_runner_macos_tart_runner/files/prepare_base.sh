#!/usr/bin/env bash
# Builds the local template VM that every job's VM is cloned from.
#
# The source image must be pinned by digest, so a template is always built from known bytes. The script boots a throwaway clone, installs the pinned runner package into it with its checksum verified, turns off remote login and screen sharing (jobs are reached through the guest agent, never over the network), checks both are off, and clones the result to the template name. The throwaway VM is deleted on every exit.
#
# Environment: TEMPLATE_COMMANDS (optional, shell lines run in the guest), TART_BIN, BASE_IMAGE (name@sha256:digest), TEMPLATE_NAME, RUNNER_VERSION, RUNNER_SHA256, RUNNER_DIR.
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

if [[ -n "${TEMPLATE_COMMANDS:-}" ]]; then
  "${TART_BIN}" exec -i "${work}" /bin/bash -s <<<"set -euo pipefail"$'\n'"${TEMPLATE_COMMANDS}"
fi

"${TART_BIN}" stop "${work}"
wait "${vm_pid}" || true
vm_pid=""
"${TART_BIN}" clone "${work}" "${TEMPLATE_NAME}"
