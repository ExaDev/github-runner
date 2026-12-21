# github_runner_k8s_client

Installs the `kubernetes` Python package into a dedicated virtualenv on the target host and sets `ansible_python_interpreter` to that virtualenv's Python, so `kubernetes.core` modules work even where the system Python is externally managed (PEP 668, as with Homebrew's Python on macOS). Including it a second time in the same play is a no-op.

The `github_runner_cluster` and `github_runner_arc` roles include it themselves, only on hosts that talk to the Kubernetes API, so it rarely needs listing in a playbook.

## Variables

- `github_runner_k8s_client_venv_path`: where the virtualenv lives. Defaults to `~/.ansible-github-runner-venv` on the target host.

## Waiting for the API

`tasks_from: wait_for_api` waits, bounded, for the API a kubeconfig reaches to answer `/readyz`, through `kubectl get --raw /readyz`, retrying only a transient failure (the `exadev.github_runner.k8s_api_transient` test: a refused, reset or cut connection, a 503 or a failing `/readyz`). Both other roles include it through their own `tasks/wait_for_api.yml` before each phase that talks to the cluster. It takes `github_runner_k8s_client_api_kubeconfig` (empty leaves kubectl to `KUBECONFIG`), `github_runner_k8s_client_api_retries` and `github_runner_k8s_client_api_delay`, all required (`meta/argument_specs.yml`).

## Example

```yaml
- ansible.builtin.include_role:
    name: exadev.github_runner.github_runner_k8s_client
```
