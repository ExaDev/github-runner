"""Tests for the github_runner_arc role's profile expansion, sizing (uniform and measured) and image-reference filters."""

from __future__ import annotations

import importlib.util
import unittest
from pathlib import Path
from typing import Any

PLUGIN = Path(__file__).resolve().parents[2] / "plugins" / "filter" / "arc.py"
_spec = importlib.util.spec_from_file_location("arc_filters", PLUGIN)
assert _spec is not None and _spec.loader is not None
arc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(arc)


def org(name: str = "Example", profiles: list[dict[str, Any]] | None = None, **extra: Any) -> dict[str, Any]:
    """Return a minimal valid org entry."""
    return {"name": name, "app_id": 1, "image": "ghcr.io/example/runner:latest", "scale_set_profiles": profiles if profiles is not None else [{"suffix": "", "max_runners": 2}], **extra}


SIZING = {
    "node_allocatable_cpu": 8,
    "node_allocatable_memory_gib": 16,
    "node_count": 3,
    "pod_cpu_request": 1,
    "pod_memory_request_gib": 2,
}


class ProfilesTest(unittest.TestCase):
    def test_derives_names_from_the_org_and_suffix(self) -> None:
        result = arc.arc_profiles([org(profiles=[{"suffix": "", "max_runners": 1}, {"suffix": "-builder", "values_file": "b.yaml", "runs_on_label": "image-builder", "node_selector": {"kubernetes.io/hostname": "n1"}}])])
        self.assertEqual(result["errors"], [])
        default, builder = result["profiles"]
        self.assertEqual((default["namespace"], default["release"], default["target"], default["app_secret"], default["scale_set_labels"]), ("arc-runners-example", "example-runners", "arc-runners-example/example-runners", "example-github-app", ["example-runners"]))
        self.assertEqual((builder["namespace"], builder["release"], builder["target"], builder["scale_set_labels"]), ("arc-runners-example-builder", "example-runners-builder", "arc-runners-example-builder/example-runners-builder", ["image-builder"]))
        self.assertEqual(builder["node_selector"], {"kubernetes.io/hostname": "n1"})
        self.assertEqual(default["node_selector"], {})
        self.assertEqual(result["autoscaled"], [])

    def test_a_missing_suffix_means_the_unsuffixed_profile(self) -> None:
        result = arc.arc_profiles([org(profiles=[{"values_file": "v.yaml"}])])
        self.assertEqual(result["profiles"][0]["release"], "example-runners")

    def test_the_same_org_twice_is_an_error_even_in_a_different_case(self) -> None:
        result = arc.arc_profiles([org("Example"), org("example")])
        self.assertEqual(len(result["errors"]), 1)
        self.assertIn("configured more than once", result["errors"][0])

    def test_two_profiles_sharing_a_namespace_is_an_error(self) -> None:
        result = arc.arc_profiles([org(profiles=[{"suffix": "-a"}, {"suffix": "-a"}])])
        self.assertTrue(any("both map to namespace" in message for message in result["errors"]))

    def test_names_can_be_overridden_for_an_existing_install(self) -> None:
        result = arc.arc_profiles([org("Other-Org", [{"namespace": "arc-runners", "release_name": "ci-runners", "scale_set_labels": [], "values_file": "v.yaml"}], app_secret_name="ci-runners-github-app")])
        self.assertEqual(result["errors"], [])
        profile = result["profiles"][0]
        self.assertEqual((profile["namespace"], profile["release"], profile["app_secret"], profile["scale_set_labels"]), ("arc-runners", "ci-runners", "ci-runners-github-app", []))

    def test_the_app_secret_name_applies_to_every_profile_of_its_org(self) -> None:
        result = arc.arc_profiles([org(profiles=[{"max_runners": 1}, {"suffix": "-b", "max_runners": 1}], app_secret_name="shared-app")])
        self.assertEqual([profile["app_secret"] for profile in result["profiles"]], ["shared-app", "shared-app"])

    def test_scale_set_labels_can_carry_several_labels(self) -> None:
        result = arc.arc_profiles([org(profiles=[{"max_runners": 1, "scale_set_labels": ["a", "b"]}])])
        self.assertEqual(result["errors"], [])
        self.assertEqual(result["profiles"][0]["scale_set_labels"], ["a", "b"])

    def test_invalid_name_overrides_are_errors(self) -> None:
        cases = [
            ({"max_runners": 1, "runs_on_label": "a", "scale_set_labels": ["b"]}, {}, "Example scale_set_profiles[0]: set runs_on_label or scale_set_labels, not both"),
            ({"max_runners": 1, "scale_set_labels": "a"}, {}, "Example scale_set_profiles[0].scale_set_labels must be a list of non-empty strings (empty sets no scaleSetLabels)"),
            ({"max_runners": 1, "scale_set_labels": [""]}, {}, "Example scale_set_profiles[0].scale_set_labels must be a list of non-empty strings (empty sets no scaleSetLabels)"),
            ({"max_runners": 1, "namespace": ""}, {}, "Example scale_set_profiles[0].namespace must be a non-empty string when set"),
            ({"max_runners": 1, "release_name": 5}, {}, "Example scale_set_profiles[0].release_name must be a non-empty string when set"),
            ({"max_runners": 1}, {"app_secret_name": ""}, "Example.app_secret_name must be a non-empty string when set"),
        ]
        for profile, extra, expected in cases:
            with self.subTest(expected=expected):
                self.assertIn(expected, arc.arc_profiles([org(profiles=[profile], **extra)])["errors"])

    def test_an_overridden_name_must_still_be_a_valid_kubernetes_name(self) -> None:
        result = arc.arc_profiles([org(profiles=[{"max_runners": 1, "namespace": "Not_Valid"}])])
        self.assertTrue(any("the derived namespace 'Not_Valid' is not a valid Kubernetes name" in message for message in result["errors"]))

    def test_two_profiles_of_an_org_sharing_a_release_name_is_an_error(self) -> None:
        result = arc.arc_profiles([org(profiles=[{"max_runners": 1, "release_name": "ci"}, {"suffix": "-b", "max_runners": 1, "release_name": "ci"}])])
        self.assertTrue(any("both use release name 'ci'" in message for message in result["errors"]), result["errors"])
        other_orgs = arc.arc_profiles([org("A", [{"max_runners": 1, "release_name": "ci"}]), org("B", [{"max_runners": 1, "release_name": "ci", "namespace": "b-ci"}])])
        self.assertEqual(other_orgs["errors"], [])

    def test_one_autoscaled_profile_is_returned(self) -> None:
        result = arc.arc_profiles([org(profiles=[{"suffix": "", "autoscale": True, "max_runners": 1}, {"suffix": "-b", "max_runners": 1}])])
        self.assertEqual(result["errors"], [])
        self.assertEqual([profile["release"] for profile in result["autoscaled"]], ["example-runners"])

    def test_more_than_one_autoscaled_profile_across_orgs_is_pooled_not_an_error(self) -> None:
        result = arc.arc_profiles([org("A", [{"autoscale": True, "max_runners": 1}]), org("B", [{"autoscale": "yes", "max_runners": 1}])])
        self.assertEqual(result["errors"], [])
        self.assertEqual({profile["label"] for profile in result["autoscaled"]}, {"A", "B"})

    def test_more_than_one_autoscaled_profile_setting_sizing_is_an_error(self) -> None:
        result = arc.arc_profiles([org("A", [{"autoscale": True, "sizing": SIZING, "values_file": "v.yaml"}]), org("B", [{"autoscale": True, "sizing": SIZING, "values_file": "v.yaml"}])])
        self.assertTrue(any("At most one autoscaled scale-set profile may set sizing" in message for message in result["errors"]), result["errors"])

    def test_one_autoscaled_profile_may_set_sizing_alongside_a_pooled_static_one(self) -> None:
        result = arc.arc_profiles([org("A", [{"autoscale": True, "sizing": SIZING, "values_file": "v.yaml"}]), org("B", [{"autoscale": True, "max_runners": 1}])])
        self.assertEqual(result["errors"], [])

    def test_invalid_autoscale_value_is_an_error(self) -> None:
        result = arc.arc_profiles([org(profiles=[{"autoscale": "sometimes"}])])
        self.assertTrue(any("autoscale must be a boolean" in message for message in result["errors"]))

    def test_missing_required_org_fields_are_errors(self) -> None:
        result = arc.arc_profiles([{"name": "X", "scale_set_profiles": [{}]}, {"app_id": 1}, {"name": "Y", "app_id": 1, "image": "i", "scale_set_profiles": []}])
        self.assertIn("X: app_id is required when the role writes the App Secret (github_runner_arc_manage_secrets); with an existing App Secret it is read from that Secret's github_app_id", result["errors"])
        self.assertIn("X: image is required", result["errors"])
        self.assertIn("github_runner_arc_orgs[1] has no name", result["errors"])
        self.assertIn("Y: scale_set_profiles must be a non-empty list", result["errors"])

    def test_app_id_is_optional_when_the_role_does_not_write_the_app_secret(self) -> None:
        without = {"name": "Example", "image": "ghcr.io/example/runner:1", "scale_set_profiles": [{"max_runners": 1}]}
        self.assertEqual(arc.arc_profiles([without], require_app_id=False)["errors"], [])
        self.assertEqual(arc.arc_profiles([without])["errors"], ["Example: app_id is required when the role writes the App Secret (github_runner_arc_manage_secrets); with an existing App Secret it is read from that Secret's github_app_id"])
        self.assertIn("Example: image is required", arc.arc_profiles([{**without, "image": ""}], require_app_id=False)["errors"])

    def test_a_private_key_and_a_1password_reference_together_are_an_error(self) -> None:
        both = dict(org(), private_key="pem", private_key_op_reference="op://v/i/f")
        self.assertIn("Example: set private_key or private_key_op_reference, not both (the 1Password adapter fills private_key from the reference)", arc.arc_profiles([both])["errors"])
        self.assertEqual(arc.arc_profiles([dict(org(), private_key="pem")])["errors"], [])
        self.assertEqual(arc.arc_profiles([dict(org(), private_key_op_reference="op://v/i/f")])["errors"], [])

    def test_an_invalid_kubernetes_name_is_an_error(self) -> None:
        result = arc.arc_profiles([org(profiles=[{"suffix": "_bad"}])])
        self.assertTrue(any("not a valid Kubernetes name" in message for message in result["errors"]))

    def test_sizing_is_evaluated_per_profile_and_its_errors_reported(self) -> None:
        good = arc.arc_profiles([org(profiles=[{"sizing": SIZING}])])
        self.assertEqual(good["errors"], [])
        self.assertEqual(good["profiles"][0]["sizing"]["max_runners"], 24)
        bad = arc.arc_profiles([org(profiles=[{"sizing": {"node_count": 1}}])])
        self.assertTrue(any("sizing.node_allocatable_cpu is required" in message for message in bad["errors"]))

    def test_a_non_list_is_an_error(self) -> None:
        self.assertEqual(arc.arc_profiles("nope")["errors"], ["github_runner_arc_orgs must be a list"])

    def test_the_role_values_template_needs_a_static_max_runners(self) -> None:
        self.assertEqual(arc.arc_profiles([org(profiles=[{"max_runners": 1}, {"suffix": "-s", "sizing": SIZING}, {"suffix": "-v", "values_file": "v.yaml"}])])["errors"], [])
        missing = arc.arc_profiles([org(profiles=[{}])])["errors"]
        self.assertEqual(missing, ["Example scale_set_profiles[0]: a profile with no values_file needs max_runners or sizing"])
        autoscaled = arc.arc_profiles([org(profiles=[{"autoscale": True, "sizing": SIZING}])])["errors"]
        self.assertEqual(autoscaled, ["Example scale_set_profiles[0]: a profile with no values_file needs max_runners"])

    def test_an_explicit_max_runners_takes_precedence_over_sizing(self) -> None:
        profiles = arc.arc_profiles([org(profiles=[{"max_runners": 5, "sizing": SIZING}, {"suffix": "-s", "sizing": SIZING}, {"suffix": "-v", "values_file": "v.yaml"}, {"suffix": "-a", "autoscale": True, "values_file": "v.yaml", "sizing": SIZING}])])["profiles"]
        self.assertEqual([profile["max_runners"] for profile in profiles], [5, 24, None, None])

    def test_an_explicit_max_runners_applies_with_a_values_file_and_on_the_autoscaled_profile(self) -> None:
        profiles = arc.arc_profiles([org(profiles=[{"values_file": "v.yaml", "max_runners": 7}, {"suffix": "-a", "autoscale": True, "values_file": "v.yaml", "max_runners": 2, "sizing": SIZING}])])["profiles"]
        self.assertEqual([profile["max_runners"] for profile in profiles], [7, 2])

    def test_an_invalid_max_runners_is_an_error(self) -> None:
        for value in (-1, 1.5, "many", True):
            with self.subTest(value=value):
                result = arc.arc_profiles([org(profiles=[{"values_file": "v.yaml", "max_runners": value}])])
                self.assertTrue(any("max_runners must be a whole number of at least 0" in message for message in result["errors"]), result["errors"])
                self.assertIsNone(result["profiles"][0]["max_runners"])

    def test_settings_carries_the_profile_keys(self) -> None:
        profile = {"suffix": "", "max_runners": 4, "container_mode": "dind"}
        self.assertEqual(arc.arc_profiles([org(profiles=[profile])])["profiles"][0]["settings"], profile)


class ClusterProfilesTest(unittest.TestCase):
    # One org whose scale sets are split across two clusters: the default set on node-a, the builder set on node-b.
    SPLIT = {"node-a": [org(profiles=[{"max_runners": 1}])], "node-b": [org(profiles=[{"suffix": "-builder", "max_runners": 1}])]}

    def test_an_org_may_be_installed_into_two_clusters(self) -> None:
        result = arc.arc_cluster_profiles(self.SPLIT, ["node-a"])
        self.assertEqual(result["errors"], [])
        self.assertEqual([profile["release"] for profile in result["profiles"]], ["example-runners"])

    def test_only_the_clusters_own_hosts_are_expanded(self) -> None:
        result = arc.arc_cluster_profiles(self.SPLIT, ["node-b"])
        self.assertEqual(result["errors"], [])
        self.assertEqual([profile["release"] for profile in result["profiles"]], ["example-runners-builder"])

    def test_an_org_on_two_hosts_of_one_cluster_names_both_hosts(self) -> None:
        result = arc.arc_cluster_profiles(self.SPLIT, ["node-a", "node-b"])
        self.assertEqual(result["errors"], ["'Example' is configured more than once in github_runner_arc_orgs for one cluster, on node-a (as 'Example') and on node-b. Each scope's Helm releases in a cluster must be installed from one host; move its scale_set_profiles onto one of them."])

    def test_an_unknown_cluster_counts_every_host_as_one(self) -> None:
        result = arc.arc_cluster_profiles(self.SPLIT)
        self.assertEqual(len(result["errors"]), 1)
        self.assertIn("for one cluster, on node-a (as 'Example') and on node-b", result["errors"][0])

    def test_the_same_org_twice_on_one_host_is_still_an_error(self) -> None:
        result = arc.arc_cluster_profiles({"node-a": [org("Example"), org("example")]}, ["node-a"])
        self.assertEqual(len(result["errors"]), 1)
        self.assertIn("configured more than once in github_runner_arc_orgs (also as 'Example')", result["errors"][0])

    def test_one_scale_set_registered_from_two_clusters_is_an_error(self) -> None:
        result = arc.arc_cluster_profiles({"node-a": [org(profiles=[{"max_runners": 1}])], "node-b": [org("example", [{"namespace": "elsewhere", "max_runners": 1}])]}, ["node-a"])
        self.assertEqual(result["errors"], ["Example on node-a and example on node-b, which installs into another cluster, both register scale set 'example-runners' in 'example'. GitHub gives a scale set name to one controller at a time; uninstall it from one cluster before installing it in the other, or give one of them a different suffix or release_name."])

    def test_another_orgs_scale_set_of_the_same_name_is_not_a_conflict(self) -> None:
        result = arc.arc_cluster_profiles({"node-a": [org(profiles=[{"release_name": "ci", "max_runners": 1}])], "node-b": [org("Other", [{"release_name": "ci", "max_runners": 1}])]}, ["node-a"])
        self.assertEqual(result["errors"], [])

    def test_another_clusters_invalid_orgs_are_left_to_its_own_check(self) -> None:
        result = arc.arc_cluster_profiles({"node-a": [org()], "node-b": [org("Other", []), {"name": "Broken"}]}, ["node-a"])
        self.assertEqual(result["errors"], [])

    def test_the_clusters_checks_span_its_hosts(self) -> None:
        result = arc.arc_cluster_profiles({"node-a": [org(profiles=[{"namespace": "shared", "max_runners": 1}])], "node-b": [org("Other", [{"namespace": "shared", "max_runners": 1}])]}, ["node-a", "node-b"])
        self.assertEqual(len(result["errors"]), 1)
        self.assertIn("both map to namespace 'shared'", result["errors"][0])

    def test_a_hosts_orgs_must_be_a_list(self) -> None:
        result = arc.arc_cluster_profiles({"node-a": "Example"}, ["node-a"])
        self.assertEqual(result["errors"], ["node-a: github_runner_arc_orgs must be a list"])


class RepositoryScopeTest(unittest.TestCase):
    def test_an_entry_without_repository_registers_in_the_organisation(self) -> None:
        profile = arc.arc_profiles([org("Example")])["profiles"][0]
        self.assertEqual((profile["scope"], profile["repository"], profile["config_url"], profile["label"]), ("Example", "", "https://github.com/Example", "Example"))

    def test_an_entry_with_repository_registers_in_that_repository(self) -> None:
        result = arc.arc_profiles([org("example-user", [{"max_runners": 1}, {"suffix": "-big", "max_runners": 1}], repository="example-repo")])
        self.assertEqual(result["errors"], [])
        default, big = result["profiles"]
        self.assertEqual((default["org_name"], default["repository"], default["scope"], default["config_url"]), ("example-user", "example-repo", "example-user/example-repo", "https://github.com/example-user/example-repo"))
        self.assertEqual((default["namespace"], default["release"], default["app_secret"], default["scale_set_labels"], default["label"]), ("arc-runners-example-user--example-repo", "example-user--example-repo-runners", "example-user--example-repo-github-app", ["example-user--example-repo-runners"], "example-user/example-repo"))
        self.assertEqual((big["namespace"], big["release"], big["label"]), ("arc-runners-example-user--example-repo-big", "example-user--example-repo-runners-big", "example-user/example-repo-big"))

    def test_an_organisation_and_its_repositories_derive_distinct_names(self) -> None:
        result = arc.arc_profiles([org("example-org"), org("example-org", repository="first"), org("example-org", repository="second")])
        self.assertEqual(result["errors"], [])
        for key in ("namespace", "release", "app_secret", "target", "scope", "config_url"):
            values = [profile[key] for profile in result["profiles"]]
            self.assertEqual(len(set(values)), 3, f"{key}: {values}")

    def test_a_repository_named_like_an_organisation_suffix_does_not_collide(self) -> None:
        # The organisation's suffixed profile and the repository's default profile would both be example-org-builder without the separator.
        result = arc.arc_profiles([org("example-org", [{"suffix": "-builder", "max_runners": 1}]), org("example-org", repository="builder")])
        self.assertEqual(result["errors"], [])
        self.assertNotEqual(result["profiles"][0]["namespace"], result["profiles"][1]["namespace"])
        self.assertNotEqual(result["profiles"][0]["release"], result["profiles"][1]["release"])

    def test_the_same_repository_twice_is_an_error_even_in_a_different_case(self) -> None:
        result = arc.arc_profiles([org("example-user", repository="example-repo"), org("Example-User", repository="Example-Repo")])
        self.assertEqual(result["errors"], ["'Example-User/Example-Repo' is configured more than once in github_runner_arc_orgs (also as 'example-user/example-repo'). Each scope's Helm releases in a cluster must be installed from one entry on one host; remove the duplicate."])

    def test_repository_characters_no_dns_label_allows_become_hyphens(self) -> None:
        profile = arc.arc_profiles([org("example-user", repository="Example.Repo_2")])["profiles"][0]
        self.assertEqual((profile["namespace"], profile["release"], profile["config_url"]), ("arc-runners-example-user--example-repo-2", "example-user--example-repo-2-runners", "https://github.com/example-user/Example.Repo_2"))

    def test_repositories_that_derive_the_same_names_are_refused(self) -> None:
        result = arc.arc_profiles([org("example-user", repository="example.repo"), org("example-user", repository="example_repo")])
        self.assertTrue(any("both map to namespace 'arc-runners-example-user--example-repo'" in message for message in result["errors"]), result["errors"])

    def test_a_repository_must_be_a_bare_repository_name(self) -> None:
        for repository in ("", "example-user/example-repo", 5):
            with self.subTest(repository=repository):
                result = arc.arc_profiles([org("example-user", repository=repository)])
                self.assertEqual(result["errors"], ["github_runner_arc_orgs[0].repository must be a repository name without its owner (no '/') when set"])
                self.assertEqual(result["profiles"], [])

    def test_a_release_name_longer_than_helm_accepts_is_refused(self) -> None:
        # The DNS label limit would accept this release name; Helm's does not.
        repository = "r" * 35
        result = arc.arc_profiles([org("example-user", repository=repository)])
        release = f"example-user--{repository}-runners"
        self.assertGreater(len(release), 53)
        self.assertLessEqual(len(release), 63)
        self.assertEqual(result["errors"], [f"example-user/{repository} scale_set_profiles[0]: the derived release name '{release}' is not a valid Kubernetes name (lower-case letters, digits and '-', at most 53 characters)"])

    def test_a_release_name_of_helms_maximum_is_accepted(self) -> None:
        result = arc.arc_profiles([org("example-user", [{"release_name": "r" * 53, "max_runners": 1}], repository="example-repo")])
        self.assertEqual(result["errors"], [])

    def test_a_name_holding_a_repository_is_refused(self) -> None:
        result = arc.arc_profiles([org("example-user/example-repo")])
        self.assertEqual(result["errors"], ["github_runner_arc_orgs[0].name must be an account login, without '/'; set repository for a repository's runners"])

    def test_the_default_app_secret_name_follows_the_scope(self) -> None:
        self.assertEqual(arc.arc_default_app_secret(org("Example")), "example-github-app")
        self.assertEqual(arc.arc_default_app_secret(org("example-user", repository="Example.Repo")), "example-user--example-repo-github-app")

    def test_an_unset_or_null_repository_is_the_organisation_scope(self) -> None:
        self.assertEqual(arc.arc_scope(org("Example")), "Example")
        self.assertEqual(arc.arc_scope(org("Example", repository=None)), "Example")
        self.assertEqual(arc.arc_scope(org("example-user", repository="example-repo")), "example-user/example-repo")

    def test_a_release_name_may_repeat_across_scopes_of_one_login(self) -> None:
        result = arc.arc_profiles([org("example-org", [{"release_name": "ci", "namespace": "ci-org", "max_runners": 1}]), org("example-org", [{"release_name": "ci", "namespace": "ci-repo", "max_runners": 1}], repository="example-repo")])
        self.assertEqual(result["errors"], [])

    def test_the_same_repository_on_two_hosts_of_one_cluster_is_an_error(self) -> None:
        result = arc.arc_cluster_profiles({"node-a": [org("example-user", repository="example-repo")], "node-b": [org("example-user", [{"suffix": "-big", "max_runners": 1}], repository="example-repo")]}, ["node-a", "node-b"])
        self.assertEqual(result["errors"], ["'example-user/example-repo' is configured more than once in github_runner_arc_orgs for one cluster, on node-a (as 'example-user/example-repo') and on node-b. Each scope's Helm releases in a cluster must be installed from one host; move its scale_set_profiles onto one of them."])

    def test_an_organisation_and_its_repository_may_be_installed_from_two_hosts(self) -> None:
        result = arc.arc_cluster_profiles({"node-a": [org("example-org")], "node-b": [org("example-org", repository="example-repo")]}, ["node-a", "node-b"])
        self.assertEqual(result["errors"], [])

    def test_one_repository_scale_set_registered_from_two_clusters_is_an_error(self) -> None:
        result = arc.arc_cluster_profiles({"node-a": [org("example-user", repository="example-repo")], "node-b": [org("example-user", [{"namespace": "elsewhere", "max_runners": 1}], repository="example-repo")]}, ["node-a"])
        self.assertEqual(len(result["errors"]), 1)
        self.assertIn("both register scale set 'example-user--example-repo-runners' in 'example-user/example-repo'", result["errors"][0])

    def test_an_organisation_scale_set_and_a_repository_scale_set_of_one_name_do_not_conflict_across_clusters(self) -> None:
        result = arc.arc_cluster_profiles({"node-a": [org("example-org", [{"release_name": "ci", "max_runners": 1}])], "node-b": [org("example-org", [{"release_name": "ci", "max_runners": 1}], repository="example-repo")]}, ["node-a"])
        self.assertEqual(result["errors"], [])


class MaxRunnersTest(unittest.TestCase):
    def test_the_tighter_resource_bounds_pods_per_node(self) -> None:
        # CPU allows 8 / 1 = 8 per node; memory allows 16 / 3 = 5, so memory is the bound.
        result = arc.arc_max_runners({**SIZING, "pod_memory_request_gib": 3})
        self.assertEqual((result["per_node_by_cpu"], result["per_node_by_memory"], result["per_node"]), (8, 5, 5))
        self.assertEqual((result["theoretical"], result["max_runners"]), (15, 15))

    def test_baseline_sidecar_and_margin_all_reduce_the_result(self) -> None:
        result = arc.arc_max_runners({**SIZING, "baseline_cpu_fraction": 0.1, "baseline_memory_fraction": 0.25, "sidecar_cpu_request": 0.25, "sidecar_memory_request_gib": 0.5, "safety_margin": 0.8})
        # CPU: 8 * 0.9 = 7.2 / 1.25 = 5.76 -> 5. Memory: 16 * 0.75 = 12 / 2.5 = 4.8 -> 4. 4 per node * 3 nodes = 12, * 0.8 = 9.6 -> 9.
        self.assertEqual(result["errors"], [])
        self.assertEqual((result["per_node"], result["theoretical"], result["max_runners"]), (4, 12, 9))
        self.assertAlmostEqual(result["usable_cpu"], 7.2)

    def test_floors_are_exact_for_decimal_inputs(self) -> None:
        # 0.3 / 0.1 is 2.9999999999999996 in binary floating point; the filter must still fit 3 pods.
        result = arc.arc_max_runners({"node_allocatable_cpu": 0.3, "node_allocatable_memory_gib": 10, "node_count": 1, "pod_cpu_request": 0.1, "pod_memory_request_gib": 1})
        self.assertEqual(result["per_node_by_cpu"], 3)

    def test_a_pod_larger_than_a_node_gives_zero(self) -> None:
        self.assertEqual(arc.arc_max_runners({**SIZING, "pod_memory_request_gib": 32})["max_runners"], 0)

    def test_invalid_inputs_are_reported_without_a_result(self) -> None:
        cases = [
            ({**SIZING, "node_count": 0}, "sizing.node_count must be at least 1"),
            ({**SIZING, "node_count": 1.5}, "sizing.node_count must be a whole number"),
            ({**SIZING, "pod_cpu_request": 0}, "sizing.pod_cpu_request must be greater than 0"),
            ({**SIZING, "safety_margin": 1.2}, "sizing.safety_margin must be at most 1"),
            ({**SIZING, "safety_margin": 0}, "sizing.safety_margin must be greater than 0"),
            ({**SIZING, "baseline_memory_fraction": 1}, "sizing.baseline_memory_fraction must be less than 1"),
            ({**SIZING, "pod_cpu_request": "two"}, "sizing.pod_cpu_request must be a number"),
            ({**SIZING, "pod_cpu_request": True}, "sizing.pod_cpu_request must be a number"),
            ({**SIZING, "extra": 1}, "sizing has an unknown key 'extra'"),
        ]
        for sizing, expected in cases:
            with self.subTest(expected=expected):
                result = arc.arc_max_runners(sizing)
                self.assertIsNone(result["max_runners"])
                self.assertTrue(any(message.startswith(expected) for message in result["errors"]), result["errors"])

    def test_a_non_mapping_is_an_error(self) -> None:
        self.assertEqual(arc.arc_max_runners([1])["errors"], ["sizing must be a mapping"])


MEASURED = {"measured": True, "pod_cpu_request": 1, "pod_memory_request_gib": 2}


def node(name: str, cpu: str = "4", memory: str = "8Gi", labels: dict[str, str] | None = None, **spec: Any) -> dict[str, Any]:
    """Return a Node object as kubernetes.core.k8s_info returns it."""
    return {"metadata": {"name": name, "labels": labels or {}}, "spec": spec, "status": {"allocatable": {"cpu": cpu, "memory": memory}}}


def pod(node_name: str, cpu: str = "0", memory: str = "0", namespace: str = "default", phase: str = "Running", **spec: Any) -> dict[str, Any]:
    """Return a Pod object with one container requesting cpu and memory."""
    return {
        "metadata": {"name": f"p-{node_name}", "namespace": namespace},
        "spec": {"nodeName": node_name, "containers": [{"name": "c", "resources": {"requests": {"cpu": cpu, "memory": memory}}}], **spec},
        "status": {"phase": phase},
    }


class QuantityTest(unittest.TestCase):
    def test_parses_kubernetes_quantities(self) -> None:
        cases = {"3500m": "3.5", "4": "4", "0.5": "0.5", "1500u": "0.0015", "128Mi": str(128 * 1024**2), "2Gi": str(2 * 1024**3), "1G": "1000000000", "2e3": "2000", "1E": str(10**18), "12Ki": "12288"}
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(arc.arc_quantity(text), arc.Decimal(expected))

    def test_rejects_what_is_not_a_quantity(self) -> None:
        for text in ("", "Mi", "1 Gi", "1Xi", "-"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                arc.arc_quantity(text)


class MeasuredMaxRunnersTest(unittest.TestCase):
    def test_measured_sizing_checks_only_the_pod_reserve_and_margin(self) -> None:
        result = arc.arc_max_runners({**MEASURED, "reserve_cpu": 0.5, "reserve_memory_gib": 1, "safety_margin": 0.5})
        self.assertEqual(result["errors"], [])
        self.assertTrue(result["measured"])
        self.assertIsNone(result["max_runners"])
        self.assertEqual((result["pod_cpu"], result["reserve_cpu"], result["reserve_memory_gib"]), (1.0, 0.5, 1.0))
        uniform = arc.arc_max_runners({**MEASURED, "node_count": 3})
        self.assertIn("sizing has an unknown key 'node_count' (measured sizing reads the nodes from the cluster)", uniform["errors"])
        self.assertIn("sizing.measured must be a boolean (got 'sometimes')", arc.arc_max_runners({**SIZING, "measured": "sometimes"})["errors"])
        self.assertEqual(arc.arc_max_runners({**SIZING, "measured": False})["max_runners"], 24)

    def test_a_measured_profile_has_no_static_max_runners(self) -> None:
        result = arc.arc_profiles([org(profiles=[{"sizing": MEASURED}, {"suffix": "-m", "max_runners": 3, "sizing": MEASURED}])])
        self.assertEqual(result["errors"], [])
        self.assertEqual([profile["max_runners"] for profile in result["profiles"]], [None, 3])
        self.assertTrue(result["profiles"][0]["sizing"]["measured"])

    def test_sums_what_fits_on_each_node_after_its_requests(self) -> None:
        nodes = [node("small", "4", "8Gi"), node("big", "16", "32Gi")]
        pods = [pod("small", "1500m", "3Gi"), pod("big", "2", "4Gi"), pod("big", "500m", "1Gi")]
        result = arc.arc_measured_max_runners(MEASURED, nodes, pods)
        self.assertEqual(result["errors"], [])
        # big: CPU (16 - 2.5) / 1 = 13, memory (32 - 5) / 2 = 13.5 -> 13. small: CPU 2.5 -> 2, memory 5 / 2 -> 2.
        self.assertEqual([(entry["name"], entry["by_cpu"], entry["by_memory"], entry["runners"]) for entry in result["nodes"]], [("big", 13, 13, 13), ("small", 2, 2, 2)])
        self.assertEqual((result["theoretical"], result["max_runners"]), (15, 15))
        self.assertEqual(result["nodes"][1]["requested_memory_gib"], 3.0)

    def test_reserve_sidecar_and_margin_all_reduce_the_result(self) -> None:
        sizing = {**MEASURED, "sidecar_cpu_request": 0.5, "sidecar_memory_request_gib": 1, "reserve_cpu": 1, "reserve_memory_gib": 2, "safety_margin": 0.75}
        # CPU (8 - 1) / 1.5 = 4.67 -> 4; memory (16 - 2) / 3 = 4.67 -> 4; two nodes = 8; * 0.75 = 6.
        result = arc.arc_measured_max_runners(sizing, [node("a", "8", "16Gi"), node("b", "8", "16Gi")], [])
        self.assertEqual((result["theoretical"], result["max_runners"]), (8, 6))

    def test_the_tighter_resource_bounds_each_node(self) -> None:
        result = arc.arc_measured_max_runners(MEASURED, [node("a", "10", "4Gi")], [])
        self.assertEqual((result["nodes"][0]["by_cpu"], result["nodes"][0]["by_memory"], result["max_runners"]), (10, 2, 2))

    def test_a_node_already_over_committed_contributes_nothing(self) -> None:
        result = arc.arc_measured_max_runners(MEASURED, [node("full", "2", "4Gi"), node("free", "2", "4Gi")], [pod("full", "3", "1Gi")])
        self.assertEqual([entry["runners"] for entry in result["nodes"]], [2, 0])
        self.assertEqual(result["max_runners"], 2)

    def test_only_nodes_runner_pods_can_use_count(self) -> None:
        nodes = [
            node("labelled", labels={"ci": "true"}),
            node("unlabelled"),
            node("tainted", labels={"ci": "true"}, taints=[{"key": "node-role.kubernetes.io/control-plane", "effect": "NoSchedule"}]),
            node("preferring", labels={"ci": "true"}, taints=[{"key": "spot", "effect": "PreferNoSchedule"}]),
        ]
        result = arc.arc_measured_max_runners(MEASURED, nodes, [], {"ci": "true"})
        self.assertEqual([entry["name"] for entry in result["nodes"]], ["labelled", "preferring"])
        self.assertEqual(result["skipped_nodes"], [
            {"name": "tainted", "reason": "has the taint node-role.kubernetes.io/control-plane:NoSchedule"},
            {"name": "unlabelled", "reason": "does not have the label ci=true"},
        ])

    def test_a_node_in_a_passing_condition_still_counts(self) -> None:
        # The ceiling lasts until the next run, so a node that is briefly unreachable or cordoned for maintenance is sized as it will be when it is back.
        nodes = [
            node("unreachable", taints=[{"key": "node.kubernetes.io/unreachable", "effect": "NoSchedule"}, {"key": "node.kubernetes.io/unreachable", "effect": "NoExecute"}]),
            node("cordoned", unschedulable=True, taints=[{"key": "node.kubernetes.io/unschedulable", "effect": "NoSchedule"}]),
            node("voting", taints=[{"key": "github-runner.exadev.com/vote-only", "value": "fleet-role", "effect": "NoSchedule"}]),
        ]
        result = arc.arc_measured_max_runners(MEASURED, nodes, [])
        self.assertEqual(result["skipped_nodes"], [])
        self.assertEqual({entry["name"]: entry["condition"] for entry in result["nodes"]}, {
            "cordoned": "is cordoned, has the taint node.kubernetes.io/unschedulable:NoSchedule",
            "unreachable": "has the taint node.kubernetes.io/unreachable:NoSchedule, has the taint node.kubernetes.io/unreachable:NoExecute",
            "voting": "has the taint github-runner.exadev.com/vote-only:NoSchedule",
        })
        self.assertEqual(result["max_runners"], 12)

    def test_runner_pods_and_finished_pods_are_not_counted(self) -> None:
        pods = [pod("a", "2", "4Gi", namespace="arc-runners-example"), pod("a", "2", "4Gi", phase="Succeeded"), pod("a", "2", "4Gi", phase="Failed"), pod("a", "1", "2Gi")]
        result = arc.arc_measured_max_runners(MEASURED, [node("a", "4", "8Gi")], pods, excluded_namespaces=["arc-runners-example"])
        self.assertEqual((result["nodes"][0]["requested_cpu"], result["max_runners"]), (1.0, 3))

    def test_pod_requests_follow_the_schedulers_rules(self) -> None:
        # Apps and the restartable sidecar run together (1 + 0.5); the ordinary init container before the sidecar peaks at 2 alone; overhead adds 0.25.
        init = [{"name": "setup", "resources": {"requests": {"cpu": "2"}}}, {"name": "proxy", "restartPolicy": "Always", "resources": {"requests": {"cpu": "500m"}}}]
        heavy_init = pod("a", "1", initContainers=init, overhead={"cpu": "250m"})
        self.assertEqual(arc._pod_requests(heavy_init)[0], arc.Decimal("2.25"))
        # An ordinary init container after the sidecar runs beside it: 1.5 + 0.5 = 2 beats the apps' 1 + 0.5.
        late_init = pod("a", "1", initContainers=[init[1], {"name": "late", "resources": {"requests": {"cpu": "1500m"}}}])
        self.assertEqual(arc._pod_requests(late_init)[0], arc.Decimal("2"))
        self.assertEqual(arc._pod_requests({"spec": {"containers": [{"name": "c"}]}}), (arc.Decimal(0), arc.Decimal(0)))

    def test_no_eligible_node_is_an_error_not_zero_runners(self) -> None:
        result = arc.arc_measured_max_runners(MEASURED, [node("a")], [], {"ci": "true"})
        self.assertEqual(result["errors"], ["no node is eligible for runner pods with the labels ci=true"])
        self.assertIsNone(result["max_runners"])

    def test_invalid_input_is_reported(self) -> None:
        self.assertEqual(arc.arc_measured_max_runners(SIZING, [node("a")], [])["errors"], ["sizing is not measured (set measured: true)"])
        self.assertIn("sizing.pod_cpu_request is required", arc.arc_measured_max_runners({"measured": True, "pod_memory_request_gib": 1}, [node("a")], [])["errors"])
        bad = arc.arc_measured_max_runners(MEASURED, [node("a", cpu="lots")], [])
        self.assertEqual(bad["errors"], ["node a: not a Kubernetes quantity: 'lots'"])

    def test_a_nodes_pod_capacity_bounds_its_runners_below_what_cpu_and_memory_would_hold(self) -> None:
        capped = node("capped", "16", "64Gi")
        capped["status"]["allocatable"]["pods"] = "2"
        result = arc.arc_measured_max_runners(MEASURED, [capped, node("free", "4", "8Gi")], [])
        by_name = {entry["name"]: entry for entry in result["nodes"]}
        self.assertEqual((by_name["capped"]["by_cpu"], by_name["capped"]["by_pods"], by_name["capped"]["runners"]), (16, 2, 2))
        self.assertIsNone(by_name["free"]["by_pods"])
        self.assertEqual(by_name["free"]["runners"], 4)

    def test_pods_that_are_not_runners_use_up_a_nodes_pod_capacity(self) -> None:
        capped = node("capped", "16", "64Gi")
        capped["status"]["allocatable"]["pods"] = "3"
        pods = [pod("capped", "10m", "10Mi", namespace="kube-system"), pod("capped", "1", "1Gi", namespace="arc-runners")]
        result = arc.arc_measured_max_runners(MEASURED, [capped], pods, None, ["arc-runners"])
        # Three slots, one held by the kube-system pod; the runner pod is left out, so running jobs never lower the ceiling.
        self.assertEqual(result["nodes"][0]["by_pods"], 2)

    def test_the_safety_margin_is_not_applied_to_runners_a_pod_capacity_bounds(self) -> None:
        sizing = {**MEASURED, "safety_margin": 0.5}
        capped = node("capped", "16", "64Gi")
        capped["status"]["allocatable"]["pods"] = "2"
        result = arc.arc_measured_max_runners(sizing, [capped, node("free", "4", "8Gi")], [])
        # capped holds 2 because of its pod capacity, counted in full; free holds 4 by cpu and memory, halved by the margin.
        self.assertEqual((result["theoretical"], result["max_runners"]), (6, 2 + 2))

    def test_a_pod_capacity_above_what_cpu_and_memory_hold_leaves_the_margin_applied(self) -> None:
        sizing = {**MEASURED, "safety_margin": 0.5}
        roomy = node("roomy", "4", "8Gi")
        roomy["status"]["allocatable"]["pods"] = "110"
        result = arc.arc_measured_max_runners(sizing, [roomy], [])
        self.assertEqual((result["theoretical"], result["max_runners"]), (4, 2))

    def test_a_node_with_no_pod_slots_left_contributes_nothing(self) -> None:
        full = node("full", "16", "64Gi")
        full["status"]["allocatable"]["pods"] = "1"
        result = arc.arc_measured_max_runners(MEASURED, [full, node("other", "2", "4Gi")], [pod("full", "10m", "10Mi", namespace="kube-system")])
        self.assertEqual([entry["runners"] for entry in result["nodes"]], [0, 2])

    def test_a_node_whose_taint_the_profile_tolerates_counts_and_one_it_does_not_still_does_not(self) -> None:
        nodes = [
            node("home", labels={"ci": "true"}, taints=[{"key": "example.com/ci-runner-only", "value": "true", "effect": "NoSchedule"}]),
            node("other", labels={"ci": "true"}, taints=[{"key": "example.com/dedicated", "effect": "NoSchedule"}]),
            node("plain", labels={"ci": "true"}),
        ]
        tolerations = [{"key": "example.com/ci-runner-only", "operator": "Exists", "effect": "NoSchedule"}]
        without = arc.arc_measured_max_runners(MEASURED, nodes, [], {"ci": "true"})
        self.assertEqual([entry["name"] for entry in without["nodes"]], ["plain"])
        result = arc.arc_measured_max_runners(MEASURED, nodes, [], {"ci": "true"}, (), tolerations)
        self.assertEqual([entry["name"] for entry in result["nodes"]], ["home", "plain"])
        self.assertEqual([entry["name"] for entry in result["skipped_nodes"]], ["other"])

    def test_a_toleration_matches_a_taint_by_the_rules_of_a_kubernetes_toleration(self) -> None:
        taint = {"key": "k", "value": "v", "effect": "NoSchedule"}
        self.assertTrue(arc._tolerates([{"key": "k", "operator": "Exists"}], taint))
        self.assertTrue(arc._tolerates([{"key": "k", "value": "v"}], taint))
        self.assertTrue(arc._tolerates([{"operator": "Exists"}], taint))
        self.assertTrue(arc._tolerates([{"key": "k", "operator": "Exists", "effect": "NoSchedule"}], taint))
        self.assertFalse(arc._tolerates([{"key": "k", "value": "other"}], taint))
        self.assertFalse(arc._tolerates([{"key": "k", "operator": "Exists", "effect": "NoExecute"}], taint))
        self.assertFalse(arc._tolerates([{"key": "other", "operator": "Exists"}], taint))
        self.assertFalse(arc._tolerates([], taint))

BURST = {"node_label_key": "example.com/ci-burst", "tolerations": [{"key": "example.com/ci-burst", "operator": "Exists", "effect": "NoSchedule"}], "max_runners": 6}


class BurstTest(unittest.TestCase):
    def test_burst_runners_are_added_to_the_sized_ceiling(self) -> None:
        result = arc.arc_profiles([org(profiles=[{"sizing": SIZING, "burst": BURST}, {"suffix": "-m", "sizing": MEASURED, "burst": BURST}])])
        self.assertEqual(result["errors"], [])
        uniform, measured = result["profiles"]
        self.assertEqual((uniform["max_runners"], uniform["burst_runners"]), (24 + 6, 6))
        # A measured ceiling is known only at install time; the overlay adds burst_runners to it then.
        self.assertEqual((measured["max_runners"], measured["burst_runners"]), (None, 6))
        self.assertEqual(uniform["burst"], {"node_label_key": "example.com/ci-burst", "node_label_values": [], "tolerations": BURST["tolerations"], "max_runners": 6, "exclusive": False})

    def test_a_profile_without_burst_has_no_burst_runners(self) -> None:
        profile = arc.arc_profiles([org(profiles=[{"sizing": SIZING}])])["profiles"][0]
        self.assertEqual((profile["burst"], profile["burst_runners"], profile["max_runners"]), (None, 0, 24))

    def test_burst_needs_sizing_and_no_explicit_or_autoscaled_ceiling(self) -> None:
        for profile in ({"values_file": "v.yaml", "burst": BURST}, {"max_runners": 3, "sizing": SIZING, "burst": BURST}, {"autoscale": True, "values_file": "v.yaml", "sizing": SIZING, "burst": BURST}):
            with self.subTest(profile=profile):
                errors = arc.arc_profiles([org(profiles=[profile])])["errors"]
                self.assertIn("Example scale_set_profiles[0]: burst needs sizing, and no max_runners or autoscale, since its max_runners is added to the ceiling sizing derives", errors)

    def test_invalid_burst_settings_are_errors(self) -> None:
        cases = {
            "must be a mapping": "yes",
            "node_label_key must be a non-empty string": {**BURST, "node_label_key": ""},
            "node_label_values must be a list of non-empty strings": {**BURST, "node_label_values": "standard"},
            "tolerations must be a list of Kubernetes tolerations": {**BURST, "tolerations": ["NoSchedule"]},
            "tolerations[0] has an unknown key 'efect'": {**BURST, "tolerations": [{"key": "k", "efect": "NoSchedule"}]},
            "max_runners must be a whole number of at least 0": {**BURST, "max_runners": 1.5},
            "burst has an unknown key 'nodes'": {**BURST, "nodes": 4},
        }
        for message, burst in cases.items():
            with self.subTest(message=message):
                errors = arc.arc_profiles([org(profiles=[{"sizing": SIZING, "burst": burst}])])["errors"]
                self.assertTrue(any(message in error for error in errors), errors)
        missing = {key: value for key, value in BURST.items() if key != "max_runners"}
        self.assertTrue(any("burst.max_runners must be a whole number" in error for error in arc.arc_profiles([org(profiles=[{"sizing": SIZING, "burst": missing}])])["errors"]))


class ExclusiveBurstTest(unittest.TestCase):
    EXCLUSIVE = {**BURST, "exclusive": True}

    def test_an_exclusive_burst_profile_takes_its_ceiling_from_burst_alone(self) -> None:
        result = arc.arc_profiles([org(profiles=[{"values_file": "v.yaml", "burst": self.EXCLUSIVE}])])
        self.assertEqual(result["errors"], [])
        profile = result["profiles"][0]
        self.assertEqual((profile["max_runners"], profile["burst"]["exclusive"], profile["sizing"]), (6, True, None))

    def test_an_exclusive_burst_rejects_sizing_max_runners_and_autoscale(self) -> None:
        for extra in ({"sizing": SIZING}, {"max_runners": 3}, {"autoscale": True}):
            with self.subTest(extra=extra):
                errors = arc.arc_profiles([org(profiles=[{"values_file": "v.yaml", "burst": self.EXCLUSIVE, **extra}])])["errors"]
                self.assertIn("Example scale_set_profiles[0]: an exclusive burst takes no sizing, max_runners or autoscale, since its runners use no eligible node and burst.max_runners is the whole ceiling", errors)

    def test_exclusive_must_be_a_boolean(self) -> None:
        errors = arc.arc_profiles([org(profiles=[{"values_file": "v.yaml", "burst": {**BURST, "exclusive": "sometimes"}}])])["errors"]
        self.assertTrue(any("burst.exclusive must be a boolean" in error for error in errors), errors)

    def test_an_exclusive_burst_requires_a_burst_node_and_ignores_the_eligibility_label(self) -> None:
        profile = arc.arc_profiles([org(profiles=[{"values_file": "v.yaml", "node_selector": {"kubernetes.io/arch": "amd64"}, "burst": self.EXCLUSIVE}])])["profiles"][0]
        placement = arc.arc_runner_placement(profile, {"example.com/ci-eligible": "true"})
        self.assertEqual(placement, {
            "nodeSelector": {"kubernetes.io/arch": "amd64"},
            "affinity": {"nodeAffinity": {"requiredDuringSchedulingIgnoredDuringExecution": {"nodeSelectorTerms": [{"matchExpressions": [{"key": "example.com/ci-burst", "operator": "Exists"}]}]}}},
            "tolerations": BURST["tolerations"],
        })


class RunnerPlacementTest(unittest.TestCase):
    ELIGIBLE = {"example.com/ci-eligible": True}

    def placement(self, profile: dict[str, Any], eligibility: dict[str, Any]) -> dict[str, Any]:
        expanded = arc.arc_profiles([org(profiles=[{"sizing": SIZING, **profile}])])
        self.assertEqual(expanded["errors"], [])
        result: dict[str, Any] = arc.arc_runner_placement(expanded["profiles"][0], eligibility)
        return result

    def test_without_burst_the_eligibility_label_is_a_node_selector(self) -> None:
        self.assertEqual(self.placement({"node_selector": {"kubernetes.io/arch": "amd64"}}, self.ELIGIBLE), {"nodeSelector": {"example.com/ci-eligible": "True", "kubernetes.io/arch": "amd64"}})
        self.assertEqual(self.placement({}, {}), {"nodeSelector": {}})

    def test_burst_accepts_an_eligible_or_a_burst_node_and_prefers_the_eligible_one(self) -> None:
        placement = self.placement({"node_selector": {"kubernetes.io/arch": "amd64"}, "burst": {**BURST, "node_label_values": ["standard"]}}, {"example.com/ci-eligible": "true"})
        self.assertEqual(placement["nodeSelector"], {"kubernetes.io/arch": "amd64"})
        self.assertEqual(placement["tolerations"], BURST["tolerations"])
        affinity = placement["affinity"]["nodeAffinity"]
        self.assertEqual(affinity["requiredDuringSchedulingIgnoredDuringExecution"], {"nodeSelectorTerms": [{"matchExpressions": [{"key": "example.com/ci-eligible", "operator": "In", "values": ["true"]}]}, {"matchExpressions": [{"key": "example.com/ci-burst", "operator": "In", "values": ["standard"]}]}]})
        self.assertEqual(affinity["preferredDuringSchedulingIgnoredDuringExecution"], [{"weight": 100, "preference": {"matchExpressions": [{"key": "example.com/ci-burst", "operator": "DoesNotExist"}]}}])

    def test_burst_without_an_eligibility_label_only_adds_the_tolerations_and_preference(self) -> None:
        placement = self.placement({"burst": BURST}, {})
        self.assertEqual(placement["nodeSelector"], {})
        self.assertNotIn("requiredDuringSchedulingIgnoredDuringExecution", placement["affinity"]["nodeAffinity"])
        self.assertEqual(placement["tolerations"], BURST["tolerations"])


    def test_a_profile_s_own_tolerations_reach_the_runner_pods_with_or_without_burst(self) -> None:
        own = [{"key": "example.com/ci-runner-only", "operator": "Exists", "effect": "NoSchedule"}]
        self.assertEqual(self.placement({"tolerations": own}, self.ELIGIBLE)["tolerations"], own)
        self.assertEqual(self.placement({"tolerations": own, "burst": BURST}, self.ELIGIBLE)["tolerations"], own + BURST["tolerations"])
        self.assertNotIn("tolerations", self.placement({}, self.ELIGIBLE))

    def test_a_malformed_toleration_is_reported_with_its_place(self) -> None:
        result = arc.arc_profiles([org(profiles=[{"sizing": SIZING, "tolerations": [{"key": "k", "colour": "red"}]}])])
        self.assertEqual(result["errors"], ["Example scale_set_profiles[0].tolerations[0] has an unknown key 'colour'"])
        self.assertIn("scale_set_profiles[0].tolerations must be a list of Kubernetes tolerations", arc.arc_profiles([org(profiles=[{"sizing": SIZING, "tolerations": "nope"}])])["errors"][0])


class ImageRefTest(unittest.TestCase):
    def test_splits_registry_repository_and_tag(self) -> None:
        cases = {
            "ghcr.io/example/runner:1.2": ("ghcr.io", "example/runner", "1.2"),
            "ghcr.io/example/runner": ("ghcr.io", "example/runner", "latest"),
            "ghcr.io/example/runner@sha256:abc": ("ghcr.io", "example/runner", "sha256:abc"),
            "registry.local:5000/team/image:tag": ("registry.local:5000", "team/image", "tag"),
            "localhost/image": ("localhost", "image", "latest"),
            "docker:dind": ("docker.io", "library/docker", "dind"),
            "example/runner:2": ("docker.io", "example/runner", "2"),
        }
        for image, expected in cases.items():
            with self.subTest(image=image):
                result = arc.arc_image_ref(image)
                self.assertEqual((result["registry"], result["repository"], result["reference"]), expected)

class ArcUpgradeBlockerTest(unittest.TestCase):
    """The controller upgrade guard blocks only a version change made while runners are running."""

    DEPLOYED = "gha-runner-scale-set-controller-0.14.2"

    def test_a_version_change_with_running_runners_is_blocked(self) -> None:
        message = arc.arc_upgrade_blocker(self.DEPLOYED, "0.15.0", 2)
        self.assertIn("0.14.2", message)
        self.assertIn("0.15.0", message)
        self.assertIn("2 running", message)

    def test_a_version_change_with_no_running_runners_proceeds(self) -> None:
        self.assertEqual(arc.arc_upgrade_blocker(self.DEPLOYED, "0.15.0", 0), "")

    def test_the_same_version_proceeds_whatever_is_running(self) -> None:
        self.assertEqual(arc.arc_upgrade_blocker(self.DEPLOYED, "0.14.2", 5), "")

    def test_an_unpinned_version_cannot_be_compared_so_proceeds(self) -> None:
        self.assertEqual(arc.arc_upgrade_blocker(self.DEPLOYED, "", 5), "")

    def test_a_first_install_proceeds(self) -> None:
        self.assertEqual(arc.arc_upgrade_blocker("", "0.15.0", 5), "")



ELIGIBLE_LABEL = {"example.com/ci-eligible": "true"}
SLOW_DISK_LABEL = {"example.com/slow-disk": "true"}
SLOW_DISK_TOLERATION = {"key": "example.com/slow-disk", "operator": "Exists", "effect": "NoSchedule"}


def slow_disk_node(name: str) -> dict[str, Any]:
    """Return an eligible node that carries the slow-disk label and the taint only a profile pinned to it tolerates."""
    return node(name, "8", "32Gi", labels={**ELIGIBLE_LABEL, **SLOW_DISK_LABEL}, taints=[{"key": "example.com/slow-disk", "value": "true", "effect": "NoSchedule"}])


class ProfilesOnDifferentNodesTest(unittest.TestCase):
    NODES = [node("shared-1", "4", "8Gi", labels=ELIGIBLE_LABEL), node("shared-2", "4", "8Gi", labels=ELIGIBLE_LABEL), slow_disk_node("slow-1"), slow_disk_node("slow-2")]
    GENERAL = {"suffix": "", "sizing": MEASURED}
    PINNED = {"suffix": "-slow", "sizing": MEASURED, "node_selector": SLOW_DISK_LABEL, "tolerations": [SLOW_DISK_TOLERATION]}

    def profiles(self, *profiles: dict[str, Any]) -> list[dict[str, Any]]:
        result = arc.arc_profiles([org(profiles=list(profiles))])
        self.assertEqual(result["errors"], [])
        expanded: list[dict[str, Any]] = result["profiles"]
        return expanded

    def test_a_pinned_profile_is_sized_from_its_own_nodes_and_the_other_from_the_rest(self) -> None:
        general, pinned = self.profiles(self.GENERAL, self.PINNED)
        measured_general = arc.arc_measured_max_runners(MEASURED, self.NODES, [], ELIGIBLE_LABEL | general["node_selector"], (), general["tolerations"])
        measured_pinned = arc.arc_measured_max_runners(MEASURED, self.NODES, [], ELIGIBLE_LABEL | pinned["node_selector"], (), pinned["tolerations"])
        self.assertEqual([entry["name"] for entry in measured_general["nodes"]], ["shared-1", "shared-2"])
        self.assertEqual([entry["name"] for entry in measured_pinned["nodes"]], ["slow-1", "slow-2"])
        # shared: 4 cores and 8 GiB hold four pods of 1 core and 2 GiB each; slow: 8 cores and 32 GiB hold eight by CPU.
        self.assertEqual((measured_general["max_runners"], measured_pinned["max_runners"]), (8, 16))
        self.assertEqual(arc.arc_measured_overlap_errors([general, pinned], self.NODES, ELIGIBLE_LABEL), [])

    def test_without_the_selector_a_profile_that_tolerates_the_taint_counts_every_node(self) -> None:
        [unpinned] = self.profiles({**self.PINNED, "node_selector": {}})
        measured = arc.arc_measured_max_runners(MEASURED, self.NODES, [], ELIGIBLE_LABEL | unpinned["node_selector"], (), unpinned["tolerations"])
        self.assertEqual([entry["name"] for entry in measured["nodes"]], ["shared-1", "shared-2", "slow-1", "slow-2"])
        self.assertEqual(measured["max_runners"], 24)

    def test_two_measured_profiles_that_may_use_one_node_are_refused_with_the_nodes_named(self) -> None:
        general, pinned = self.profiles({**self.GENERAL, "tolerations": [SLOW_DISK_TOLERATION]}, self.PINNED)
        self.assertEqual(arc.arc_measured_overlap_errors([general, pinned], self.NODES, ELIGIBLE_LABEL), [
            "Example and Example-slow both measure their runner ceiling from node(s) slow-1, slow-2, so each counts the whole of their room and together they allow more runner pods than fit there. "
            "Keep their runner pods on disjoint nodes with node_selector and tolerations, or give all but one of them max_runners."
        ])

    def test_a_profile_with_its_own_max_runners_or_uniform_sizing_is_not_compared(self) -> None:
        tolerating = {**self.GENERAL, "tolerations": [SLOW_DISK_TOLERATION]}
        for other in ({**self.PINNED, "max_runners": 2}, {**self.PINNED, "sizing": SIZING}, {**self.PINNED, "sizing": None, "max_runners": 1}):
            with self.subTest(other=other):
                self.assertEqual(arc.arc_measured_overlap_errors(self.profiles(tolerating, other), self.NODES, ELIGIBLE_LABEL), [])

    def test_the_autoscaled_pools_sized_profile_is_compared_even_with_max_runners(self) -> None:
        general, pinned = self.profiles({**self.GENERAL, "tolerations": [SLOW_DISK_TOLERATION]}, {**self.PINNED, "autoscale": True, "max_runners": 2})
        self.assertEqual(len(arc.arc_measured_overlap_errors([general, pinned], self.NODES, ELIGIBLE_LABEL)), 1)

    def test_the_eligibility_label_decides_too(self) -> None:
        general, pinned = self.profiles({**self.GENERAL, "tolerations": [SLOW_DISK_TOLERATION]}, self.PINNED)
        self.assertEqual(arc.arc_measured_overlap_errors([general, pinned], self.NODES, {"example.com/other": "true"}), [])

    def test_autoscaled_profiles_must_share_their_node_selector(self) -> None:
        pooled = {"values_file": "v.yaml", "autoscale": True}
        same = arc.arc_profiles([org(profiles=[{**pooled, "suffix": "-a", "node_selector": SLOW_DISK_LABEL}, {**pooled, "suffix": "-b", "node_selector": dict(SLOW_DISK_LABEL)}])])
        self.assertEqual(same["errors"], [])
        result = arc.arc_profiles([org(profiles=[{**pooled, "suffix": "-a"}, {**pooled, "suffix": "-b", "node_selector": SLOW_DISK_LABEL}])])
        self.assertEqual(result["errors"], ["Autoscaled scale-set profiles share one pool, so they must set the same node_selector; Example-a, Example-b do not"])

    def test_autoscaled_profiles_may_tolerate_different_taints(self) -> None:
        # A pool may hold sets that a tainted node should not take (privileged Docker-in-Docker ones on an etcd voter, say): the ceiling counts each node for the sets that can use it (scripts/autoscaler-ceiling.jq).
        pooled = {"values_file": "v.yaml", "autoscale": True}
        result = arc.arc_profiles([org(profiles=[{**pooled, "suffix": "-a", "tolerations": [SLOW_DISK_TOLERATION]}, {**pooled, "suffix": "-b"}])])
        self.assertEqual(result["errors"], [])

    def test_autoscaled_profiles_must_share_their_tolerations_when_one_sets_sizing(self) -> None:
        # The sized profile's measurement bounds the whole pool's ceiling, and it counts only the nodes its own tolerations allow.
        pooled = {"values_file": "v.yaml", "autoscale": True}
        result = arc.arc_profiles([org(profiles=[{**pooled, "suffix": "-a", "sizing": MEASURED}, {**pooled, "suffix": "-b", "tolerations": [SLOW_DISK_TOLERATION]}])])
        self.assertEqual(result["errors"], ["Autoscaled scale-set profiles whose pool has a sized profile must set the same tolerations, since its measurement bounds the pool's ceiling from the nodes it alone can use; Example-a, Example-b do not"])

    def test_the_role_refuses_an_overlap_before_it_installs_anything(self) -> None:
        import yaml

        tasks = Path(PLUGIN).parents[2] / "roles" / "github_runner_arc" / "tasks"
        [install] = [task for task in yaml.safe_load((tasks / "main.yml").read_text()) if task.get("name") == "Install into the cluster"]
        included = [task.get("ansible.builtin.include_tasks") for task in install["block"]]
        check = included.index("check_measured_overlap.yml")
        self.assertLess(check, included.index("install_platform.yml"))
        self.assertLess(check, included.index("install_org.yml"))
        # After the nodes' labels and the role's own taints have changed for the last time, which is releasing those taints.
        self.assertLess(included.index("label_nodes.yml"), check)
        self.assertEqual(included[check - 1], "taint_nodes.yml")
        [read, refuse] = yaml.safe_load((tasks / "check_measured_overlap.yml").read_text())
        self.assertEqual(read["kubernetes.core.k8s_info"], {"kind": "Node"})
        self.assertIn("exadev.github_runner.arc_measured_overlap_errors", refuse["vars"]["github_runner_arc_overlap_problems"])

class WorkVolumeProfileTest(unittest.TestCase):
    def expanded(self, profile: dict[str, Any]) -> dict[str, Any]:
        result = arc.arc_profiles([org(profiles=[{"max_runners": 1, **profile}])])
        self.assertEqual(result["errors"], [])
        expanded: dict[str, Any] = result["profiles"][0]
        return expanded

    def errors(self, profile: dict[str, Any]) -> list[str]:
        errors: list[str] = arc.arc_profiles([org(profiles=[{"max_runners": 1, **profile}])])["errors"]
        return errors

    def test_the_work_volume_stays_on_the_nodes_disk_unless_the_profile_names_memory(self) -> None:
        self.assertEqual((self.expanded({})["work_volume_medium"], self.expanded({})["work_volume_size_limit"]), ("", ""))
        self.assertEqual((self.expanded({"work_volume_medium": ""})["work_volume_medium"]), "")
        memory = self.expanded({"work_volume_medium": "Memory", "work_volume_size_limit": "6Gi"})
        self.assertEqual((memory["work_volume_medium"], memory["work_volume_size_limit"]), ("Memory", "6Gi"))
        self.assertEqual(self.expanded({"work_volume_medium": "Memory", "work_volume_size_limit": 1073741824})["work_volume_size_limit"], "1073741824")

    def test_a_medium_the_work_volume_cannot_use_is_an_error(self) -> None:
        for medium in ("memory", "HugePages", 1, None):
            with self.subTest(medium=medium):
                self.assertEqual(self.errors({"work_volume_medium": medium}), ["Example scale_set_profiles[0].work_volume_medium must be one of '', 'Memory'"])

    def test_memory_needs_a_positive_size_limit(self) -> None:
        self.assertEqual(self.errors({"work_volume_medium": "Memory"}), ["Example scale_set_profiles[0].work_volume_size_limit is required with work_volume_medium: Memory, as a Kubernetes quantity such as 6Gi, since a tmpfs without one may grow to the pod's memory limit"])
        for size_limit in ("0", "six", "-1Gi", "1 Gi"):
            with self.subTest(size_limit=size_limit):
                self.assertEqual(self.errors({"work_volume_medium": "Memory", "work_volume_size_limit": size_limit}), [f"Example scale_set_profiles[0].work_volume_size_limit must be a positive Kubernetes quantity such as 6Gi (got {size_limit!r})"])
        for size_limit in (True, 1.5, ["6Gi"]):
            with self.subTest(size_limit=size_limit):
                self.assertTrue(self.errors({"work_volume_medium": "Memory", "work_volume_size_limit": size_limit})[0].startswith("Example scale_set_profiles[0].work_volume_size_limit is required"))

    def test_a_size_limit_without_memory_is_an_error(self) -> None:
        self.assertEqual(self.errors({"work_volume_size_limit": "6Gi"}), ["Example scale_set_profiles[0].work_volume_size_limit applies only with work_volume_medium: Memory"])


class WorkVolumeTest(unittest.TestCase):
    RUNNER = {"name": "runner", "command": ["/home/runner/run.sh"]}
    TMPFS = {"medium": "Memory", "sizeLimit": "6Gi"}

    def test_the_nodes_disk_leaves_the_values_as_given(self) -> None:
        values = {"template": {"spec": {"containers": [self.RUNNER]}}}
        self.assertIs(arc.arc_work_volume(values, "", "")["values"], values)

    def test_a_values_work_volume_is_put_in_memory_in_place(self) -> None:
        values = {"template": {"spec": {"containers": [{**self.RUNNER, "volumeMounts": [{"name": "work", "mountPath": "/home/runner/_work"}]}], "volumes": [{"name": "dind-sock", "emptyDir": {}}, {"name": "work", "emptyDir": {}}]}}}
        result = arc.arc_work_volume(values, "Memory", "6Gi")
        self.assertEqual(result["errors"], [])
        self.assertEqual(result["values"]["template"]["spec"]["volumes"], [{"name": "dind-sock", "emptyDir": {}}, {"name": "work", "emptyDir": self.TMPFS}])
        self.assertEqual(result["values"]["template"]["spec"]["containers"], values["template"]["spec"]["containers"])
        self.assertEqual(values["template"]["spec"]["volumes"][1], {"name": "work", "emptyDir": {}})

    def test_a_values_work_volume_that_cannot_be_put_in_memory_is_an_error(self) -> None:
        cases = {
            "the values' work volume is not an emptyDir (persistentVolumeClaim), so it cannot be put in memory": {"name": "work", "persistentVolumeClaim": {"claimName": "c"}},
            "the values' work volume already sets medium; set the work volume's medium and size in the profile alone": {"name": "work", "emptyDir": {"medium": "Memory"}},
            "the values' work volume already sets sizeLimit; set the work volume's medium and size in the profile alone": {"name": "work", "emptyDir": {"sizeLimit": "1Gi"}},
        }
        for message, volume in cases.items():
            with self.subTest(message=message):
                values = {"template": {"spec": {"containers": [self.RUNNER], "volumes": [volume]}}}
                result = arc.arc_work_volume(values, "Memory", "6Gi")
                self.assertEqual(result["errors"], [message])
                self.assertIs(result["values"], values)

    def test_dind_mode_gets_a_work_volume_the_chart_keeps_in_place_of_its_own(self) -> None:
        values = {"containerMode": {"type": "dind"}, "template": {"spec": {"containers": [self.RUNNER]}}}
        result = arc.arc_work_volume(values, "Memory", "6Gi")
        self.assertEqual(result["errors"], [])
        self.assertEqual(result["values"]["template"]["spec"]["volumes"], [{"name": "work", "emptyDir": self.TMPFS}])
        self.assertNotIn("volumeMounts", result["values"]["template"]["spec"]["containers"][0])

    def test_without_a_work_volume_the_runner_gets_one_at_its_work_directory(self) -> None:
        values = {"template": {"spec": {"containers": [{**self.RUNNER, "volumeMounts": [{"name": "cache", "mountPath": "/cache"}]}], "volumes": [{"name": "cache", "emptyDir": {}}]}}}
        spec = arc.arc_work_volume(values, "Memory", "6Gi")["values"]["template"]["spec"]
        self.assertEqual(spec["volumes"], [{"name": "cache", "emptyDir": {}}, {"name": "work", "emptyDir": self.TMPFS}])
        self.assertEqual(spec["containers"][0]["volumeMounts"], [{"name": "cache", "mountPath": "/cache"}, {"name": "work", "mountPath": "/home/runner/_work"}])

    def test_values_that_cannot_take_a_work_volume_are_an_error(self) -> None:
        cases = {
            "a work volume in memory needs the job's steps to run in the runner pod; containerMode kubernetes runs them in a separate pod whose work volume the chart claims itself": {"containerMode": {"type": "kubernetes"}, "template": {"spec": {"containers": [self.RUNNER]}}},
            "a work volume in memory needs the values to define the runner container (template.spec.containers[] named runner), as the role's own values template does": {"template": {"spec": {}}},
            "the runner container already mounts scratch at /home/runner/_work, the work directory, so a work volume cannot be added there": {"template": {"spec": {"containers": [{**self.RUNNER, "volumeMounts": [{"name": "scratch", "mountPath": "/home/runner/_work/"}]}], "volumes": [{"name": "scratch", "emptyDir": {}}]}}},
        }
        for message, values in cases.items():
            with self.subTest(message=message):
                result = arc.arc_work_volume(values, "Memory", "6Gi")
                self.assertEqual(result["errors"], [message])
                self.assertIs(result["values"], values)


class RunnerEnvTest(unittest.TestCase):
    RUNNER = {"name": "runner", "command": ["/home/runner/run.sh"]}
    NODE_OPTIONS = {"NODE_OPTIONS": "--require=/etc/github-runner/hooks/node-autoselection.cjs"}

    def test_the_variables_are_appended_after_the_runner_containers_own(self) -> None:
        values = {"template": {"spec": {"containers": [{**self.RUNNER, "env": [{"name": "RUNNER_TOOL_CACHE", "value": "/opt/hostedtoolcache"}]}, {"name": "sidecar"}]}}}
        result = arc.arc_runner_env(values, {**self.NODE_OPTIONS, "EXTRA": "1"})
        self.assertEqual(result["errors"], [])
        [runner, sidecar] = result["values"]["template"]["spec"]["containers"]
        self.assertEqual(runner["env"], [{"name": "RUNNER_TOOL_CACHE", "value": "/opt/hostedtoolcache"}, {"name": "NODE_OPTIONS", "value": "--require=/etc/github-runner/hooks/node-autoselection.cjs"}, {"name": "EXTRA", "value": "1"}])
        self.assertEqual(runner["command"], ["/home/runner/run.sh"])
        self.assertEqual(sidecar, {"name": "sidecar"})
        self.assertEqual(len(values["template"]["spec"]["containers"][0]["env"]), 1)

    def test_a_values_files_own_entry_of_the_same_name_wins_and_is_not_set_twice(self) -> None:
        for own in ({"name": "NODE_OPTIONS", "value": "--max-old-space-size=4096"}, {"name": "NODE_OPTIONS", "valueFrom": {"configMapKeyRef": {"name": "node", "key": "options"}}}):
            with self.subTest(own=own):
                values = {"template": {"spec": {"containers": [{**self.RUNNER, "env": [own]}]}}}
                result = arc.arc_runner_env(values, self.NODE_OPTIONS)
                self.assertEqual(result["errors"], [])
                self.assertEqual(result["values"]["template"]["spec"]["containers"][0]["env"], [own])

    def test_an_empty_mapping_leaves_the_values_as_given(self) -> None:
        for values in ({"template": {"spec": {"containers": [self.RUNNER]}}}, {"template": {"spec": {}}}):
            with self.subTest(values=values):
                self.assertIs(arc.arc_runner_env(values, {})["values"], values)

    def test_values_without_a_runner_container_are_an_error(self) -> None:
        for values in ({}, {"template": {"spec": {}}}, {"template": {"spec": {"containers": [{"name": "listener"}]}}}):
            with self.subTest(values=values):
                result = arc.arc_runner_env(values, self.NODE_OPTIONS)
                self.assertEqual(result["errors"], ["github_runner_arc_runner_env needs the values to define the runner container (template.spec.containers[] named runner), as the role's own values template does; set it to {} for values that leave the runner container to the chart"])
                self.assertIs(result["values"], values)

    def test_the_setting_must_map_variable_names_to_strings_the_role_does_not_set(self) -> None:
        self.assertEqual(arc.arc_runner_env_errors(self.NODE_OPTIONS), [])
        self.assertEqual(arc.arc_runner_env_errors({}), [])
        cases = {
            "github_runner_arc_runner_env must be a mapping of variable name to value": ["NODE_OPTIONS=--x"],
            "github_runner_arc_runner_env: 'NODE-OPTIONS' is not a variable name (letters, digits and '_', not starting with a digit)": {"NODE-OPTIONS": "x"},
            "github_runner_arc_runner_env: '1X' is not a variable name (letters, digits and '_', not starting with a digit)": {"1X": "x"},
            "github_runner_arc_runner_env.NODE_OPTIONS must be a string (quote a number or a boolean)": {"NODE_OPTIONS": 2000},
            "github_runner_arc_runner_env.CI must be a string (quote a number or a boolean)": {"CI": True},
        }
        for message, env in cases.items():
            with self.subTest(message=message):
                self.assertEqual(arc.arc_runner_env_errors(env), [message])
        for name in ("RUNNER_TOOL_CACHE", "ACTIONS_RUNNER_HOOK_JOB_STARTED", "PATH", "LD_LIBRARY_PATH", "BUILDX_CONFIG"):
            with self.subTest(name=name):
                self.assertEqual(arc.arc_runner_env_errors({name: "/x"}), [f"github_runner_arc_runner_env.{name} is set by the role itself on the runner container, so it may not be set here"])


class NodePreloadTest(unittest.TestCase):
    RUNNER = {"name": "runner", "command": ["/home/runner/run.sh"]}
    HOOKS_DIR = "/etc/github-runner/hooks"
    CONFIGMAP = "github-runner-job-started"
    PRELOAD = "node-autoselection.cjs"
    CONTENT = "require('net');\n"

    def preload(self, values: dict[str, Any], data: dict[str, str], content: str | None = CONTENT) -> dict[str, Any]:
        result: dict[str, Any] = arc.arc_node_preload(values, data, content, self.HOOKS_DIR, self.CONFIGMAP, self.PRELOAD)
        return result

    def test_without_a_hooks_volume_the_preload_gets_the_configmap_mounted_with_only_its_own_item(self) -> None:
        values = {"template": {"spec": {"containers": [{**self.RUNNER, "volumeMounts": [{"name": "cache", "mountPath": "/cache"}]}], "volumes": [{"name": "cache", "emptyDir": {}}]}}}
        result = self.preload(values, {})
        self.assertEqual(result["errors"], [])
        spec = result["values"]["template"]["spec"]
        self.assertEqual(spec["volumes"], [{"name": "cache", "emptyDir": {}}, {"name": "job-started-hooks", "configMap": {"name": self.CONFIGMAP, "defaultMode": 0o444, "items": [{"key": self.PRELOAD, "path": self.PRELOAD}]}}])
        self.assertEqual(spec["containers"][0]["volumeMounts"], [{"name": "cache", "mountPath": "/cache"}, {"name": "job-started-hooks", "mountPath": self.HOOKS_DIR, "readOnly": True}])
        self.assertEqual(result["data"], {self.PRELOAD: self.CONTENT})
        self.assertEqual(values["template"]["spec"]["volumes"], [{"name": "cache", "emptyDir": {}}])

    def test_with_the_capabilities_hooks_volume_the_preload_is_one_more_item_of_it(self) -> None:
        capability = arc.arc_capability_pod({"template": {"spec": {"containers": [self.RUNNER]}}}, ["hook"], {"hook": {"job_started_hook": "true\n"}}, "/opt/hostedtoolcache", "/opt/sysroot", "/node-cache", "/var/lib/x-node-cache/a/b", 1001, 123, self.HOOKS_DIR, self.CONFIGMAP, None)
        self.assertEqual(capability["errors"], [])
        data = {**capability["hooks"], "job-started.sh": "dispatcher"}
        result = self.preload(capability["values"], data)
        self.assertEqual(result["errors"], [])
        spec = result["values"]["template"]["spec"]
        [volume] = [volume for volume in spec["volumes"] if volume["name"] == "job-started-hooks"]
        self.assertEqual(volume["configMap"]["items"], [*capability["values"]["template"]["spec"]["volumes"][0]["configMap"]["items"], {"key": self.PRELOAD, "path": self.PRELOAD}])
        self.assertEqual([mount for mount in spec["containers"][0]["volumeMounts"] if mount["name"] == "job-started-hooks"], [{"name": "job-started-hooks", "mountPath": self.HOOKS_DIR, "readOnly": True}])
        self.assertEqual(result["data"], {**data, self.PRELOAD: self.CONTENT})

    def test_no_content_leaves_the_values_and_data_as_given(self) -> None:
        values = {"template": {"spec": {"containers": [self.RUNNER]}}}
        result = self.preload(values, {"job-started.sh": "dispatcher"}, None)
        self.assertEqual(result["errors"], [])
        self.assertIs(result["values"], values)
        self.assertEqual(result["data"], {"job-started.sh": "dispatcher"})

    def test_values_that_cannot_carry_the_preload_are_an_error(self) -> None:
        cases = {
            "the Node preload needs the values to define the runner container (template.spec.containers[] named runner), as the role's own values template does; set github_runner_arc_runner_env to {} for values that leave the runner container to the chart": {"template": {"spec": {}}},
            "the values already define a volume named job-started-hooks, which the Node preload adds": {"template": {"spec": {"containers": [self.RUNNER], "volumes": [{"name": "job-started-hooks", "emptyDir": {}}]}}},
        }
        for message, values in cases.items():
            with self.subTest(message=message):
                result = self.preload(values, {})
                self.assertEqual(result["errors"], [message])
                self.assertIs(result["values"], values)

    def test_the_attempt_timeout_is_an_integer_node_takes_as_it_is(self) -> None:
        for value in (10, 2000, 2147483647):
            with self.subTest(value=value):
                self.assertEqual(arc.arc_node_autoselection_attempt_timeout_errors(value), [])
        for value in (9, 0, -1, 2147483648, "2000", 2000.0, True, None):
            with self.subTest(value=value):
                self.assertEqual(arc.arc_node_autoselection_attempt_timeout_errors(value), [f"github_runner_arc_node_autoselection_attempt_timeout_ms must be an integer from 10 to 2147483647, the range Node's net.setDefaultAutoSelectFamilyAttemptTimeout takes without changing it (got {value!r})"])


MARKER_LABELS = {"app.kubernetes.io/component": "runner-scale-set", "app.kubernetes.io/part-of": "github-runner", "app.kubernetes.io/managed-by": "exadev.github_runner"}
RELEASE_ANNOTATION = "github-runner.exadev/scale-set-release"
PROTECTED = ["default", "kube-system", "kube-public", "kube-node-lease", "actions-runner-controller", "github-runner-platform", "github-runner-registry-cache"]
SCALE_SET_CHART = "gha-runner-scale-set"


def marked(name: str, release: str | None = "old-runners", labels: dict[str, str] | None = None) -> dict[str, Any]:
    """A Namespace as the cluster returns it, carrying the role's scale-set marker unless other labels are given, and recording release unless it is None."""
    annotations = {} if release is None else {RELEASE_ANNOTATION: release}
    return {"kind": "Namespace", "metadata": {"name": name, "labels": MARKER_LABELS if labels is None else labels, "annotations": annotations}}


def departed(namespaces: list[dict[str, Any]], fleet_namespaces: tuple[str, ...] = ("arc-runners-example",)) -> dict[str, Any]:
    """The departed scale sets among namespaces, for a cluster whose profiles map to fleet_namespaces."""
    return arc.arc_departed_scale_sets(namespaces, [{"namespace": namespace} for namespace in fleet_namespaces], MARKER_LABELS, RELEASE_ANNOTATION, PROTECTED)


class DepartedScaleSetsTest(unittest.TestCase):
    """Which marked namespaces have lost their profile: each safety invariant has its own test."""

    def test_a_marked_namespace_no_profile_maps_to_has_departed(self) -> None:
        self.assertEqual(departed([marked("arc-runners-example--repo", "example--repo-runners")]), {"departed": [{"namespace": "arc-runners-example--repo", "release": "example--repo-runners"}], "errors": []})

    def test_a_namespace_a_profile_of_any_host_still_maps_to_stays(self) -> None:
        # The fleet holds every host's profiles, so a namespace another host installs into is kept however this host's own orgs changed.
        self.assertEqual(departed([marked("arc-runners-example"), marked("arc-runners-other")], fleet_namespaces=("arc-runners-example", "arc-runners-other")), {"departed": [], "errors": []})

    def test_an_unmarked_or_partly_marked_namespace_is_never_departed(self) -> None:
        # Existing deployments carry no marker until the run that installs their profile: one whose profile left before then is never touched.
        for labels in ({}, {"app.kubernetes.io/managed-by": "exadev.github_runner"}, {**MARKER_LABELS, "app.kubernetes.io/component": "something-else"}):
            with self.subTest(labels=labels):
                self.assertEqual(departed([marked("arc-runners-gone", labels=labels)]), {"departed": [], "errors": []})

    def test_a_protected_namespace_is_refused_even_when_marked(self) -> None:
        for name in PROTECTED:
            with self.subTest(name=name):
                result = departed([marked(name)])
                self.assertEqual(result["departed"], [])
                self.assertEqual(len(result["errors"]), 1)
                self.assertIn(f"namespace {name} carries the scale-set marker but is one the role never removes", result["errors"][0])

    def test_a_marker_without_a_release_is_refused_not_guessed(self) -> None:
        for release in (None, ""):
            with self.subTest(release=release):
                result = departed([marked("arc-runners-gone", release)])
                self.assertEqual(result["departed"], [])
                self.assertEqual(len(result["errors"]), 1)
                self.assertIn(f"without the {RELEASE_ANNOTATION} annotation", result["errors"][0])

    def test_departed_scale_sets_are_sorted_by_namespace(self) -> None:
        result = departed([marked("arc-b", "b"), marked("arc-a", "a")])
        self.assertEqual([item["namespace"] for item in result["departed"]], ["arc-a", "arc-b"])


def helm_release(name: str, chart: str = "gha-runner-scale-set-0.14.1") -> dict[str, Any]:
    """A release as `helm list --output json` reports it."""
    return {"name": name, "namespace": "arc-runners-gone", "revision": "3", "status": "deployed", "chart": chart, "app_version": "0.14.1"}


def runner(name: str, phase: str | None) -> dict[str, Any]:
    """An EphemeralRunner as the cluster returns it, in phase (no status at all when None)."""
    return {"kind": "EphemeralRunner", "metadata": {"name": name}, **({} if phase is None else {"status": {"phase": phase}})}


GONE = {"namespace": "arc-runners-gone", "release": "gone-runners"}


def removals(releases: list[dict[str, Any]], runners: list[dict[str, Any]] | None = None, drain: bool = False) -> dict[str, Any]:
    """The decision for the one departed scale set GONE, whose namespace holds releases and runners."""
    return arc.arc_scale_set_removals([GONE], [releases], [runners or []], SCALE_SET_CHART, drain)


class ScaleSetRemovalsTest(unittest.TestCase):
    """What is done with each departed scale set: each safety invariant has its own test."""

    def test_an_idle_departed_scale_set_is_removed(self) -> None:
        self.assertEqual(removals([helm_release("gone-runners")]), {"remove": [{"namespace": "arc-runners-gone", "release": "gone-runners"}], "drain": [], "errors": []})

    def test_finished_runners_do_not_hold_a_removal(self) -> None:
        result = removals([helm_release("gone-runners")], [runner("done", "Succeeded"), runner("broke", "Failed")])
        self.assertEqual((result["remove"], result["errors"]), ([{"namespace": "arc-runners-gone", "release": "gone-runners"}], []))

    def test_the_controllers_release_is_never_removed_whatever_it_is_called(self) -> None:
        for name in ("arc", "gone-runners"):
            with self.subTest(name=name):
                result = removals([helm_release(name, "gha-runner-scale-set-controller-0.14.1")])
                self.assertEqual((result["remove"], result["drain"]), ([], []))
                self.assertEqual(len(result["errors"]), 1)
                self.assertIn(f"{name} (chart gha-runner-scale-set-controller-0.14.1)", result["errors"][0])

    def test_a_release_the_role_did_not_install_holds_the_whole_namespace(self) -> None:
        for releases in ([helm_release("gone-runners"), helm_release("someone-elses")], [helm_release("someone-elses")], [helm_release("gone-runners", "postgresql-15.2.0")]):
            with self.subTest(releases=[release["name"] for release in releases]):
                result = removals(releases)
                self.assertEqual((result["remove"], result["drain"]), ([], []))
                self.assertEqual(len(result["errors"]), 1)
                self.assertIn("holds Helm release(s) the role did not install there", result["errors"][0])

    def test_unfinished_runners_refuse_the_removal_by_name_without_drain(self) -> None:
        result = removals([helm_release("gone-runners")], [runner("busy", "Running"), runner("starting", "Pending"), runner("new", None), runner("done", "Succeeded")])
        self.assertEqual((result["remove"], result["drain"]), ([], []))
        self.assertEqual(len(result["errors"]), 1)
        self.assertIn("arc-runners-gone", result["errors"][0])
        self.assertIn("busy, new, starting;", result["errors"][0])
        self.assertIn("github_runner_arc_drain_departed_scale_sets", result["errors"][0])

    def test_unfinished_runners_are_drained_not_removed_with_drain(self) -> None:
        result = removals([helm_release("gone-runners")], [runner("busy", "Running"), runner("done", "Succeeded")], drain=True)
        self.assertEqual(result, {"remove": [], "drain": [{"namespace": "arc-runners-gone", "runners": ["busy"]}], "errors": []})

    def test_drain_never_overrides_a_foreign_release(self) -> None:
        result = removals([helm_release("someone-elses")], [runner("busy", "Running")], drain=True)
        self.assertEqual((result["remove"], result["drain"], len(result["errors"])), ([], [], 1))

    def test_a_release_already_gone_leaves_only_the_namespace(self) -> None:
        self.assertEqual(removals([]), {"remove": [{"namespace": "arc-runners-gone", "release": ""}], "drain": [], "errors": []})

    def test_each_scale_set_is_decided_on_its_own(self) -> None:
        other = {"namespace": "arc-runners-other", "release": "other-runners"}
        result = arc.arc_scale_set_removals([GONE, other], [[helm_release("gone-runners")], [helm_release("other-runners")]], [[], [runner("busy", "Running")]], SCALE_SET_CHART, False)
        self.assertEqual(result["remove"], [{"namespace": "arc-runners-gone", "release": "gone-runners"}])
        self.assertEqual(len(result["errors"]), 1)
        self.assertIn("arc-runners-other", result["errors"][0])

    def test_lists_that_do_not_match_the_departed_scale_sets_are_an_error(self) -> None:
        with self.assertRaises(ValueError):
            arc.arc_scale_set_removals([GONE], [], [[]], SCALE_SET_CHART, False)
        with self.assertRaises(ValueError):
            arc.arc_scale_set_removals([GONE], [[]], [], SCALE_SET_CHART, False)




ETCD_VOTER_LABEL = {"node-role.kubernetes.io/etcd": "true"}
VOTER_TAINT = {"key": "node-taint.github-runner.exadev.com/pooled-only", "value": "true", "effect": "NoSchedule"}
VOTER_TOLERATION = {"key": "node-taint.github-runner.exadev.com/pooled-only", "operator": "Exists", "effect": "NoSchedule"}
PRIVILEGED_SIDECAR = {"name": "dind", "image": "docker:dind", "restartPolicy": "Always", "securityContext": {"privileged": True}}


class PrivilegedPodTest(unittest.TestCase):
    """arc_privileged_pod: whether a profile's rendered Helm values run a privileged container, as Docker-in-Docker and image builds do."""

    def test_the_charts_dind_container_mode_is_privileged(self) -> None:
        self.assertTrue(arc.arc_privileged_pod({"containerMode": {"type": "dind"}}))

    def test_a_privileged_container_or_sidecar_written_out_is_privileged(self) -> None:
        for key in ("containers", "initContainers"):
            with self.subTest(key=key):
                self.assertTrue(arc.arc_privileged_pod({"template": {"spec": {key: [{"name": "runner"}, PRIVILEGED_SIDECAR]}}}))

    def test_an_unprivileged_pod_is_not(self) -> None:
        for values in ({}, {"containerMode": {"type": "kubernetes"}}, {"template": {"spec": {"containers": [{"name": "runner", "securityContext": {"privileged": False}}]}}}):
            with self.subTest(values=values):
                self.assertFalse(arc.arc_privileged_pod(values))


class VoterTolerationTest(unittest.TestCase):
    """arc_voter_toleration_errors: a profile whose runner pods are privileged never tolerates a taint an etcd voter carries, since a privileged job can take the node, and its etcd member, down with it."""

    VOTER = node("voter-1", labels={**ELIGIBLE_LABEL, **ETCD_VOTER_LABEL}, taints=[VOTER_TAINT])
    AGENT = node("agent-1", labels=ELIGIBLE_LABEL, taints=[VOTER_TAINT])

    def profile(self, suffix: str, tolerations: list[dict[str, Any]]) -> dict[str, Any]:
        [expanded] = arc.arc_profiles([org(profiles=[{"suffix": suffix, "values_file": "v.yaml", "autoscale": True, "tolerations": tolerations}])])["profiles"]
        return dict(expanded)

    def test_a_privileged_profile_that_tolerates_a_voters_taint_is_refused(self) -> None:
        errors = arc.arc_voter_toleration_errors([self.profile("-dind", [VOTER_TOLERATION])], ["Example-dind"], [self.VOTER, self.AGENT])
        self.assertEqual(errors, ["Example-dind runs privileged runner pods (Docker-in-Docker or image builds) and tolerates etcd voter voter-1's taint node-taint.github-runner.exadev.com/pooled-only:NoSchedule; a privileged job can take the node, and its etcd member, down with it, so leave that toleration off this profile"])

    def test_a_toleration_of_every_taint_counts(self) -> None:
        self.assertEqual(len(arc.arc_voter_toleration_errors([self.profile("-dind", [{"operator": "Exists"}])], ["Example-dind"], [self.VOTER])), 1)

    def test_a_voters_passing_condition_refuses_nothing(self) -> None:
        # The same play must not pass or fail by whether a voter is cordoned, not ready or held vote-only when it runs.
        for taint in (
            {"key": "node.kubernetes.io/unschedulable", "effect": "NoSchedule"},
            {"key": "node.kubernetes.io/unreachable", "effect": "NoExecute"},
            {"key": "github-runner.exadev.com/vote-only", "value": "fleet-role", "effect": "NoSchedule"},
        ):
            with self.subTest(key=taint["key"]):
                voter = node("voter-1", labels={**ELIGIBLE_LABEL, **ETCD_VOTER_LABEL}, taints=[taint])
                self.assertEqual(arc.arc_voter_toleration_errors([self.profile("-dind", [{"operator": "Exists"}])], ["Example-dind"], [voter]), [])

    def test_an_unprivileged_profile_may_tolerate_it(self) -> None:
        self.assertEqual(arc.arc_voter_toleration_errors([self.profile("", [VOTER_TOLERATION])], [], [self.VOTER]), [])

    def test_a_privileged_profile_may_tolerate_the_same_taint_on_a_node_that_is_not_a_voter(self) -> None:
        self.assertEqual(arc.arc_voter_toleration_errors([self.profile("-dind", [VOTER_TOLERATION])], ["Example-dind"], [self.AGENT]), [])

    def test_a_privileged_profile_without_the_toleration_passes(self) -> None:
        self.assertEqual(arc.arc_voter_toleration_errors([self.profile("-dind", [])], ["Example-dind"], [self.VOTER]), [])

    def test_the_role_refuses_it_before_it_taints_or_installs_anything(self) -> None:
        import yaml

        tasks = Path(PLUGIN).parents[2] / "roles" / "github_runner_arc" / "tasks"
        [install] = [task for task in yaml.safe_load((tasks / "main.yml").read_text()) if task.get("name") == "Install into the cluster"]
        included = [task.get("ansible.builtin.include_tasks") for task in install["block"]]
        self.assertLess(included.index("check_voter_tolerations.yml"), included.index("taint_nodes.yml"))
        check = (tasks / "check_voter_tolerations.yml").read_text()
        self.assertIn("arc_privileged_pod", check)
        self.assertIn("arc_voter_toleration_errors", check)


if __name__ == "__main__":
    unittest.main()
