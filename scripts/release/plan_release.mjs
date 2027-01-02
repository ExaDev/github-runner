// Works out the release the current commit is due, for the release workflow's plan job. It writes the version to the step's `version` output, empty when no release is due, and the release notes to notes.md in the directory it is given. Nothing is committed, tagged or published, and no credential is needed: semantic-release insists on push access even for a dry run, so its remote is redirected to a copy of the repository on this runner.
import { execFileSync } from "node:child_process";
import { appendFileSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
import semanticRelease from "semantic-release";

const [directory] = process.argv.slice(2);
const { GITHUB_OUTPUT, GITHUB_REF_NAME, GITHUB_SHA, RUNNER_TEMP } = process.env;
const git = (...args) => execFileSync("git", args, { encoding: "utf8" }).trim();

const copy = join(RUNNER_TEMP, "release-remote.git");
git("clone", "--quiet", "--bare", git("remote", "get-url", "origin"), copy);
git("-C", copy, "fetch", "--quiet", "origin", "+refs/notes/*:refs/notes/*");
// The branch as this run was started for it, whatever has been pushed since: the release job, whose semantic-release does nothing on a branch that has moved on, leaves that to its own run.
git("push", "--quiet", copy, `+${GITHUB_SHA}:refs/heads/${GITHUB_REF_NAME}`);
const { plugins, repositoryUrl } = JSON.parse(readFileSync(".releaserc.json", "utf8"));
git("config", `url.${pathToFileURL(copy)}.insteadOf`, repositoryUrl);

// The others publish, and check first that they hold a credential that lets them.
const planning = ["@semantic-release/commit-analyzer", "@semantic-release/release-notes-generator"];
const result = await semanticRelease({ dryRun: true, plugins: plugins.filter(([name]) => planning.includes(name)) });
const nextRelease = result === false ? undefined : result.nextRelease;
if (nextRelease !== undefined) {
  mkdirSync(directory, { recursive: true });
  writeFileSync(join(directory, "notes.md"), nextRelease.notes);
}
appendFileSync(GITHUB_OUTPUT, `version=${nextRelease === undefined ? "" : nextRelease.version}\n`);
