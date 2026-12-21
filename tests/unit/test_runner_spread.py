"""Tests for how the github_runner_arc role spreads runner pods across nodes: every scale set's runner pods carry their scope's label and an anti-affinity term against every runner pod of that scope, whichever scale set and namespace it belongs to, so neither one set's pods nor two sets of the same scope pile onto one node. Rendered through the role's own tasks/render_scale_set_values.yml (tests/capabilities/render.yml) for every profile shape the role supports."""

from __future__ import annotations

import importlib.util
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
PLUGIN = ROOT / "plugins" / "filter" / "arc.py"
RENDER = ROOT / "tests" / "capabilities" / "render.yml"
ROLE_VARS = ROOT / "roles" / "github_runner_arc" / "vars" / "main.yml"
_spec = importlib.util.spec_from_file_location("arc_filters", PLUGIN)
assert _spec is not None and _spec.loader is not None
arc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(arc)

NAMESPACE_LABELS: dict[str, str] = yaml.safe_load(ROLE_VARS.read_text())["github_runner_arc_scale_set_namespace_labels"]
# Written out rather than read from vars/main.yml: what selects a scope's runner pods is part of the role's contract, so renaming it has to change this test too.
SCOPE_LABEL = "github-runner.exadev/scope"
HOSTNAME = "kubernetes.io/hostname"
# What Kubernetes accepts as a label value (apimachinery's validation.IsValidLabelValue): at most 63 characters, alphanumeric at each end, '-', '_' and '.' between.
LABEL_VALUE = re.compile(r"^(([A-Za-z0-9][-A-Za-z0-9_.]*)?[A-Za-z0-9])?$")
BURST_KEY = "example.com/ci-burst"
SIZING = {"node_allocatable_cpu": 8, "node_allocatable_memory_gib": 16, "node_count": 3, "pod_cpu_request": 1, "pod_memory_request_gib": 2}
CATALOGUE: dict[str, Any] = {"node": {"image": "ghcr.io/example/toolcache-node:22.11.0"}}


def expand(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return every profile arc_profiles expands from entries, failing on any error."""
    result = arc.arc_profiles([{"image": "ghcr.io/example/runner:1", **entry} for entry in entries], require_app_id=False)
    assert result["errors"] == [], result["errors"]
    profiles: list[dict[str, Any]] = result["profiles"]
    return profiles


def render(profile: dict[str, Any], **role_vars: Any) -> dict[str, Any]:
    """Render the release's values for an expanded profile through the role's own tasks and return them parsed."""
    with tempfile.TemporaryDirectory() as work:
        output = Path(work) / "rendered.json"
        extra = Path(work) / "extra.json"
        extra.write_text(json.dumps({"profile": profile, "github_runner_arc_capabilities": CATALOGUE, "render_output": str(output), "github_runner_arc_runner_env": {}, **role_vars}))
        env = {**os.environ, "ANSIBLE_COLLECTIONS_PATH": str(ROOT / "playbooks" / "collections"), "ANSIBLE_LOCALHOST_WARNING": "false", "ANSIBLE_INVENTORY_UNPARSED_WARNING": "false", "ANSIBLE_HOME": work, "ANSIBLE_LOCAL_TEMP": work}
        completed = subprocess.run([os.environ.get("ANSIBLE_PLAYBOOK", "ansible-playbook"), str(RENDER), "-e", f"@{extra}"], env=env, cwd=work, capture_output=True, text=True, stdin=subprocess.DEVNULL)
        assert completed.returncode == 0, completed.stdout + completed.stderr
        values: dict[str, Any] = json.loads(output.read_text())["values"]
        return values


def selector_matches(selector: dict[str, Any], labels: dict[str, str]) -> bool:
    """Whether a Kubernetes label selector (matchLabels and matchExpressions) selects an object with labels; an empty selector selects everything."""
    if any(labels.get(key) != value for key, value in (selector.get("matchLabels") or {}).items()):
        return False
    for expression in selector.get("matchExpressions") or []:
        key, operator, values = expression["key"], expression["operator"], expression.get("values") or []
        if operator == "In" and labels.get(key) not in values:
            return False
        if operator == "NotIn" and key in labels and labels[key] in values:
            return False
        if operator == "Exists" and key not in labels:
            return False
        if operator == "DoesNotExist" and key in labels:
            return False
    return True


def pod_labels(values: dict[str, Any]) -> dict[str, str]:
    labels: dict[str, str] = ((values.get("template") or {}).get("metadata") or {}).get("labels") or {}
    return labels


def spread_terms(values: dict[str, Any], kind: str) -> list[dict[str, Any]]:
    """The runner pod's pod anti-affinity terms on the node's hostname, of kind preferred or required, as podAffinityTerm mappings."""
    anti = (((values["template"]["spec"].get("affinity") or {}).get("podAntiAffinity")) or {})
    if kind == "preferred":
        terms = [entry["podAffinityTerm"] for entry in anti.get("preferredDuringSchedulingIgnoredDuringExecution") or []]
    else:
        terms = list(anti.get("requiredDuringSchedulingIgnoredDuringExecution") or [])
    return [term for term in terms if term["topologyKey"] == HOSTNAME]


def spreads_against(term: dict[str, Any], other: dict[str, Any], other_values: dict[str, Any]) -> bool:
    """Whether an anti-affinity term counts the runner pods of another expanded profile: its pod selector matches their labels and its namespaces include theirs (a term with neither namespaces nor namespaceSelector covers only the pod's own namespace)."""
    if not selector_matches(term["labelSelector"], pod_labels(other_values)):
        return False
    if "namespaceSelector" in term:
        return selector_matches(term["namespaceSelector"], {**NAMESPACE_LABELS, "kubernetes.io/metadata.name": other["namespace"]})
    return other["namespace"] in (term.get("namespaces") or [])


# Every profile shape the role supports, in two scopes: an organisation and a repository of another account. Pooled (autoscale) and not, the role's own values template and a values file (one with an affinity and a spread constraint of its own), the chart's dind mode, capabilities, a node_selector, burst nodes and burst nodes only.
class RunnerSpreadTest(unittest.TestCase):
    profiles: list[dict[str, Any]]
    rendered: dict[str, dict[str, Any]]
    work: tempfile.TemporaryDirectory[str]

    @classmethod
    def setUpClass(cls) -> None:
        cls.work = tempfile.TemporaryDirectory()
        # An exclusive burst profile takes no max_runners or sizing, so its maxRunners comes from the overlay and its runner container from a values file.
        burst_only = Path(cls.work.name) / "burst-only-values.yaml"
        burst_only.write_text(yaml.safe_dump({"minRunners": 0, "template": {"spec": {"containers": [{"name": "runner", "command": ["/home/runner/run.sh"]}]}}}))
        own_affinity = Path(cls.work.name) / "own-affinity-values.yaml"
        own_affinity.write_text(yaml.safe_dump({
            "maxRunners": 2,
            "template": {
                "metadata": {"labels": {"example.com/team": "build"}},
                "spec": {
                    "containers": [{"name": "runner", "command": ["/home/runner/run.sh"]}],
                    "affinity": {
                        "nodeAffinity": {"preferredDuringSchedulingIgnoredDuringExecution": [{"weight": 10, "preference": {"matchExpressions": [{"key": "kubernetes.io/arch", "operator": "In", "values": ["arm64"]}]}}]},
                        "podAntiAffinity": {"preferredDuringSchedulingIgnoredDuringExecution": [{"weight": 5, "podAffinityTerm": {"topologyKey": "topology.kubernetes.io/zone", "labelSelector": {"matchLabels": {"example.com/team": "build"}}}}]},
                    },
                    "topologySpreadConstraints": [{"maxSkew": 1, "topologyKey": "topology.kubernetes.io/zone", "whenUnsatisfiable": "ScheduleAnyway", "labelSelector": {"matchLabels": {"example.com/team": "build"}}}],
                },
            },
        }))
        cls.profiles = expand([
            {"name": "Example", "scale_set_profiles": [
                {"suffix": "", "values_file": "", "sizing": SIZING, "autoscale": False},
                {"suffix": "-pooled", "max_runners": 3, "autoscale": True},
                {"suffix": "-dind", "max_runners": 1, "container_mode": "dind", "runs_on_label": "example-docker"},
                {"suffix": "-caps", "max_runners": 2, "capabilities": ["node"], "runs_on_label": "example-caps"},
                {"suffix": "-amd64", "max_runners": 2, "node_selector": {"kubernetes.io/arch": "amd64"}, "runs_on_label": "example-amd64"},
                {"suffix": "-burst", "sizing": SIZING, "burst": {"node_label_key": BURST_KEY, "max_runners": 2}, "runs_on_label": "example-burst"},
                {"suffix": "-burst-only", "burst": {"node_label_key": BURST_KEY, "max_runners": 2, "exclusive": True}, "values_file": str(burst_only), "runs_on_label": "example-burst-only"},
                {"suffix": "-own-affinity", "values_file": str(own_affinity), "runs_on_label": "example-own"},
            ]},
            {"name": "Someone", "repository": "a-repository", "scale_set_profiles": [
                {"suffix": "", "max_runners": 2, "autoscale": True, "scale_set_labels": ["someone--a-repository-runners", "someone-runners"]},
                {"suffix": "-amd64", "max_runners": 2, "node_selector": {"kubernetes.io/arch": "amd64"}, "scale_set_labels": ["someone--a-repository-runners-amd64", "someone-runners"]},
            ]},
        ])
        cls.rendered = {profile["label"]: render(profile, github_runner_arc_node_label_key="example.com/ci-eligible") for profile in cls.profiles}

    @classmethod
    def tearDownClass(cls) -> None:
        cls.work.cleanup()

    def test_every_runner_pod_carries_its_scopes_label(self) -> None:
        for profile in self.profiles:
            with self.subTest(profile=profile["label"]):
                value = pod_labels(self.rendered[profile["label"]]).get(SCOPE_LABEL)
                self.assertEqual(value, arc.arc_scope_label_value(profile["scope"]))

    def test_every_runner_pod_spreads_against_every_set_of_its_scope_and_no_other(self) -> None:
        for profile in self.profiles:
            values = self.rendered[profile["label"]]
            with self.subTest(profile=profile["label"]):
                [term] = spread_terms(values, "preferred")
                self.assertEqual(spread_terms(values, "required"), [])
                for other in self.profiles:
                    self.assertEqual(spreads_against(term, other, self.rendered[other["label"]]), other["scope"] == profile["scope"], f"{profile['label']} against {other['label']}")

    def test_the_spread_keeps_what_the_placement_and_the_values_file_set(self) -> None:
        own = self.rendered["Example-own-affinity"]
        affinity = own["template"]["spec"]["affinity"]
        self.assertEqual(affinity["nodeAffinity"]["preferredDuringSchedulingIgnoredDuringExecution"][0]["weight"], 10)
        self.assertEqual([entry["podAffinityTerm"]["topologyKey"] for entry in affinity["podAntiAffinity"]["preferredDuringSchedulingIgnoredDuringExecution"]], ["topology.kubernetes.io/zone", HOSTNAME])
        self.assertEqual(len(own["template"]["spec"]["topologySpreadConstraints"]), 1)
        self.assertEqual(pod_labels(own)["example.com/team"], "build")
        for label in ("Example-burst", "Example-burst-only"):
            with self.subTest(profile=label):
                self.assertIn("nodeAffinity", self.rendered[label]["template"]["spec"]["affinity"])
        self.assertEqual(self.rendered["Example-amd64"]["template"]["spec"]["nodeSelector"], {"example.com/ci-eligible": "true", "kubernetes.io/arch": "amd64"})


class RunnerSpreadSettingTest(unittest.TestCase):
    def setUp(self) -> None:
        [self.profile] = expand([{"name": "Someone", "repository": "a-repository", "scale_set_profiles": [{"max_runners": 2}]}])

    def test_required_makes_the_term_a_scheduling_rule(self) -> None:
        values = render(self.profile, github_runner_arc_runner_spread="required")
        self.assertEqual(spread_terms(values, "preferred"), [])
        [term] = spread_terms(values, "required")
        self.assertTrue(spreads_against(term, self.profile, values))

    def test_none_adds_neither_the_label_nor_the_term(self) -> None:
        values = render(self.profile, github_runner_arc_runner_spread="none")
        self.assertNotIn(SCOPE_LABEL, pod_labels(values))
        self.assertNotIn("affinity", values["template"]["spec"])


class ScopeLabelValueTest(unittest.TestCase):
    def test_the_value_is_a_valid_label_value_for_every_scope_shape(self) -> None:
        scopes = ["Example", "Someone/a-repository", "Someone/repo.with_dots", "Someone/ends-with-dash-", "Someone/_leading", "a" * 39 + "/" + "b" * 100, "x/" + "." * 60]
        for scope in scopes:
            with self.subTest(scope=scope):
                value = arc.arc_scope_label_value(scope)
                self.assertLessEqual(len(value), 63)
                self.assertRegex(value, LABEL_VALUE)

    def test_the_value_names_the_scope_when_it_fits_and_tells_long_scopes_apart(self) -> None:
        self.assertEqual(arc.arc_scope_label_value("Someone/a-repository"), "someone.a-repository")
        self.assertEqual(arc.arc_scope_label_value("Example"), "example")
        long_a, long_b = "a" * 39 + "/" + "b" * 99 + "c", "a" * 39 + "/" + "b" * 99 + "d"
        self.assertNotEqual(arc.arc_scope_label_value(long_a), arc.arc_scope_label_value(long_b))
        # Scopes are case-insensitive on GitHub, as the role's duplicate check treats them.
        self.assertEqual(arc.arc_scope_label_value("Someone/A-Repository"), arc.arc_scope_label_value("someone/a-repository"))


if __name__ == "__main__":
    unittest.main()
