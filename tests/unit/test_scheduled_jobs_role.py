"""That github_runner_arc_heartbeat_scheduled_jobs reaches scripts/heartbeat.sh in the form it reads, and that the role refuses what the script would."""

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
TASKS = ROOT / "roles" / "github_runner_arc" / "tasks"
# Renders one template file with the role's defaults and constants.
EXPRESSION = ROOT / "tests" / "node_cache_pruner" / "kept.yml"
SETTING = "github_runner_arc_heartbeat_scheduled_jobs"
JOB = {"label": "nightly-copy", "namespace": "example-ns", "name": "example.copy", "max_age_seconds": 3600}


def render(template: str, **role_vars: Any) -> str:
    with tempfile.TemporaryDirectory() as work:
        source, output, extra = (Path(work) / name for name in ("template.j2", "output", "extra.json"))
        source.write_text(template)
        extra.write_text(json.dumps({"kept_template": str(source), "kept_output": str(output), **role_vars}))
        env = {**os.environ, "ANSIBLE_COLLECTIONS_PATH": str(ROOT / "playbooks" / "collections"), "ANSIBLE_LOCALHOST_WARNING": "false", "ANSIBLE_INVENTORY_UNPARSED_WARNING": "false", "ANSIBLE_HOME": str(Path(work) / "home")}
        completed = subprocess.run([os.environ.get("ANSIBLE_PLAYBOOK", "ansible-playbook"), str(EXPRESSION), "-e", f"@{extra}"], env=env, cwd=work, capture_output=True, text=True, stdin=subprocess.DEVNULL, check=False)
        assert completed.returncode == 0, completed.stdout + completed.stderr
        return output.read_text()


def task(file: str, name: str) -> dict[str, Any]:
    [found] = [each for each in yaml.safe_load((TASKS / file).read_text()) if each["name"] == name]
    return dict(found)


class ScheduledJobsTest(unittest.TestCase):
    def heartbeat_env(self, jobs: list[dict[str, Any]]) -> list[dict[str, str]]:
        """What the heartbeat container's environment gets for these jobs."""
        deployment = task("install_platform.yml", "Platform: install/upgrade the heartbeat Deployment")
        container = deployment["kubernetes.core.k8s"]["definition"]["spec"]["template"]["spec"]["containers"][0]
        self.assertIn(f"{SETTING}_env", container["env"])
        role_vars = {name: value for name, value in deployment["vars"].items() if name.startswith(SETTING)}
        return list(json.loads(render(f"{{{{ {SETTING}_env | to_json }}}}", **role_vars, **{SETTING: jobs})))

    def test_the_heartbeat_is_given_a_token_its_script_accepts_for_each_job(self) -> None:
        [variable] = self.heartbeat_env([JOB, {**JOB, "label": "other"}])
        self.assertEqual(variable, {"name": "HEARTBEAT_SCHEDULED_JOBS", "value": "nightly-copy=example-ns/example.copy=3600 other=example-ns/example.copy=3600"})
        [pattern] = re.findall(r'"\$entry" =~ (\S+) \]\]', (ROOT / "scripts" / "heartbeat.sh").read_text())
        for token in variable["value"].split():
            self.assertRegex(token, pattern)

    def test_the_heartbeat_is_given_nothing_when_no_job_is_watched(self) -> None:
        self.assertEqual(self.heartbeat_env([]), [])

    def test_the_role_refuses_what_the_script_would(self) -> None:
        condition = task("validate.yml", "Fail on a watched job the heartbeat could not read from its settings")["when"]
        cases: dict[str, list[dict[str, Any]]] = {
            "good": [JOB],
            "none": [],
            "label": [{**JOB, "label": "nightly copy"}],
            "namespace": [{**JOB, "namespace": "example/ns"}],
            "name": [{**JOB, "name": "a=b"}],
            "age": [{**JOB, "max_age_seconds": 0}],
            "twice": [JOB, JOB],
        }
        template = "\n".join(f"{{{{ '{name}' if ({condition.replace(SETTING, f'jobs_{name}')}) else '' }}}}" for name in cases)
        refused = set(render(template, **{f"jobs_{name}": jobs for name, jobs in cases.items()}).split())
        self.assertEqual(refused, set(cases) - {"good", "none"})


if __name__ == "__main__":
    unittest.main()
