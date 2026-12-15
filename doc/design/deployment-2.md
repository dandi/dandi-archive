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

If `master` conflicts with something that only exists on `sandbox`, the workflow fails and `sandbox` stays where it was. Either merge `master` into `sandbox` by hand and resolve the conflict, or discard the sandbox-only changes:

```
git push --force origin origin/master:sandbox
```

Resetting `sandbox` this way is also how to remove a change that was tried on sandbox and then abandoned, since nothing else removes it.

The workflow pushes with the `GH_TOKEN` secret instead of `GITHUB_TOKEN`, because a push made with `GITHUB_TOKEN` does not trigger other workflows, and the sandbox backend deploy would never run.

## Releases
[release.yml](../../.github/workflows/release.yml) is unchanged: merging a PR with the `release` label still makes `auto` bump the version, update `CHANGELOG.md`, tag, and create a GitHub release. A release no longer deploys anything. It only marks a version.

One consequence is that the production backend is built before the tag exists, and the commit that `auto` pushes afterwards only touches `CHANGELOG.md`. The production API therefore reports a development version such as `1.3.3.post1.dev11+g8fda92858`, as sandbox always has.

## Switching over
The Netlify sites choose their branch in the Netlify UI, and `[context.master.environment]` changes meaning from sandbox to production, so the order matters:

1. Create `sandbox` from `master`. If it gets branch protection, the account behind `GH_TOKEN` must be able to push to it.
2. Change the production branch of the sandbox Netlify site from `master` to `sandbox`. Its builds fail until step 3, which leaves the current deploy in place.
3. Merge this change to `master`. This deploys the production backend with everything on `master` that has not been released yet, and the first sync deploys sandbox.
4. Change the production branch of the production Netlify site from `release` to `master`, and trigger a deploy.
5. Delete the `release` branch and its branch protection.
