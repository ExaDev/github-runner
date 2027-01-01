// Builds the collection archive of the release the current commit is due, for the release workflow's build job, and writes that release's version to the step's `version` output: empty when no release is due. Nothing is committed, tagged or published: the sign job signs the archive, and the release job's own run of semantic-release then publishes that same archive.
import { execFileSync } from "node:child_process";
import { appendFileSync, readFileSync } from "node:fs";
import { prepare as updateChangelog } from "@semantic-release/changelog";
import semanticRelease from "semantic-release";

const run = (command, ...args) => execFileSync(command, args, { stdio: "inherit" });

// Works the version and notes out as the release job will, from the same commit, and runs no prepare or publish step.
const result = await semanticRelease({ dryRun: true });
const nextRelease = result === false ? undefined : result.nextRelease;
if (nextRelease !== undefined) {
  const { plugins } = JSON.parse(readFileSync(".releaserc.json", "utf8"));
  const [, changelog] = plugins.find(([name]) => name === "@semantic-release/changelog");
  await updateChangelog(changelog, { cwd: process.cwd(), nextRelease, logger: console });
  run("python3", "scripts/release/stamp_version.py", nextRelease.version);
  run("ansible-galaxy", "collection", "build", "--force");
}
appendFileSync(process.env.GITHUB_OUTPUT, `version=${nextRelease === undefined ? "" : nextRelease.version}\n`);
