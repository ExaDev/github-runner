#!/usr/bin/env bash
# Runs the github_runner_arc role's Node preload (templates/node-autoselection.cjs.j2), rendered through Ansible's template module, under each Node release a job may run, the way the runner container's default NODE_OPTIONS loads it: --require with an absolute path. Every release must start and exit 0; where net.getDefaultAutoSelectFamilyAttemptTimeout exists (from 18.18.0 and 19.8.0) it must report the rendered timeout, and where it does not the preload must leave Node alone. The releases straddle the ones that refuse --network-family-autoselection-attempt-timeout in NODE_OPTIONS (before 20.13.0 and 22.1.0), which is why the role preloads a file instead of setting that flag.
#
# Usage: tests/node_preload/run.sh [version...]. Needs curl, tar, shasum or sha256sum, and ansible (ANSIBLE overrides which ad hoc command renders the template). Downloads each release's official tarball for this host's platform from nodejs.org and checks it against the release's SHASUMS256.txt before extracting it.
set -euo pipefail

repo_root="$(cd "$(dirname "$0")/../.." && pwd)"
ansible_command="${ANSIBLE:-ansible}"
# 16 lacks the setter, 18.20 and 20.12 and 22.0 refuse the flag but have the setter, 20.13 accepts both, 24 is the runner's own.
versions=("$@")
[ "${#versions[@]}" -gt 0 ] || versions=(16.20.2 18.20.8 20.12.2 20.13.0 22.0.0 24.24.0)
timeout_ms=2000
work="$(mktemp -d "${TMPDIR:-/tmp}/grtest-node-preload.XXXXXX")"
trap 'rm -rf "$work"' EXIT

fail() { echo "FAIL: $*" >&2; exit 1; }

case "$(uname -s)" in
  Linux) os=linux ;;
  Darwin) os=darwin ;;
  *) fail "no Node tarball for $(uname -s)" ;;
esac
case "$(uname -m)" in
  x86_64 | amd64) arch=x64 ;;
  arm64 | aarch64) arch=arm64 ;;
  *) fail "no Node tarball for $(uname -m)" ;;
esac
if command -v sha256sum >/dev/null; then sha256() { sha256sum "$1" | cut -d' ' -f1; }; else sha256() { shasum -a 256 "$1" | cut -d' ' -f1; }; fi

# An absolute path, as the role's NODE_OPTIONS gives it: a relative --require resolves against each process's working directory.
preload="$work/node-autoselection.cjs"
ANSIBLE_LOCALHOST_WARNING=false ANSIBLE_INVENTORY_UNPARSED_WARNING=false "$ansible_command" localhost -c local -m ansible.builtin.template \
  -a "src=$repo_root/roles/github_runner_arc/templates/node-autoselection.cjs.j2 dest=$preload mode=0444" \
  -e "github_runner_arc_node_autoselection_attempt_timeout_ms=$timeout_ms" >/dev/null

for version in "${versions[@]}"; do
  name="node-v$version-$os-$arch"
  curl -fsSL -o "$work/$name.tar.gz" "https://nodejs.org/dist/v$version/$name.tar.gz"
  expected="$(curl -fsSL "https://nodejs.org/dist/v$version/SHASUMS256.txt" | awk -v file="$name.tar.gz" '$2 == file { print $1 }')"
  [ -n "$expected" ] || fail "$name.tar.gz is not in v$version's SHASUMS256.txt"
  [ "$(sha256 "$work/$name.tar.gz")" = "$expected" ] || fail "$name.tar.gz does not match v$version's SHASUMS256.txt"
  tar -xzf "$work/$name.tar.gz" -C "$work" "$name/bin/node"
  node="$work/$name/bin/node"
  if ! reported="$(NODE_OPTIONS="--require=$preload" "$node" -e "const net = require('net'); console.log(typeof net.getDefaultAutoSelectFamilyAttemptTimeout === 'function' ? net.getDefaultAutoSelectFamilyAttemptTimeout() : 'no API')" 2>&1)"; then
    fail "Node $version did not start with the preload: $reported"
  fi
  if [ "$reported" = "no API" ]; then
    "$node" -e "process.exit(typeof require('net').setDefaultAutoSelectFamilyAttemptTimeout === 'function' ? 1 : 0)" || fail "Node $version has the setter but its getter is missing"
  elif [ "$reported" != "$timeout_ms" ]; then
    fail "Node $version reports an attempt timeout of $reported, not $timeout_ms"
  fi
  echo "Node $version: exit 0, attempt timeout $reported"
done
