// Comments on the issues and pull requests a published release resolves, and labels them, as semantic-release's GitHub plugin does, for the release workflow's announce job. It is given the plan job's announcement.json.
import { readFileSync } from "node:fs";
// By path, since the package exports its entry point alone, whose `success` first demands a token that may push.
import { SemanticReleaseOctokit } from "../../node_modules/@semantic-release/github/lib/octokit.js";
import announce from "../../node_modules/@semantic-release/github/lib/success.js";

const { commits, nextRelease, repositoryUrl } = JSON.parse(readFileSync(process.argv[2], "utf8"));
const { GITHUB_REPOSITORY, GITHUB_SERVER_URL } = process.env;
const url = `${GITHUB_SERVER_URL}/${GITHUB_REPOSITORY}/releases/tag/${nextRelease.gitTag}`;
const logger = { log: console.log, warn: console.warn, error: console.error };
await announce({}, { commits, env: process.env, logger, nextRelease, options: { repositoryUrl }, releases: [{ name: "GitHub release", url }] }, { Octokit: SemanticReleaseOctokit });
