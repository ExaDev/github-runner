# Image for the in-cluster reconciler (see roles/github_runner_arc/templates/reconciler.yaml.j2 and docs/reconciler.md): the CronJob runs scripts/reconcile.sh, which fetches a fleet's inventory repository, installs the collections it pins and runs its ARC playbook against the cluster through the pod's ServiceAccount. It carries what that playbook runs on its control node: ansible-core with the Kubernetes Python client, helm, kubectl, git with ssh for a deploy key, openssl for the App JWT, jq and the 1Password CLI for the secrets adapter's service-account route. The CronJob pulls it without a pull Secret, so the published package must be public.
FROM alpine:3.20

RUN apk add --no-cache bash ca-certificates curl git helm jq kubectl openssh-client openssl python3 unzip

# Pinned exactly, each released at least seven days before it was pinned, so a rebuild installs the same Python packages; the venv keeps them off the system Python.
COPY reconciler/requirements.txt /opt/reconciler/requirements.txt
RUN python3 -m venv /opt/ansible \
  && /opt/ansible/bin/pip install --no-cache-dir --requirement /opt/reconciler/requirements.txt

# The 1Password CLI, for the secrets adapter's OP_SERVICE_ACCOUNT_TOKEN route (roles/github_runner_secrets_onepassword). Exact version, checked against the SHA-256 of each architecture's archive from cache.agilebits.com before it is unpacked; a mismatch fails the build.
ARG TARGETARCH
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
RUN chmod +x /app/reconcile.sh

# A non-root user by number, so the pod's runAsNonRoot check can verify it without reading /etc/passwd.
USER 65532:65532
WORKDIR /tmp
ENTRYPOINT ["/app/reconcile.sh"]
