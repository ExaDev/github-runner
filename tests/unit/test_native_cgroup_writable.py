"""Tests the github_runner_cluster role's writable-cgroup runtime for native nodes (github_runner_cluster_native_cgroup_writable): the containerd template it places, the restart it causes, the RuntimeClass and node label it applies through a server, and their removal, against the stand-ins of native_stand_ins.py."""

from __future__ import annotations

import unittest

import yaml

from native_stand_ins import ROLE, NativeRoleHarness

DEFAULTS = yaml.safe_load((ROLE / "defaults" / "main.yml").read_text())
ON = {"github_runner_cluster_native_cgroup_writable": True}
HANDLER = "runc-cgroup-writable"
LABEL = "github-runner.exadev.com/cgroup-writable"


class CgroupWritableTest(NativeRoleHarness):
    def template(self):
        return self.file("github_runner_cluster_native_data_dir", "agent/etc/containerd/config-v3.toml.tmpl")

    def run_ok(self, host_vars=None, **kwargs):
        result = self.run_role(host_vars=host_vars, **kwargs)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result

    def restarts(self, since: int) -> list[str]:
        return [call for call in self.unit_calls(since) if call.startswith("systemctl restart")]

    def labelled(self, since: int = 0) -> list[str]:
        return [call for call in self.calls()[since:] if call.startswith("kubectl label ")]

    def test_it_is_off_by_default_and_a_run_without_it_places_and_applies_nothing(self) -> None:
        self.assertIs(DEFAULTS["github_runner_cluster_native_cgroup_writable"], False)
        self.run_ok()
        self.assertFalse(self.template().exists())
        self.assertFalse((self.state / "runtimeclass").exists())
        self.assertEqual(self.labelled(), [])

    def test_it_extends_k3ss_own_configuration_with_the_runtime_and_applies_the_class_and_label(self) -> None:
        self.run_ok(ON)
        text = self.template().read_text()
        self.assertIn('{{ template "base" . }}', text)
        runtime = f"[plugins.'io.containerd.cri.v1.runtime'.containerd.runtimes.'{HANDLER}'"
        for line in (f"{runtime}]", "cgroup_writable = true", f"{runtime}.options]", "SystemdCgroup = {{ .SystemdCgroup }}"):
            self.assertIn(line, text)
        applied = yaml.safe_load((self.state / "runtimeclass").read_text())
        self.assertEqual(applied, {"apiVersion": "node.k8s.io/v1", "kind": "RuntimeClass", "metadata": {"name": HANDLER}, "handler": HANDLER, "scheduling": {"nodeSelector": {LABEL: "true"}}})
        self.assertEqual(self.labelled(), [f"kubectl label --overwrite node laptop {LABEL}=true"])

    def test_the_agent_restarts_once_when_it_is_turned_on_and_not_again(self) -> None:
        self.run_ok()
        before = len(self.calls())
        self.run_ok(ON)
        self.assertEqual(self.restarts(before), ["systemctl restart k3s-agent"])
        before = len(self.calls())
        result = self.run_ok(ON)
        self.assertEqual(self.restarts(before), [])
        self.assertEqual(self.recap(result)["changed"], 0, result.stdout)

    def test_turning_it_off_removes_the_label_and_the_template_and_restarts_the_agent(self) -> None:
        self.run_ok(ON)
        before = len(self.calls())
        self.run_ok()
        self.assertFalse(self.template().exists())
        self.assertEqual(self.labelled(before), [f"kubectl label node laptop {LABEL}-"])
        self.assertEqual(self.restarts(before), ["systemctl restart k3s-agent"])

    def test_turned_off_while_nothing_is_started_the_next_started_run_removes_both(self) -> None:
        self.run_ok(ON)
        before = len(self.calls())
        self.run_ok({"github_runner_cluster_native_start": False})
        self.assertTrue(self.template().exists())
        self.assertEqual(self.labelled(before), [])
        self.run_ok()
        self.assertFalse(self.template().exists())
        self.assertEqual(self.labelled(before), [f"kubectl label node laptop {LABEL}-"])
        self.assertEqual(self.restarts(before), ["systemctl restart k3s-agent"])

    def test_a_template_the_role_did_not_write_is_never_replaced_or_removed(self) -> None:
        self.template().parent.mkdir(parents=True)
        for name in ("config-v3.toml.tmpl", "config.toml.tmpl"):
            with self.subTest(name=name):
                other = self.template().with_name(name)
                other.write_text("# the operator's own\n")
                result = self.run_role(host_vars=ON)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("was not written by this role", result.stdout)
                self.assertEqual(other.read_text(), "# the operator's own\n")
                self.run_ok()
                self.assertEqual(other.read_text(), "# the operator's own\n")
                other.unlink()

    def test_a_host_on_cgroup_v1_is_refused_before_the_template_is_written(self) -> None:
        self.paths["github_runner_cluster_native_cgroup_controllers_file"].unlink()
        result = self.run_role(host_vars=ON)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("cgroup v2", result.stdout)
        self.assertFalse(self.template().exists())

    def test_a_containerd_that_ignores_the_option_gets_no_label(self) -> None:
        (self.state / "runtime-version").write_text("containerd://2.0.5-k3s1")
        result = self.run_role(host_vars=ON)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("2.1", result.stdout)
        self.assertEqual(self.labelled(), [])

    def test_check_mode_reports_and_writes_nothing(self) -> None:
        self.running_as("agent")
        self.run_ok(ON, check=True)
        self.assertFalse(self.template().exists())
        self.assertEqual(self.labelled(), [])

    def test_a_compose_node_is_refused(self) -> None:
        result = self.run_role(host_vars={**ON, "github_runner_cluster_node_mode": "compose"})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("which is for a node with github_runner_cluster_node_mode: native", " ".join(result.stdout.split()))


if __name__ == "__main__":
    unittest.main()
