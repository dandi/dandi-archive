# Deployment procedures: deploy production from `master`

This replaces the model described in [deployment-1.md](./deployment-1.md).

## Previous situation
Merging to `master` deployed to sandbox. Production was only deployed when [`auto`](https://intuit.github.io/auto/) created a release, which happened when a PR carrying the `release` label was merged. The release reset the `release` branch to the new tag, and production was deployed from that branch.

This meant that every change sat on sandbox until somebody chose to release, and that a release shipped everything that had accumulated on `master` since the previous one.

## Git branches
There are two long-lived branches, one per deployment:

- **`master`**: deployed to production. PRs use `master` as their merge target by default.
- **`sandbox`**: deployed to sandbox. It contains everything on `master`, plus any changes that were merged to it directly.

The `release` branch is no longer used.

## Production
Every push to `master` deploys to production:

- [backend-production-deploy.yml](../../.github/workflows/backend-production-deploy.yml) builds the Heroku app `dandi-api`. Pushes that only touch `web/` or `CHANGELOG.md` are skipped.
- The production Netlify site builds `master`, using `[context.master.environment]` from [netlify.toml](../../web/netlify.toml).

## Sandbox
Every push to `sandbox` deploys to sandbox:

- [backend-sandbox-deploy.yml](../../.github/workflows/backend-sandbox-deploy.yml) builds the Heroku app `dandi-api-staging`, with the same path filter as production.
- The sandbox Netlify site builds `sandbox`, using `[context.sandbox.environment]`.

To try a change on sandbox before it goes to production, open a PR against `sandbox` instead of `master` (or push to `sandbox` directly). When the change is ready, open a second PR from the same branch against `master`.

## Keeping `sandbox` up to date
[sandbox-sync.yml](../../.github/workflows/sandbox-sync.yml) merges `master` into `sandbox` on every push to `master`, so sandbox always runs everything that production does. The push to `sandbox` then deploys sandbox like any other.

The merge is a fast-forward for as long as `sandbox` has no changes of its own. Once it has, each sync adds a merge commit.

### Conflicts
If `master` conflicts with something that only exists on `sandbox`, the merge can't be made automatically. `sandbox` stays where it was, and the workflow instead opens a pull request from `master` into `sandbox`. The workflow run still succeeds, with a warning that links to the pull request.

To resolve the conflict, merge `master` into `sandbox` locally and push the result:

```
git fetch origin
git checkout -B sandbox origin/sandbox
git merge origin/master
# resolve the conflicts and commit
git push origin sandbox
```

GitHub then marks the pull request as merged, since `sandbox` contains everything on `master` again. This requires being allowed to push to `sandbox` directly.

Do not use the "Resolve conflicts" button on the pull request. It resolves the conflict by merging `sandbox` into `master`, which would deploy the sandbox-only changes to production.

While the pull request is open, sandbox does not receive anything from `master`. The pull request follows `master` by itself, so further pushes to `master` need no new pull request.

The alternative is to discard the sandbox-only changes, and then close the pull request:

```
git push --force origin origin/master:sandbox
```

Resetting `sandbox` this way is also how to remove a change that was tried on sandbox and then abandoned, since nothing else removes it.

### Token
The workflow pushes with the `GH_TOKEN` secret instead of `GITHUB_TOKEN`, because a push made with `GITHUB_TOKEN` does not trigger other workflows, and the sandbox backend deploy would never run. The same goes for CI on the pull request it opens.

## Releases
[release.yml](../../.github/workflows/release.yml) is unchanged: merging a PR with the `release` label still makes `auto` bump the version, update `CHANGELOG.md`, tag, and create a GitHub release. A release no longer deploys anything. It only marks a version.

One consequence is that the production backend is built before the tag exists, and the commit that `auto` pushes afterwards only touches `CHANGELOG.md`. The production API therefore reports a development version such as `1.3.3.post1.dev11+g8fda92858`, as sandbox always has.

## Switching over
`master` holds changes that were merged but never released, so they run on sandbox and not on production. At the time of writing these are #3006, #3025 and #3109. Deploying `master` as it is would release all of them at once.

The switch moves them to `sandbox` instead: they are reverted on `master`, and `sandbox` keeps them. After the switch, `master` has the same code as the last release, and sandbox runs what it ran before.

The changes are reverted, and not removed by resetting `master` to `release`, because many open pull requests already contain them. Merging one of those into a reset `master` would bring the changes back and deploy them to production. A revert stays in effect when such a pull request is merged.

The Netlify sites choose their branch in the Netlify UI, and `[context.master.environment]` changes meaning from sandbox to production, so the order matters:

1. Create `sandbox` from `master`, before anything is reverted:

   ```
   git push origin origin/master:refs/heads/sandbox
   ```

   If it gets branch protection, the account behind `GH_TOKEN` must be able to push to it. That account also needs permission to open pull requests.

2. Prepare the pull request for this change so that the reverts come first, with the deployment change on top of them. `git log --first-parent --oneline origin/release..origin/master` lists what has to be reverted. Revert every entry, newest first:

   ```
   git switch -c deploy-from-master origin/master
   git revert -m 1 $(git rev-list --first-parent origin/release..origin/master)
   git branch held-reverts
   # add the commits of this change
   ```

   Leave out `-m 1` for an entry that is not a merge commit. `git diff --stat origin/release deploy-from-master` must now list only the files of this change.

3. Bring `sandbox` up to date with that branch, without applying the reverts to it:

   ```
   git switch -C sandbox origin/sandbox
   git merge -s ours held-reverts
   git merge deploy-from-master
   git push origin sandbox
   ```

   The first merge records the reverts as merged and leaves every file alone, so no later sync applies them either. `git diff --stat origin/master sandbox` must list only the files of this change. The push deploys the sandbox backend from `sandbox` for the first time.

   This has to happen before step 5. The sync workflow runs as soon as `master` is pushed, and would otherwise merge the reverts into `sandbox`. That would take the held changes off sandbox, and leave older code running against a database that already has their migrations.

4. Change the production branch of the sandbox Netlify site from `master` to `sandbox`. Step 3 already put `[context.sandbox.environment]` on `sandbox`, so its builds have their settings.

5. Merge the pull request to `master` with a merge commit. Squashing or rebasing would give the reverts new commit IDs, which `sandbox` has not recorded as merged, and the first sync would then remove the held changes from sandbox.

   The merge deploys the production backend with the same code as the last release. The first sync adds a merge commit to `sandbox` and changes no files.

6. Change the production branch of the production Netlify site from `release` to `master`, and trigger a deploy.

7. Delete the `release` branch and its branch protection.

### Releasing the held changes
To release one of the held changes later, revert its revert in a pull request against `master`:

```
git revert <revert commit>
```

Merging the original branch again does nothing, because Git already considers its commits merged.

`sandbox` already has the change, so the sync that follows normally merges cleanly. If the change was developed further on `sandbox` in the meantime, the sync can conflict, which is handled as described under [Conflicts](#conflicts).
