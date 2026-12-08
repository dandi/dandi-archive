# Trusted Content Validation: Validation Worker

Authors: Cody Baker

Status: proposal

This document describes the worker that runs the validators for [Trusted Content Validation](trusted-content-validation.md), and how it is set up. [Trusted Content Validation: Details](trusted-content-validation-details.md) specifies everything else, and assumes only that the worker:

1. takes the validation jobs the archive queues (see [Triggering](trusted-content-validation-details.md#triggering)),
2. writes each run's full record to the archive bucket (see [Record storage](trusted-content-validation-details.md#record-storage)), and
3. reports a summary of that record back to the archive (see [Validation results](trusted-content-validation-details.md#validation-results)).

# Contents

- [Overview](#overview)
- [Credentials and access](#credentials-and-access)
- [Heroku setup](#heroku-setup)
- [Job API](#job-api)
- [Running a job](#running-a-job)
- [Worker process](#worker-process)
- [Validator image](#validator-image)
- [Version updates](#version-updates)
- [Running elsewhere](#running-elsewhere)
- [Rollout](#rollout)
- [Alternatives to consider](#alternatives-to-consider)
- [Open questions](#open-questions)

# Overview

The worker is a separate Heroku app, on the container stack, that runs the validator image. Each dyno runs one process that loops: claim a job from the archive, validate the draft's files, upload the record, report the summary, and repeat.

It is kept apart from the archive's own app because it runs third-party parsers (pynwb, hdmf, NWB Inspector, the BIDS validator) on files anyone can upload. A crafted file that exploits a parser bug must not reach the archive's database, bucket or Django credentials. So the worker holds none of them: everything it needs comes with each job, and it talks to the archive only through a small [job API](#job-api).

```mermaid
flowchart LR
    subgraph heroku_archive["Archive app (dandi-api)"]
        API["Job API"]
        DB[("Database")]
    end
    subgraph heroku_worker["Worker app (container stack)"]
        W["Worker process"] --> V["dandi validate (subprocess)"]
    end
    S3[("Archive bucket")]

    W -- "claim / heartbeat / complete / fail (worker token)" --> API
    API --> DB
    V -- "read files (public URLs, presigned for embargoed)" --> S3
    W -- "upload record (presigned PUT)" --> S3
```

# Credentials and access

This is the complete list of credentials the worker involves. The archive's own credentials don't change.

| Credential | Created by | Stored in | Opens |
|---|---|---|---|
| Worker token | Terraform (`random_password`) | The archive app (`DJANGO_DANDI_VALIDATION_WORKER_TOKEN`) and the worker app (`DANDI_VALIDATION_WORKER_TOKEN`), as sensitive config vars | The four [job API](#job-api) endpoints, and nothing else |
| Presigned URLs | The archive, for each job it hands out | The job | Reading that job's embargoed files (other files are public), and writing that job's record and provenance file |
| Heroku API key | Already exists: the `HEROKU_API_KEY` secret the backend deploy workflows use | GitHub Actions secrets of dandi-archive | Pushing and releasing images to the worker apps (see [Version updates](#version-updates)) |
| `GITHUB_TOKEN` | GitHub Actions, for each run | The daily scan's run | Pushing images to GHCR (`packages: write`) |
| Sentry DSN | Terraform (`sentry.tf`) | The worker app's config vars | Sending error reports. Not a secret. |

The worker app has no database URL, no AWS credentials (it never signs a bucket request itself), no Django secret key, and no user account or API key on the archive.

**The worker token.** A long random string that Terraform generates once and sets on both apps, the same way it generates the archive's `DJANGO_SECRET_KEY`. Nobody handles it by hand. The archive checks it with a permission class of its own on the job API views only: it is not a user's API key, and the archive's other endpoints reject it. To rotate it, replace the Terraform resource (`terraform apply -replace=random_password.validation_worker_token`). Both apps restart with the new value, and a job in progress fails its next heartbeat and is retried.

**Embargoed files and records.** Embargoed objects in the bucket are readable only with credentials. For each embargoed blob in a job, the archive includes a presigned GET URL, valid for at least the job's time limit. For the record and provenance file, it includes presigned PUT URLs; for an embargoed Dandiset, the `embargoed=true` tag is part of the signed request, so the worker cannot write the record without it. A presigned URL lasts at most 7 days, which caps a job's time limit.

**What a compromised worker can do.** Validation runs in a subprocess that is started without the token in its environment. Still, a crafted file that takes over the subprocess may be able to read the parent process's memory, so the token should be treated as reachable. With it, an attacker can claim queued jobs and report results for them: they can read the files of the jobs they claim, including embargoed ones, and make drafts look valid or invalid. They cannot write anywhere in the bucket but those jobs' record paths, or reach anything else in the archive. Every stored result names the image digest that produced it, and staff can re-run a version code's results with `revalidate_content --force` (see [Management commands](trusted-content-validation-details.md#management-commands)).

# Heroku setup

Two new Heroku apps in the DANDI Heroku team, next to the archive's: one for production (`dandi-api`) and one for staging (`dandi-api-staging`), for example `dandi-validation` and `dandi-validation-staging`. Each:

- runs on the container stack, with one process type, `worker`, and no web process;
- needs no add-ons: no database and no broker, since the archive's summary table is the job queue;
- has three config vars: the archive's API URL, the worker token and a Sentry DSN;
- runs the image the daily scan releases (see [Version updates](#version-updates)); nothing is deployed to it by hand.

Both apps live in dandi-infrastructure's Terraform, next to the archive's.

<details>
<summary>Implementation</summary>

```hcl
resource "random_password" "validation_worker_token" {
  length  = 64
  special = false
}

resource "heroku_app" "validation_worker" {
  name   = "dandi-validation"
  region = "us"
  stack  = "container"

  organization {
    name = data.heroku_team.dandi.name
  }

  config_vars = {
    DANDI_API_URL = "https://api.dandiarchive.org"
    SENTRY_DSN    = data.sentry_key.this.dsn.public
  }
  sensitive_config_vars = {
    DANDI_VALIDATION_WORKER_TOKEN = random_password.validation_worker_token.result
  }
}
```

In the archive's `module "api_heroku"` in `terraform/api.tf`, add the same token to `sensitive_config_vars`:

```hcl
DJANGO_DANDI_VALIDATION_WORKER_TOKEN = random_password.validation_worker_token.result
```

Staging repeats both in `staging.tf`, with its own token and `https://api.sandbox.dandiarchive.org`.

- **Formation.** A `heroku_formation` for the `worker` process can only be created once a release defines that process type, so it is added after the daily scan's first release, at quantity 0. Its size comes from the pilot (`standard-2x` has only 1 GB of memory).
- **Sentry.** The worker can report to the archive's Sentry project, as above, or to a project of its own.

</details>

# Job API

The worker's only interface to the archive. The endpoints are part of dandi-archive, and authenticate with the worker token (see [Credentials and access](#credentials-and-access)).

| Method | Path | Purpose |
|---|---|---|
| `POST` | `/api/validation/jobs/claim/` | Claim the oldest queued job for the worker's version code; returns the job, or nothing |
| `POST` | `/api/validation/jobs/{id}/heartbeat/` | Keep a running job alive and report its progress (files done of total) |
| `POST` | `/api/validation/jobs/{id}/complete/` | Report the summary after uploading the record |
| `POST` | `/api/validation/jobs/{id}/fail/` | Report a run that could not complete |

**Claim.** The worker sends its version code. The archive marks the oldest queued job for that code as running, and returns the draft's stored fingerprint, its assets with URLs to read them from, and presigned upload URLs for the results. A queued job whose draft no longer has the job's fingerprint is marked `superseded`, and the next job is returned instead. Every claim also tells the archive which version code the worker runs (see [Version updates](#version-updates)).

<details>
<summary>Implementation</summary>

The claim runs in one transaction with `select_for_update(skip_locked=True)`. The job contains:
- the draft's stored fingerprint;
- each asset's path, size and `sha256`, with a direct S3 URL, never the API download URL. URLs for embargoed blobs are presigned, with an expiry at least as long as the job's time limit;
- the `identifier`, `name` and `description` for a minimal `dandiset.yaml`;
- presigned upload URLs for the record and its provenance file (see [Record storage](trusted-content-validation-details.md#record-storage)).

</details>

# Running a job

After claiming a job, the worker:

1. **Builds a DataLad dataset** in a temporary directory from the job, without downloading the files' contents.

   <details>
   <summary>Implementation</summary>

   - annex keys `SHA256E-s{size}--{sha256}{ext}` registered with `git annex fromkey` and `registerurl --batch`;
   - small text files (`dataset_description.json`, sidecar `.json`/`.tsv`, `README`, `.bidsignore`) downloaded and committed to git;
   - Zarr paths present, since an empty directory would be skipped;
   - a minimal `dandiset.yaml` with non-empty `identifier`, `name` and `description` and no `schemaVersion`;
   - no FUSE mount.

   </details>
2. **Validates** it with `dandi validate --missing-file-content=stream --min-severity INFO -f json_lines`, run through `datalad containers-run` and wrapped in `duct`, so the run is recorded in the dataset and its resource use is measured. Files are streamed through dandi-cli's datalad-fuse support ([dandi/dandi-cli#1955](https://github.com/dandi/dandi-cli/pull/1955), [#1956](https://github.com/dandi/dandi-cli/pull/1956)) instead of downloaded. This avoids most of the changes the BIDS validator and NWB Inspector would otherwise need to read files from anywhere but a filesystem (even a symlinked "mock" one, as DataLad creates).

   <details>
   <summary>Implementation</summary>

   - **`datalad containers-run`** records the run in the dataset: the command, the container and the outputs. It runs with `--explicit` and no `--input`, so nothing is fetched up front and files are streamed.
   - **In place.** The worker already runs inside the validator image, whether on a Heroku dyno or under Apptainer elsewhere (see [Running elsewhere](#running-elsewhere)). So the dataset registers the image with a call format of `{cmd}` and a small image file holding the image's GHCR reference and digest, and the command runs in place.
   - **`duct`** (con-duct) captures stdout, stderr and resource usage: peak memory, CPU and wall time (`info.json`, `usage.jsonl`).

   </details>
3. **Normalizes the results** into the record the archive expects (see [Validation results](trusted-content-validation-details.md#validation-results)). Infrastructure failures are retried and, if they persist, the job is reported as failed rather than counted as content errors.

   <details>
   <summary>Implementation</summary>

   This is the single list of workarounds for dandi-cli's current records (see [dandi-cli](trusted-content-validation-details.md#dandi-cli)):
   - make `path` relative to the Dandiset, and drop `dandiset_path` and `dataset_path`, which hold absolute temporary paths (NWB Inspector also sets them to the file's parent and grandparent directories instead of the Dandiset root);
   - strip URLs (presigned URLs carry credentials), drop `DANDI.FILE_CONTENT_STREAMED`, and group pynwb results under a fixed ID, since their IDs embed the error message;
   - exclude results for `dandiset.yaml`, since the archive validates metadata itself;
   - drop results for Zarr paths and paths inside them, which count as not checked (the Zarr placeholders would raise `zarr.missing_zarr_json`);
   - retry, with backoff, files whose results are streamed-read failures (their own ID; see [dandi-cli](trusted-content-validation-details.md#dandi-cli)) or `DANDI.FILE_CONTENT_MISSING`. Other `INTERNAL`-origin results, such as `pynwb.GENERIC` when pynwb can't read a corrupt file, count by their severity like any other result. If the retries keep failing, report the job as failed.

   </details>
4. **Reports.** It uploads the JSONL record and the provenance file to the presigned URLs, then calls the complete endpoint with the summary. Afterwards, it deletes the temporary dataset and dandi-cli's cache.

   <details>
   <summary>Implementation</summary>

   - The summary holds the counts by severity, the top issues, the checked and not-checked counts, duct's peak memory and wall time, and the image digest.
   - Throughout the run, the worker sends heartbeats with its progress (files done of total), which the archive stores on the row.

   </details>

# Worker process

- **Loop.** One process per dyno claims a job, runs it, reports it and repeats, sleeping briefly when nothing is queued. Capacity scales with the number of dynos.
- **Restarts.** Heroku restarts dynos at least daily and on every release. An interrupted job stops sending heartbeats and fails, and the archive retries it (see the job states under [Summary table](trusted-content-validation-details.md#summary-table)).
- **Time limit.** Each job has a time limit, after which it fails. The limit can't exceed 7 days, the longest a presigned URL for an embargoed file can last. How it relates to Heroku's daily restart is the "Large Dandisets" [open question](#open-questions).

<details>
<summary>Implementation</summary>

- **Code check.** At startup the worker derives its version code from the installed packages (`importlib.metadata`) and refuses to run if it differs from the code the image was built for.
- **Subprocess.** The worker runs validation as a subprocess, so `dandi validate -J` works and a crash or out-of-memory kill only ends that run. The subprocess doesn't receive the worker token.

</details>

# Validator image

The validator image holds the six validator packages and the tools the worker needs, built from a pixi lock that the daily scan resolves (see [Version updates](#version-updates)).

- **What's pinned.** The lock pins, with checksums:
  - the six validator packages from PyPI, with dandi's `datalad` extra (datalad-fuse with the remfile backend), which streaming requires;
  - Python, git and git-annex from conda-forge;
  - DataLad, datalad-container and con-duct (`duct`), which the worker uses to build the dataset and run validation (see [Running a job](#running-a-job)).

  git and git-annex therefore come from the lock, at exact versions, rather than from the base image's operating-system packages, which can change whenever the base image is rebuilt.
- **Lock kept with the image.** Each image carries its resolved `pixi.lock`, which is also attached to its GHCR entry, so the image itself records its environment.
- **Names.** GitHub Container Registry holds the canonical copy as `ghcr.io/dandi/dandi-validation:<version code>`, and the newest image is also tagged `latest`. The worker apps' Heroku registries don't keep version tags, so GHCR records which image produced each code.

<details>
<summary>Implementation</summary>

One shared `validators/Dockerfile` builds from the resolved `pixi.toml` and `pixi.lock` and has two stages:
- **Build:** the official pixi image on Ubuntu (`ghcr.io/prefix-dev/pixi:<pixi version>-noble`) runs `pixi install --locked`.
- **Runtime:** plain `ubuntu:24.04` receives only the installed environment, its `pixi.lock`, an activation script from `pixi shell-hook`, and the worker's small program (see [Worker process](#worker-process)), which doesn't import Django. pixi itself isn't needed at runtime.

Since the environment carries its own tools and libraries, the base image only has to provide the basics, such as glibc. Both base images are pinned by digest.

</details>

# Version updates

New validator versions are picked up automatically. Neither the validator versions nor the images are committed to any repository: dandi-archive holds only an unpinned [pixi](https://pixi.sh) manifest (`validators/pixi.toml`) listing the packages, and the Dockerfile.

1. **Daily scan.** A scheduled GitHub Actions workflow in dandi-archive runs once a day. It resolves the manifest with `pixi lock`, which picks the newest releases of the six validator packages that install together, and reads their versions from the lock.
2. **Version check.** Each version must be a plain release (see [Validator versions](trusted-content-validation-details.md#validator-versions)). If any isn't, the workflow fails with an error naming the package and version, and alerts.
3. **Only new versions.** The workflow computes the version code. If GHCR already has an image tagged with it and that image is released to the worker apps, nothing has changed and the workflow stops. If only the release is missing, for example because an earlier run failed after pushing, it releases the existing image.
4. **Build and test.** Otherwise it builds the image from the lock and runs a smoke test on a small fixture Dandiset.
5. **Push and release.** It pushes the image to GHCR tagged with the code and `latest`, then to the worker apps' Heroku registries, and releases it there (see [Credentials and access](#credentials-and-access) for the credentials each step uses).
6. **Target.** Workers report their image's version code with every claim, and the validation target is the most recently first-seen version code reported by a worker. "Newest" therefore means first seen, not highest version. Until a worker has reported a code, the feature is off: nothing is queued or stamped. The archive accepts only codes that parse and whose image exists in GHCR. Staff can override the target in Django admin (e.g. after rolling back an image), and it is exposed as `validation_target` on `/api/info/`.

<details>
<summary>Implementation</summary>

- **Immutable images.** An image is built only for a code GHCR doesn't have yet, and is never rebuilt, so one code always names one image. The other tools in the lock (git, git-annex, DataLad, datalad-container, con-duct) are re-resolved only when a new code is built. A fix to the worker program therefore ships with the next validator release.
- **Incompatible releases.** If the newest releases can't be installed together, the resolver falls back to the newest set that can, so the scan never builds a broken environment.
- **Releasing to Heroku.** With the existing `HEROKU_API_KEY`, the workflow logs in to `registry.heroku.com`, pushes the image as `registry.heroku.com/<app>/worker`, and runs `heroku container:release worker -a <app>` for each worker app.

</details>

# Running elsewhere

The same image runs outside Heroku, e.g. `apptainer run docker://ghcr.io/dandi/dandi-validation:<version code>` on HPC, in one of two ways:

- **Against the job API**, like the Heroku worker. That machine then holds a worker token (see [Credentials and access](#credentials-and-access)).
- **From a job file** built from the public API. It reports to no archive and sets no target, and needs no credentials. This is how the pilot measures cost (see [Rollout](#rollout)).

# Rollout

The worker's part in the [Proposed Rollout Order](trusted-content-validation.md#proposed-rollout-order), with the same numbering:

4. **dandi-infrastructure:** create both worker apps and their tokens, and set each token on its archive app (see [Heroku setup](#heroku-setup)). No formation yet.
5. **dandi-archive:** the job API, the worker program and the daily scan ship with the archive changes, including the worker's ability to run a job from a file. The scan's first run releases the first image to both worker apps; then add their formations, at quantity 0. With no dynos running, no target is set.
6. **Pilot:**
   - On staging, scale the worker to one dyno and test the whole flow: job API, worker start time, stamping and the banner.
   - For cost, run the released image outside the archive, from job files for a small, a BIDS and a large production Dandiset (see [Running elsewhere](#running-elsewhere)). Use duct's summaries to measure seconds per file, peak memory, bytes read, how long re-validating the largest Dandiset takes after a one-file change, and how that compares with Heroku's daily dyno restart. Then choose the dyno size and count.
7. **Shadow mode:** scale the production worker up. Its first claim sets the target.
8. **Sweep:** see the "Sweep capacity" [open question](#open-questions).

# Alternatives to consider

- **Validators inside the archive app.** Running the validators as a subprocess on a worker dyno of the archive's own app avoids a second app and the job API. But that dyno holds the database, bucket and Django credentials, and it must carry every validator environment.
- **A shim around the image in the archive's worker.** A small Python package, called from the archive's existing Celery tasks, could run the validator image (e.g. with Apptainer) instead of a separate app. It would keep the validator environments out of the archive's dependencies, but still run the parsers next to the archive's credentials, and whether Heroku dynos can run Apptainer at all is not yet known.
- **An external trusted runner (the previous design).** A runner on separate compute would validate the `dandisets/` DataLad clones and push summaries through a staff-only endpoint. It was not chosen because the backup lag adds publication latency and it cannot read embargoed content. The chosen design keeps its isolation, but takes its inputs from the archive.

# Open questions

1. **Sweep capacity.** Should workers on HPC, running the same image, join the worker app for the initial sweep? The sweep takes `files × seconds per file ÷ processes`: for example, 500k files at 30 seconds each is about 170 process-days, or about 11 days with 16 processes. Heroku's US region runs in AWS us-east-1, while the bucket is in us-east-2.
2. **Large Dandisets.** A run longer than a day cannot finish on Heroku, whose dynos restart daily. Options include sending large jobs to workers elsewhere (e.g. on HPC), a Heroku time limit under a day, and parallelism within a job. To be decided from the pilot.
3. **A new job API, or an existing one?** Could the worker claim and report jobs through an existing archive mechanism instead of four new endpoints?
4. **Embargoed drafts.** Leaving embargoed drafts out until they are unembargoed would remove the presigned read URLs and record tagging from the worker's access, at the cost of a validation wait right after unembargo (see [Publication latency](trusted-content-validation.md#publication-latency-accepted-trade-off)).
