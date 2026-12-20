"""Tests that every node container the cluster role runs keeps a bounded log: each service of the Compose files takes Docker's json-file driver with a size and a file count from .env, and the role's defaults and .env template give them. Unbounded, the k3s container's log on a node grew to 1.17 GB in fifteen days."""

from __future__ import annotations

import re
import unittest
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[2]
ROLE = ROOT / "roles" / "github_runner_cluster"
COMPOSE = ROLE / "files" / "docker-compose.yml"
ENV = ROLE / "templates" / "env.j2"
DEFAULTS: dict[str, Any] = yaml.safe_load((ROLE / "defaults" / "main.yml").read_text())

SIZE = "github_runner_cluster_container_log_max_size"
FILES = "github_runner_cluster_container_log_max_files"


class ComposeTest(unittest.TestCase):
    def test_every_service_bounds_its_log_from_env(self) -> None:
        services: dict[str, Any] = yaml.safe_load(COMPOSE.read_text())["services"]
        self.assertTrue(services)
        for name, service in services.items():
            with self.subTest(service=name):
                logging = service.get("logging")
                self.assertIsNotNone(logging, f"{name} has no logging section, so Docker keeps its log without limit")
                self.assertEqual(logging["driver"], "json-file")
                self.assertRegex(logging["options"]["max-size"], r"^\$\{K3S_LOG_MAX_SIZE:\?")
                self.assertRegex(logging["options"]["max-file"], r"^\$\{K3S_LOG_MAX_FILE:\?")


class RoleTest(unittest.TestCase):
    def test_the_defaults_bound_the_log(self) -> None:
        self.assertRegex(DEFAULTS[SIZE], r"^[1-9][0-9]*[kmg]$")
        self.assertIsInstance(DEFAULTS[FILES], int)
        self.assertGreaterEqual(DEFAULTS[FILES], 1)

    def test_the_role_actuator_service_is_bounded_from_the_same_values(self) -> None:
        text = (ROLE / "templates" / "docker-compose.role-actuator.yml.j2").read_text()
        self.assertIn("driver: json-file", text)
        self.assertIn('max-size: "${K3S_LOG_MAX_SIZE:?', text)
        self.assertIn('max-file: "${K3S_LOG_MAX_FILE:?', text)

    def test_the_env_template_writes_both(self) -> None:
        text = ENV.read_text()
        self.assertRegex(text, re.compile(r"^K3S_LOG_MAX_SIZE=\{\{ " + SIZE + r" \}\}$", re.M))
        self.assertRegex(text, re.compile(r"^K3S_LOG_MAX_FILE=\{\{ " + FILES + r" \}\}$", re.M))


if __name__ == "__main__":
    unittest.main()
