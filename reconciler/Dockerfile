# Image for the in-cluster reconciler (see roles/github_runner_arc/templates/reconciler.yaml.j2 and docs/reconciler.md): the CronJob runs scripts/reconcile.sh, which fetches a fleet's inventory repository, installs the collections it pins and runs its ARC playbook against the cluster through the pod's ServiceAccount. It carries what that playbook runs on its control node: ansible-core with the Kubernetes Python client, helm, kubectl, git with ssh for a deploy key, openssl for the App JWT, jq and the 1Password CLI for the secrets adapter's service-account route. The CronJob pulls it without a pull Secret, so the published package must be public.
# 3.24 is the first Alpine release whose python3 (3.14) meets the pinned ansible-core's requires-python (>=3.13); 3.23 ships 3.12.
FROM alpine:3.24

RUN apk add --no-cache bash ca-certificates curl git helm jq openssh-client openssl python3 unzip

ARG TARGETARCH

# kubectl supports one minor version of skew from the API server, and Alpine's package follows the distribution's release (3.24 ships 1.36), so it is pinned to the minor of the k3s the collection tests (roles/github_runner_cluster/defaults/main.yml, github_runner_cluster_k3s_tested_version; tests/unit/test_reconciler_arc.py holds the two together), checked against the SHA-256 dl.k8s.io publishes beside each binary.
ARG KUBECTL_VERSION=v1.34.13
ARG KUBECTL_SHA256_AMD64=b4bb494e9466a7a94bb851414548bc0d3e2f8da90757e6eccc3371e648648591
ARG KUBECTL_SHA256_ARM64=66e8283d52d9bc1f9c0e9daade7c971cd20db5a379306862897dfb25395f3e03
RUN set -eu; \
  case "${TARGETARCH:-$(uname -m)}" in \
    amd64|x86_64) arch=amd64; sum="$KUBECTL_SHA256_AMD64" ;; \
    arm64|aarch64) arch=arm64; sum="$KUBECTL_SHA256_ARM64" ;; \
    *) echo "unsupported architecture: ${TARGETARCH:-$(uname -m)}" >&2; exit 1 ;; \
  esac; \
  curl -fsSLo /usr/local/bin/kubectl "https://dl.k8s.io/release/${KUBECTL_VERSION}/bin/linux/${arch}/kubectl"; \
  echo "${sum}  /usr/local/bin/kubectl" | sha256sum -c -; \
  chmod 0755 /usr/local/bin/kubectl

# Without the diff plugin kubernetes.core.helm cannot tell that a release with set_values is unchanged, so every pass upgrades every release, which restarts their listeners and takes most of the pass. Exact version, checked against the SHA-256 in the release's checksums file.
ARG HELM_DIFF_VERSION=3.15.16
ARG HELM_DIFF_SHA256_AMD64=41396f43a9cbd78831d72cd28f30e828a2d8f158d0c9c1acacfe1bafbaeb703f
ARG HELM_DIFF_SHA256_ARM64=2459d44b46d628e70de79cc3cbf70788f1e97aef6924398628f44452b1245e9b
ENV HELM_PLUGINS=/opt/helm/plugins
RUN set -eu; \
  case "${TARGETARCH:-$(uname -m)}" in \
    amd64|x86_64) arch=amd64; sum="$HELM_DIFF_SHA256_AMD64" ;; \
    arm64|aarch64) arch=arm64; sum="$HELM_DIFF_SHA256_ARM64" ;; \
    *) echo "unsupported architecture: ${TARGETARCH:-$(uname -m)}" >&2; exit 1 ;; \
  esac; \
  curl -fsSLo /tmp/helm-diff.tgz "https://github.com/databus23/helm-diff/releases/download/v${HELM_DIFF_VERSION}/helm-diff-linux-${arch}.tgz"; \
  echo "${sum}  /tmp/helm-diff.tgz" | sha256sum -c -; \
  mkdir -p "$HELM_PLUGINS"; \
  tar -xzf /tmp/helm-diff.tgz -C "$HELM_PLUGINS"; \
  rm /tmp/helm-diff.tgz; \
  helm diff version

# Pinned exactly, each released at least seven days before it was pinned, so a rebuild installs the same Python packages; the venv keeps them off the system Python.
COPY reconciler/requirements.txt /opt/reconciler/requirements.txt
RUN python3 -m venv /opt/ansible \
  && /opt/ansible/bin/pip install --no-cache-dir --requirement /opt/reconciler/requirements.txt

# The 1Password CLI, for the secrets adapter's OP_SERVICE_ACCOUNT_TOKEN route (roles/github_runner_secrets_onepassword). Exact version, checked against the SHA-256 of each architecture's archive from cache.agilebits.com before it is unpacked; a mismatch fails the build.
ARG OP_VERSION=2.43.0
ARG OP_SHA256_AMD64=bf8618bc435d44f024459f31c7e6c55f7497dcc4f05caf0168c59edd1facc751
ARG OP_SHA256_ARM64=1c346b87679da8e9457a0a2895501c5a3b9289f00f3bfdfdfdffd485eddf9857
RUN set -eu; \
  case "${TARGETARCH:-$(uname -m)}" in \
    amd64|x86_64) arch=amd64; sum="$OP_SHA256_AMD64" ;; \
    arm64|aarch64) arch=arm64; sum="$OP_SHA256_ARM64" ;; \
    *) echo "unsupported architecture: ${TARGETARCH:-$(uname -m)}" >&2; exit 1 ;; \
  esac; \
  curl -fsSLo /tmp/op.zip "https://cache.agilebits.com/dist/1P/op2/pkg/v${OP_VERSION}/op_linux_${arch}_v${OP_VERSION}.zip"; \
  echo "${sum}  /tmp/op.zip" | sha256sum -c -; \
  unzip -q /tmp/op.zip op -d /usr/local/bin; \
  rm /tmp/op.zip; \
  chmod 0755 /usr/local/bin/op

ENV PATH="/opt/ansible/bin:${PATH}"

COPY scripts/reconcile.sh /app/reconcile.sh
COPY roles/github_runner_arc/files/deploy-lock.sh /app/deploy-lock.sh
RUN chmod +x /app/reconcile.sh /app/deploy-lock.sh

# ssh refuses to run for a uid without a passwd entry, so the user a pass runs as has one.
RUN adduser -D -H -u 65532 -h /tmp reconciler

# A non-root user by number, so the pod's runAsNonRoot check can verify it without reading /etc/passwd.
USER 65532:65532
WORKDIR /tmp
ENTRYPOINT ["/app/reconcile.sh"]
