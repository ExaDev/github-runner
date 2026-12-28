"""Tests for how the github_runner_arc role installs the in-cluster reconciler: the manifests templates/reconciler.yaml.j2 renders (through tests/reconciler/render.yml, with ansible-playbook), that a run the reconciler started never installs or removes the reconciler, that the settings the script requires are the ones the manifests give it, and that the image is built, smoke-tested and released like the role's other images."""

from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[2]
ROLE = ROOT / "roles" / "github_runner_arc"
RENDER = ROOT / "tests" / "reconciler" / "render.yml"
SCRIPT = ROOT / "scripts" / "reconcile.sh"
LABEL_KEY = "example.com/ci-eligible"


def render(**role_vars: Any) -> list[dict[str, Any]]:
    with tempfile.TemporaryDirectory() as work:
        output = Path(work) / "reconciler.yaml"
        extra = Path(work) / "extra.json"
        extra.write_text(json.dumps({"reconciler_output": str(output), **role_vars}))
        env = {**os.environ, "ANSIBLE_COLLECTIONS_PATH": str(ROOT / "playbooks" / "collections"), "ANSIBLE_LOCALHOST_WARNING": "false", "ANSIBLE_INVENTORY_UNPARSED_WARNING": "false", "ANSIBLE_HOME": str(Path(work) / "home")}
        completed = subprocess.run([os.environ.get("ANSIBLE_PLAYBOOK", "ansible-playbook"), str(RENDER), "-e", f"@{extra}"], env=env, cwd=work, capture_output=True, text=True, stdin=subprocess.DEVNULL, check=False)
        assert completed.returncode == 0, completed.stdout + completed.stderr
        return [document for document in yaml.safe_load_all(output.read_text()) if document]


def by_kind(manifests: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    found = {manifest["kind"]: manifest for manifest in manifests}
    assert len(found) == len(manifests), "two manifests of one kind"
    return found


class ManifestTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.manifests = by_kind(render(github_runner_arc_reconciler_repository="git@github.com:example/fleet.git", github_runner_arc_reconciler_limit="arc-host"))
        cls.cronjob = cls.manifests["CronJob"]
        cls.pod = cls.cronjob["spec"]["jobTemplate"]["spec"]["template"]["spec"]
        cls.container = cls.pod["containers"][0]
        cls.env = {variable["name"]: variable for variable in cls.container["env"]}

    def test_it_is_a_service_account_its_binding_and_the_cronjob(self) -> None:
        self.assertEqual(set(self.manifests), {"ServiceAccount", "ClusterRoleBinding", "CronJob"})
        for kind in ("ServiceAccount", "CronJob"):
            self.assertEqual(self.manifests[kind]["metadata"]["namespace"], "github-runner-platform")

    def test_the_account_is_cluster_admin_and_the_pass_runs_as_it(self) -> None:
        binding = self.manifests["ClusterRoleBinding"]
        account = self.manifests["ServiceAccount"]["metadata"]
        self.assertEqual(binding["roleRef"], {"apiGroup": "rbac.authorization.k8s.io", "kind": "ClusterRole", "name": "cluster-admin"})
        self.assertEqual(binding["subjects"], [{"kind": "ServiceAccount", "name": account["name"], "namespace": account["namespace"]}])
        self.assertEqual(self.pod["serviceAccountName"], account["name"])

    def test_passes_never_overlap_and_a_failed_one_is_not_retried_in_its_job(self) -> None:
        self.assertEqual(self.cronjob["spec"]["concurrencyPolicy"], "Forbid")
        self.assertEqual(self.cronjob["spec"]["schedule"], "*/5 * * * *")
        job = self.cronjob["spec"]["jobTemplate"]["spec"]
        self.assertEqual(job["backoffLimit"], 0)
        self.assertEqual(job["activeDeadlineSeconds"], 6600)
        self.assertEqual(self.pod["restartPolicy"], "Never")

    def test_the_settings_reach_the_script(self) -> None:
        values = {name: variable.get("value") for name, variable in self.env.items()}
        self.assertEqual(values["RECONCILE_REPOSITORY"], "git@github.com:example/fleet.git")
        self.assertEqual(values["RECONCILE_BRANCH"], "main")
        self.assertEqual(values["RECONCILE_PLAYBOOK"], "arc.yml")
        self.assertEqual(values["RECONCILE_REQUIREMENTS"], "requirements.yml")
        self.assertEqual(values["RECONCILE_LIMIT"], "arc-host")
        self.assertEqual(values["RECONCILE_INVENTORY"], "")
        self.assertEqual(values["RECONCILE_RESYNC_SECONDS"], "3600")
        self.assertEqual((values["RECONCILE_LOCK_NAMESPACE"], values["RECONCILE_LOCK_NAME"]), ("kube-system", "github-runner-arc-deploy"))
        self.assertEqual(values["RECONCILE_STATUS_CONFIGMAP"], "reconciler-status")
        self.assertEqual(self.env["RECONCILE_NAMESPACE"]["valueFrom"], {"fieldRef": {"fieldPath": "metadata.namespace"}})

    def test_every_setting_the_script_requires_is_given(self) -> None:
        found = re.search(r"^for name in (.+); do$", SCRIPT.read_text(), re.MULTILINE)
        assert found is not None, "the script's list of required settings"
        required = set(found.group(1).split())
        self.assertLessEqual(required, set(self.env))

    def test_check_mode_is_the_default(self) -> None:
        self.assertEqual(self.env["RECONCILE_CHECK_MODE"]["value"], "true")
        container = by_kind(render(github_runner_arc_reconciler_check_mode=False))["CronJob"]["spec"]["jobTemplate"]["spec"]["template"]["spec"]["containers"][0]
        self.assertIn({"name": "RECONCILE_CHECK_MODE", "value": "false"}, container["env"])

    def test_the_token_comes_from_its_secret_into_the_adapters_variable(self) -> None:
        self.assertEqual(self.env["OP_SERVICE_ACCOUNT_TOKEN"]["valueFrom"], {"secretKeyRef": {"name": "github-runner-reconciler-op", "key": "token"}})

    def test_the_deploy_key_is_an_optional_read_only_mount_where_the_script_looks(self) -> None:
        volumes = {volume["name"]: volume for volume in self.pod["volumes"]}
        self.assertEqual(volumes["git"]["secret"]["secretName"], "github-runner-reconciler-git")
        self.assertIs(volumes["git"]["secret"]["optional"], True)
        mounts = {mount["name"]: mount for mount in self.container["volumeMounts"]}
        self.assertIs(mounts["git"]["readOnly"], True)
        self.assertEqual(mounts["git"]["mountPath"], self.env["RECONCILE_GIT_KEY_DIR"]["value"])
        self.assertIn('key_dir="${RECONCILE_GIT_KEY_DIR:-' + mounts["git"]["mountPath"] + '}"', SCRIPT.read_text())

    def test_everything_written_goes_to_the_scratch_volume(self) -> None:
        self.assertIs(self.container["securityContext"]["readOnlyRootFilesystem"], True)
        mounts = {mount["mountPath"]: mount["name"] for mount in self.container["volumeMounts"]}
        self.assertEqual(mounts["/tmp"], "tmp")
        self.assertEqual(self.env["HOME"]["value"], "/tmp")
        self.assertEqual(self.env["TMPDIR"]["value"], "/tmp")

    def test_it_runs_unprivileged_with_bounded_memory(self) -> None:
        self.assertIs(self.pod["securityContext"]["runAsNonRoot"], True)
        self.assertIs(self.container["securityContext"]["allowPrivilegeEscalation"], False)
        self.assertEqual(self.container["securityContext"]["capabilities"], {"drop": ["ALL"]})
        self.assertIn("memory", self.container["resources"]["limits"])
        self.assertIn("memory", self.container["resources"]["requests"])

    def test_it_prefers_a_node_that_is_not_an_etcd_voter(self) -> None:
        [term] = self.pod["affinity"]["nodeAffinity"]["preferredDuringSchedulingIgnoredDuringExecution"]
        self.assertEqual(term["preference"]["matchExpressions"], [{"key": "node-role.kubernetes.io/etcd", "operator": "DoesNotExist"}])
        self.assertNotIn("requiredDuringSchedulingIgnoredDuringExecution", self.pod["affinity"]["nodeAffinity"])

    def test_its_nodes_can_be_chosen_apart_from_the_platforms(self) -> None:
        manifests = by_kind(render(github_runner_arc_reconciler_repository="git@github.com:example/fleet.git", github_runner_arc_reconciler_limit="arc-host", github_runner_arc_reconciler_node_selector={"trusted": "true"}))
        self.assertEqual(manifests["CronJob"]["spec"]["jobTemplate"]["spec"]["template"]["spec"]["nodeSelector"], {"trusted": "true"})

    def test_it_runs_on_the_eligible_nodes_at_the_platforms_priority(self) -> None:
        self.assertNotIn("nodeSelector", self.pod)
        self.assertEqual(self.pod["priorityClassName"], "github-runner-platform")
        pod = by_kind(render(github_runner_arc_node_label_key=LABEL_KEY, github_runner_arc_node_label_value="true"))["CronJob"]["spec"]["jobTemplate"]["spec"]["template"]["spec"]
        self.assertEqual(pod["nodeSelector"], {LABEL_KEY: "true"})

    def test_the_default_image_is_the_reconcilers_own_at_the_collection_version(self) -> None:
        defaults = yaml.safe_load((ROLE / "defaults" / "main.yml").read_text())
        self.assertEqual(self.container["image"], defaults["github_runner_arc_reconciler_image"])
        self.assertTrue(defaults["github_runner_arc_reconciler_image"].startswith("ghcr.io/exadev/github-runner-reconciler:"))


class RoleWiringTest(unittest.TestCase):
    def test_off_by_default(self) -> None:
        defaults = yaml.safe_load((ROLE / "defaults" / "main.yml").read_text())
        self.assertIs(defaults["github_runner_arc_reconciler_enabled"], False)
        self.assertIs(defaults["github_runner_arc_reconciler_running"], False)

    def test_a_run_the_reconciler_started_never_touches_the_reconciler(self) -> None:
        tasks = yaml.safe_load((ROLE / "tasks" / "main.yml").read_text())
        def flatten(found: list[dict[str, Any]]) -> list[dict[str, Any]]:
            return [leaf for task in found for leaf in ([task] if "block" not in task else flatten(task["block"] + task.get("always", [])))]

        flat = flatten(tasks)
        included = [task for task in flat if task.get("ansible.builtin.include_tasks") == "install_reconciler.yml"]
        self.assertEqual(len(included), 1)
        self.assertEqual(included[0]["when"], "not (github_runner_arc_reconciler_running | bool)")

    def test_the_script_sets_the_flag_that_skips_the_install(self) -> None:
        self.assertIn("github_runner_arc_reconciler_running: true", SCRIPT.read_text())

    def test_turning_it_off_removes_what_turning_it_on_installs(self) -> None:
        tasks = yaml.safe_load((ROLE / "tasks" / "install_reconciler.yml").read_text())
        install = [task for task in tasks if task.get("loop") == "{{ github_runner_arc_reconciler_resources }}"]
        remove = [task for task in tasks if task.get("kubernetes.core.k8s", {}).get("state") == "absent"]
        self.assertEqual(len(install), 1)
        self.assertEqual(len(remove), 1)
        self.assertEqual(install[0]["when"], "github_runner_arc_reconciler_enabled | bool")
        self.assertEqual(remove[0]["when"], "not (github_runner_arc_reconciler_enabled | bool)")
        self.assertIn("github_runner_arc_reconciler_resources | reverse", remove[0]["loop"])

    def test_every_reconciler_setting_has_an_argument_spec(self) -> None:
        defaults = yaml.safe_load((ROLE / "defaults" / "main.yml").read_text())
        specs = yaml.safe_load((ROLE / "meta" / "argument_specs.yml").read_text())["argument_specs"]["main"]["options"]
        names = {name for name in defaults if name.startswith("github_runner_arc_reconciler_")}
        self.assertEqual(names - set(specs), set())


    def test_a_reconciler_pass_installs_no_python_client_of_its_own(self) -> None:
        tasks = yaml.safe_load((ROLE / "tasks" / "main.yml").read_text())
        [client] = [task for task in tasks if task.get("ansible.builtin.include_role", {}).get("name") == "github_runner_k8s_client"]
        self.assertEqual(client["when"], "not (github_runner_arc_reconciler_running | bool)")

    def test_hosts_of_one_cluster_must_agree_on_whether_it_is_installed(self) -> None:
        validate = (ROLE / "tasks" / "validate.yml").read_text()
        self.assertIn("github_runner_arc_reconciler_enabled differs between", validate)


class ImageTest(unittest.TestCase):
    def test_the_release_stamps_builds_and_pushes_the_image(self) -> None:
        self.assertIn('"github_runner_arc_reconciler_image"', (ROOT / "scripts" / "release" / "stamp_version.py").read_text())
        release = yaml.safe_load((ROOT / ".github" / "workflows" / "release.yml").read_text())
        matrix = release["jobs"]["build-images"]["strategy"]["matrix"]["include"]
        self.assertIn({"name": "reconciler", "dockerfile": "reconciler/Dockerfile", "image": "ghcr.io/exadev/github-runner-reconciler"}, matrix)

    def test_the_images_kubectl_is_within_one_minor_of_the_tested_k3s(self) -> None:
        # kubectl supports one minor version of skew from the API server (https://kubernetes.io/releases/version-skew-policy/#kubectl), so it is pinned from the k3s the collection tests rather than taken from the base image's package, which follows the distribution's release.
        dockerfile = (ROOT / "reconciler" / "Dockerfile").read_text()
        self.assertNotRegex(dockerfile, r"apk add[^\n]*\bkubectl\b")
        pinned = re.search(r"^ARG KUBECTL_VERSION=v1\.(\d+)\.\d+$", dockerfile, re.MULTILINE)
        assert pinned is not None, "reconciler/Dockerfile pins KUBECTL_VERSION"
        cluster = yaml.safe_load((ROOT / "roles" / "github_runner_cluster" / "defaults" / "main.yml").read_text())
        tested = re.match(r"v1\.(\d+)\.", cluster["github_runner_cluster_k3s_tested_version"])
        assert tested is not None
        self.assertLessEqual(abs(int(pinned.group(1)) - int(tested.group(1))), 1)

    def test_pull_requests_build_and_smoke_test_the_image(self) -> None:
        ci = yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text())
        job = ci["jobs"]["reconciler-image"]
        steps = json.dumps(job["steps"])
        self.assertIn("reconciler/Dockerfile", steps)
        self.assertIn("tests/reconciler/image-smoke.sh", steps)
        self.assertIn("reconciler-image", ci["jobs"]["required-checks"]["needs"])


if __name__ == "__main__":
    unittest.main()
