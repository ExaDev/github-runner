"""A stand-in gh for the tests of release attestations. It accepts a bundle as `gh attestation verify --bundle` does: when it is for this very file, by this repository's release workflow, from the branch asked for, on a GitHub-hosted runner. It refuses a call that asks for less, and one that could reach a user's login."""

from __future__ import annotations

import hashlib
import json
import sys
import textwrap
from pathlib import Path
from typing import Any

from test_host_agent import agent

GH = textwrap.dedent(
    """\
    #!{python}
    import hashlib, json, os, pathlib, sys
    args = sys.argv[1:]
    (pathlib.Path(__file__).parent / "gh-calls").open("a").write(json.dumps([args, dict(os.environ)]) + "\\n")
    if args[:2] != ["attestation", "verify"] or "--deny-self-hosted-runners" not in args:
        sys.exit("stand-in gh: not the call expected")
    given = dict(zip(args[3::2], args[4::2]))
    if not given["--bundle"].endswith(".json"):
        sys.exit("bundle file extension not supported, must be json or jsonl")
    bundle = json.loads(pathlib.Path(given["--bundle"]).read_text())
    wanted = {{"sha256": hashlib.sha256(pathlib.Path(args[2]).read_bytes()).hexdigest(), "repo": given["--repo"], "workflow": given["--signer-workflow"], "ref": given["--source-ref"], "hosted": True}}
    sys.exit(0 if bundle == wanted else "no attestation matches")
    """
)


def make_gh(directory: Path) -> Path:
    """Put the stand-in in directory and return its path; each call is a line of gh-calls beside it."""
    path = directory / "gh"
    path.write_text(GH.format(python=sys.executable))
    path.chmod(0o755)
    return path


def attest(content: bytes, **changes: Any) -> bytes:
    """Return the stand-in's bundle for content, as the release workflow makes it but for changes."""
    return json.dumps({"sha256": hashlib.sha256(content).hexdigest(), "repo": "ExaDev/github-runner", "workflow": "ExaDev/github-runner/.github/workflows/release.yml", "ref": agent.RELEASE_REF, "hosted": True, **changes}).encode()
