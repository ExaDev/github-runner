# Releases

## Releases

Every push to `main` runs `.github/workflows/release.yml`, driven by [semantic-release](https://semantic-release.gitbook.io/) (`.releaserc.json`) against [Conventional Commits](https://www.conventionalcommits.org/) (`commitlint.config.js`, enforced by the `commitlint` CI job above, which checks every commit and the pull request title). Almost every conventional-commit type triggers at least a patch release (see `.releaserc.json`'s `commit-analyzer` `releaseRules`: `feat` is minor, a breaking change (`!` or a `BREAKING CHANGE:` footer) is major, everything else conventional is patch), so in practice nearly every push to `main` produces a release.

A release:

1. Stamps the new version into `galaxy.yml`'s `version:` field (which stays `0.0.0` in source between releases) and into the published-image tag defaults in `roles/github_runner_arc/defaults/main.yml` (`github_runner_arc_heartbeat_image`, `github_runner_arc_autoscaler_image`, `github_runner_arc_image_pull_secret_renewer_image`, `github_runner_arc_node_recovery_image`), and into each role's `*_collection_version` default, which the deployed-state stamps record - `scripts/release/stamp_version.py` does this by matching each variable's own name, not a line number, so it stays correct even while those files are edited concurrently by unrelated work.
2. Builds the collection tarball (`ansible-galaxy collection build --force`), signs it and attaches both the tarball and its `.sig` to the GitHub Release. Three jobs do this, so that the signing key is on no runner that runs the build, npm packages or semantic-release's plugins: `build` works the version out in a dry run and builds the archive (`scripts/release/build_archive.mjs`), `sign` is handed the archive and runs nothing but `scripts/release/sign_release.py`, and `release` runs semantic-release, whose first step refuses an archive without a valid signature before anything is committed, tagged or published.
3. Updates `CHANGELOG.md` and commits it, `galaxy.yml`, and the stamped defaults file back to `main` as `chore(release): <version> [skip ci]`.
4. Builds and pushes every container image (`Dockerfile`, `heartbeat/Dockerfile`, `autoscaler/Dockerfile`, `pull-secret-renewer/Dockerfile`, `node-recovery/Dockerfile`, `fleet-role/Dockerfile`, `reconciler/Dockerfile`) multi-arch (`linux/arm64,linux/amd64`) to their `ghcr.io/exadev/github-runner*` repositories, each tagged with the exact version, the floating major version, and `latest` - all three tags on the same manifest, via `docker/metadata-action`'s `type=semver` patterns. To pin a host to a specific release rather than floating on `latest`, set `roles/github_runner_arc/defaults/main.yml`'s image variables (or a host's own override) to an exact version tag instead.
5. Optionally publishes the collection to Ansible Galaxy, only if a `GALAXY_API_KEY` secret is present - the `[skip ci]` release commit and the image build both happen unconditionally, in this same run, regardless of whether Galaxy publishing is configured.

The `[skip ci]` in the release commit message is deliberate: the image build already happens in this same run using the exact version semantic-release just decided, so there is nothing useful for a second, separately-triggered run of this workflow (or of `ci.yml`) to do against a commit that only changed a version stamp and a changelog - `ci.yml`'s own lint jobs already ran against every commit before it reached `main`.

The reference capability images in `tool-images/` are not part of a release. `.github/workflows/publish-tool-images.yml` builds each one natively on amd64 and arm64 runners and pushes it to `ghcr.io/<owner>/github-runner-toolcache-<name>`, `ghcr.io/<owner>/github-runner-sysroot-<name>` or `ghcr.io/<owner>/github-runner-runner-build`, tagged with the version its Dockerfile pins (followed by `-r<revision>` where it declares an `IMAGE_REVISION`), when started by hand (`gh workflow run publish-tool-images.yml`) or by pushing a `tool-images-<anything>` tag. It leaves a version tag that already exists alone, and its run summary gives each pushed image's `<image>:<version>@sha256:<digest>` reference to pin in a capability or as a runner image. A new GitHub Container Registry package starts private; make it public in its package settings so pods can pull it without a credential. A build runner entry with a `runner_id` publishes the same image with its runner user at that uid and gid, tagged `<runner version>-uid<id>` (the ARC role README says when a fleet needs one).

**What the release push needs:** a deploy key with write access on `ExaDev/github-runner`, whose private key is the `RELEASE_DEPLOY_KEY` secret of the `release` environment ([The release environment](#the-release-environment)). Each release branch's ruleset lists deploy keys as a bypass actor, so that the release commit can land. Publishing to Ansible Galaxy additionally needs a `GALAXY_API_KEY` repository secret (an API key from `https://galaxy.ansible.com/me/preferences`); without it, the publish step logs that it's skipping and the release still completes.

## The release environment

The release jobs hold two keys, both secrets of the repository's `release` environment:

| Secret | What it can do | Public half |
|---|---|---|
| `RELEASE_SIGNING_KEY` | sign a tarball that [host agents](host-agent.md#new-releases) install as root; only the `sign` job reads it | a line of `roles/github_runner_cluster/files/release_signers`, which ships in the collection |
| `RELEASE_DEPLOY_KEY` | push to a release branch past its ruleset | a deploy key of the repository, with write access |

The environment's branch policy names the release branches, `main` and `3.x`, and nothing else, so a workflow on any other branch or on a pull request cannot read either. Neither may be a repository secret: any branch's workflow can read those, and one that pushed to a release branch would have its code signed. For the same reason **every branch the policy names needs a ruleset** like `main`'s, which lets nobody push to it without a pull request: whoever can push to it can change its workflow to print both keys. Administrators of the repository can change all of this, and are trusted.

An administrator sets it up in this order, in bash or zsh, from a checkout of a branch that adds the signing key's public half:

```bash
repo=ExaDev/github-runner

# 1. Protect 3.x as main is, before its workflows can reach the keys.
ruleset=$(gh api "repos/$repo/rulesets" --jq '.[] | select(.name == "main") | .id')
gh api "repos/$repo/rulesets/$ruleset" | jq '{name: "3.x", target, enforcement, bypass_actors, rules, conditions: {ref_name: {include: ["refs/heads/3.x"], exclude: []}}}' | gh api --method POST "repos/$repo/rulesets" --input -

# 2. The environment, for the release branches alone.
gh api --method PUT "repos/$repo/environments/release" --input - <<< '{"deployment_branch_policy": {"protected_branches": false, "custom_branch_policies": true}}'
gh api --method POST "repos/$repo/environments/release/deployment-branch-policies" -f name=main -f type=branch
gh api --method POST "repos/$repo/environments/release/deployment-branch-policies" -f name=3.x -f type=branch

# 3. The signing key: its secret, and its public half in the signers file.
key_dir=$(mktemp -d)
ssh-keygen -t ed25519 -N '' -C github-runner-release -f "$key_dir/signing"
gh secret set RELEASE_SIGNING_KEY --repo "$repo" --env release < "$key_dir/signing"
printf 'release@github-runner.exadev.com namespaces="release@github-runner.exadev.com" %s\n' "$(cut -d ' ' -f 1,2 "$key_dir/signing.pub")" >> roles/github_runner_cluster/files/release_signers

# 4. The deploy key.
ssh-keygen -t ed25519 -N '' -C github-runner-release-push -f "$key_dir/deploy"
gh repo deploy-key add "$key_dir/deploy.pub" --repo "$repo" --title release-environment --allow-write
gh secret set RELEASE_DEPLOY_KEY --repo "$repo" --env release < "$key_dir/deploy"
rm -r "$key_dir"
```

Commit `release_signers` and merge it into each release branch. The private keys are then held by GitHub alone; they cannot be read back, and a lost one is replaced. A deploy key that was a repository secret is deleted, with the secret, only once each release branch has made a release with the environment's: until its workflow names the environment, a branch releases with the repository secret.

## The signing key

A [host agent](host-agent.md#new-releases) that updates itself installs a release only if an SSH key it trusts signed the tarball. Signing checks the signature with the agent's own code against `release_signers`, and the release job checks it again, so a release with no key, or with one hosts would refuse, fails and publishes nothing.

**Turning updates on for the first time:** an agent installed from a release older than the first signed one verifies nothing, so it must not be what takes the first signed release up.

1. Keep `github_runner_cluster_host_agent_update` off on every host.
2. Once the first signed release is out, [verify it by hand](#verifying-a-release-by-hand), install it in the fleet's repository and run `site.yml` on every host. Each agent now holds the signers and the code that checks them.
3. On one host, set `github_runner_cluster_host_agent_update: true` and run `site.yml`. When the next release is out and published as the desired state, check that the host took it up: its `configuration.json` names that release, `status.json` no longer reads `version_mismatch`, and `release_signers` in the install has the key. That release's signature was verified by the host.
4. Then set it on the others.

**Replacing the key:** hosts trust the keys of the release they hold, so the new key has to reach them in a release the old one signed. Add the new public key beside the old and let that release out, then set the secret to the new private key, and remove the old public key once every host holds a release that has the new one. A host that missed the release carrying both refuses later ones until `site.yml` is run on it. If the old key has leaked, replace the secret and the line together and run `site.yml` on every host instead.

### Verifying a release by hand

From a checkout whose `release_signers` you trust, in the directory the two assets were downloaded to:

```bash
ssh-keygen -Y verify -f <checkout>/roles/github_runner_cluster/files/release_signers -I release@github-runner.exadev.com -n release@github-runner.exadev.com -s exadev-github_runner-<version>.tar.gz.sig < exadev-github_runner-<version>.tar.gz
```
