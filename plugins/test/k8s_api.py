"""Jinja tests for the results of tasks that talk to a Kubernetes API: kubernetes.core's modules (k8s, k8s_info, helm) and kubectl or helm run as commands."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping

DOCUMENTATION = """
name: k8s_api_transient
short_description: Whether a failed task's API call failed only because the API server was briefly unavailable
description:
  - True for a failed result whose error is one a restarting API server gives, so that the same call is expected to succeed once the server is back: the connection refused, reset or closed before a response (EOF), a 503 Service Unavailable, or a /readyz that reports a check failing.
  - False for a result that did not fail, and for every other error, an API refusal (401, 403, 404, 409, 422 and the rest) or a bad object or kubeconfig among them, since retrying those repeats the failure.
  - A looped task's overall result (one with results) is false: until judges each item of a loop on its own result.
  - On ansible-core 2.19 and later, until sees a module's unhandled exception as a failed result with an exception and no msg, stderr or module_stderr: ansible-core writes its message only after the retries. kubernetes.core's k8s and k8s_info let the client's connection error out unhandled when they create the API client (get_api_client catches only ConfigException), and every other failure of theirs, an API refusal, a missing kubeconfig or a missing kubernetes library among them, keeps its msg. So that shape is taken as transient. Its cost is that an unhandled exception that is not a connection error, a module bug, is retried for the whole budget before it fails.
options:
  _input:
    description: The registered result of one task, or of one item of a looped task.
    type: dict
    required: true
"""

# The error text each client prints for a server that is restarting, as captured from kubernetes.core 7.0.0 with the kubernetes Python client 36.0.3 (as ansible-core 2.21.7 reports them after the retries, and before 2.19 also in module_stderr), kubectl and helm against a closed port, a port that accepts and closes the connection, and stub servers answering 503 or a failing /readyz (tests/unit/test_k8s_api_retry.py keeps every capture). The Python client reports a refused connection as "[Errno 111] Connection refused" (61 on macOS), kubectl as "... was refused", and helm and Go clients as "connect: connection refused"; a connection closed before the response is "Unable to connect to the server: EOF" from kubectl, '...": EOF' from helm and "UNEXPECTED_EOF_WHILE_READING" from Python over TLS.
TRANSIENT_TEXT = (
    "connection refused",
    "was refused - did you specify the right host or port",
    "connection reset by peer",
    "unable to connect to the server: eof",
    '": eof',
    "unexpected_eof_while_reading",
    "eof occurred in violation of protocol",
    "error from server (serviceunavailable)",
    "the server is currently unable to handle the request",
    "'503\nreason: service unavailable",
    '"code": 503',
    "readyz check failed",
)


def k8s_api_transient(result: Mapping[str, object]) -> bool:
    """Whether result, a registered task result, failed only because the API server was briefly unavailable (see DOCUMENTATION)."""
    if not result.get("failed") or "results" in result:
        return False
    if result.get("reason") == "Service Unavailable":
        return True
    texts = [str(result[key]) for key in ("msg", "stderr", "module_stderr") if result.get(key)]
    if not texts:
        # An unhandled exception as until sees it on ansible-core 2.19 and later (see DOCUMENTATION).
        return "exception" in result
    text = "\n".join(texts).lower()
    return any(fragment in text for fragment in TRANSIENT_TEXT)


def k8s_namespace_pending(result: Mapping[str, object], namespaces: Iterable[str], check_mode: bool) -> bool:
    """Whether result failed only because, in check mode, the object's namespace is one of namespaces, which the run creates and check mode therefore has not created.

    kubernetes.core runs check mode as a server-side dry run, so creating an object in a namespace that does not exist is refused with a 404 naming the namespace. Such an object would be created by a real run, so a task reports it as changed rather than failed. False outside check mode, for a namespace not listed, and for every other failure. The API's Status message reaches msg inside one or two layers of quoting, depending on the client, so any run of backslashes before its quotes is accepted.
    """
    if not check_mode or not result.get("failed"):
        return False
    message = str(result.get("msg", ""))
    return any(re.search(rf'namespaces \\*"{re.escape(namespace)}\\*" not found', message) for namespace in namespaces)


class TestModule:
    def tests(self) -> dict[str, Callable[..., bool]]:
        return {"k8s_api_transient": k8s_api_transient, "k8s_namespace_pending": k8s_namespace_pending}
