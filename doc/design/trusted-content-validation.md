# Trusted Content Validation

Authors: Cody Baker

Status: proposal

This is the summary of the design. Two companion documents go into more depth:

- [Trusted Content Validation: Details](trusted-content-validation-details.md) specifies each change to dandi-schema, dandi-archive and dandi-cli.
- [Trusted Content Validation: Validation Worker](trusted-content-validation-worker.md) describes the worker that runs the validators, and how it is set up: its Heroku app, credentials, job API and container image.

This document and the details treat the worker as a black box. They assume only that it takes the validation jobs the archive queues, writes each run's full record to the archive bucket (see [Record storage](trusted-content-validation-details.md#record-storage)), and reports a summary of that record back to the archive.

# Contents

- [Terminology](#terminology)
- [Flow](#flow)
- [Overview](#overview)
  - [Goals](#goals)
  - [Summary](#summary)
- [Proposed solution](#proposed-solution)
  - [Schema strategies](#schema-strategies)
  - [Publication latency (accepted trade-off)](#publication-latency-accepted-trade-off)
  - [Old files vs. new checks (accepted trade-off)](#old-files-vs-new-checks-accepted-trade-off)
- [Proposed Rollout Order](#proposed-rollout-order)
- [Alternatives to consider](#alternatives-to-consider)
- [Open questions](#open-questions)

# Terminology

- **Validator versions:** the exact versions of the six packages that affect validation results: dandi, dandischema, nwbinspector, pynwb, hdmf and bids-validator-deno. For example (the versions here and below are illustrative):

  ```json
  {"dandi": "0.75.0", "dandischema": "0.12.0", "nwbinspector": "0.7.1", "pynwb": "3.1.0", "hdmf": "4.1.0", "bids-validator-deno": "2.1.0"}
  ```

- **Version code:** a short, readable string form of validator versions: each package's one-letter code followed by its version, written one after another without separators. For the map above: `d0.75.0s0.12.0n0.7.1p3.1.0h4.1.0b2.1.0`. It names the validator image the worker runs, and is part of each record's path in the bucket (see [Validator versions](trusted-content-validation-details.md#validator-versions) for the exact format).
- **Worker:** the service that runs the validators for the archive, kept apart from the archive's database and credentials (see [Validation Worker](trusted-content-validation-worker.md)).
- **Validation job:** a request, queued by the archive, to validate one draft's current files with one version code.
- **Record:** the full output of one validation run, listing every error, warning and hint, stored in the archive bucket with its provenance. A summary of it goes in the database.
- **Validation target:** the version code new validations use: the newest one the worker runs (see [Version updates](trusted-content-validation-worker.md#version-updates)).
- **Required versions:** the version code a draft must be validated with: the validation target at the draft's last file change (see [Required versions](trusted-content-validation-details.md#required-versions)).
- **Content fingerprint:** a hash of the files a version contains, updated in constant time whenever an asset is added, removed or replaced (see [Content fingerprint](trusted-content-validation-details.md#content-fingerprint)).
- **Annotation records:** a read-only list, `annotationRecords`, that the archive sets in a version's metadata. Each entry is a kind of `AnnotationRecord` (see [dandi-schema](trusted-content-validation-details.md#dandi-schema)).
- **`ValidationRecord`:** the annotation record for content validation. It holds `validatorVersions` (the draft's required versions) and `validationSummary`, the number of `ERROR`, `WARNING` and `INFO` results, which is empty until a validation with those versions has completed. It summarizes a record and is not the record itself.
- **Gating and shadow mode:** with gating on, the archive blocks publication unless the validation passed. With the worker running and gating off (shadow mode), results and the banner appear, but publication is not gated.

# Flow

How a change to a draft's files flows through the system. How new validator releases reach the worker is described under [Version updates](trusted-content-validation-worker.md#version-updates).

```mermaid
flowchart TD
    subgraph archive["dandi-archive"]
        A1["Owner adds, removes or replaces assets"] --> A2["Record the new content and move the draft to the validation target"]
        A2 --> A3["Queue a validation job once every file's checksum is known"]
        M1["Owner edits metadata only"] --> M2["Content unchanged: keep the required versions and result"]
        T["Validation target: the newest version code the worker runs"]
        A7["Store the result and set the ValidationRecord in the draft's metadata"] --> A8{"Summary not empty and no ERROR?"}
        M2 --> A8
        A8 -- yes --> A9["Publishing allowed"]
        A8 -- "failed or not completed yet" --> A10["Publishing blocked; banner shows the status"]
    end

    subgraph worker["Validation worker (see the Validation Worker document)"]
        W1["Take a queued job"] --> W2["Validate the whole Dandiset with dandi validate"]
        W2 --> W3["Write the full record to the archive bucket and report a summary"]
    end

    W1 -. reports its version code .-> T
    T --> A2
    A3 --> W1
    W3 --> A7
```

# Overview

## Goals

- A Dandiset version cannot be published unless a trusted validation record for its current content contains no errors.
- The record must come from an exact, known set of validator versions:
  - **Drafts:** the validation target at the draft's last file change (an asset added, removed or replaced). Metadata-only changes, including to Dandisets already published, don't move it.
  - **Published versions:** the set frozen at publication, which is only possible if the version was valid then, so later validator releases never make them invalid.
- Errors and warnings are shown to everyone in a banner on the Dandiset landing page ([#1486](https://github.com/dandi/dandi-archive/issues/1486)). Warnings do not block publication but reflect overall quality. Only `ERROR` results block (see [Validation results](trusted-content-validation-details.md#validation-results)).

## Summary

Today the archive only validates simple asset-level metadata: each Asset's metadata is compared against the `PublishedAsset` schema, and the draft Version's metadata against the `PublishedDandiset` schema (see [Current state](trusted-content-validation-details.md#current-state)).

The archive backend does not run the validators that check the *contents* of files nor the *layout* of datasets: NWB Inspector, PyNWB validation, BIDS validator, or even the ad-hoc DANDI layout enforced by CLI command `dandi validate`. As a result, Dandisets with invalid NWB files or BIDS/DANDI layouts can be published (e.g. [#2412](https://github.com/dandi/dandi-archive/issues/2412)).

The separate dandi-validations project already runs these validators outside the archive, and full reports are available for the majority of Dandisets on its [dashboard](https://dandi-validations.github.io/dandi-validations-dashboard). Those reports are not tied to the archive, so they cannot gate publication.

This document proposes running `dandi validate` over every draft Dandiset in a dedicated validation worker, separate from the archive's own app. After a draft's asset manifests are written, the archive queues a job. The worker validates the whole Dandiset, streaming files instead of downloading them, writes the full record to the archive bucket, and reports a summary back. How the worker is built, deployed and given access is described in [Validation Worker](trusted-content-validation-worker.md).

- **Results:** each draft Dandiset's metadata gets a `ValidationRecord` in a new list of annotation records. It holds the exact validator versions its result must come from (generally the latest at the time of its last file change), and a summary that counts the `ERROR`, `WARNING` and `INFO` results of the validation with them. A fuller summary of each result goes in a new table, and the full record (every error, warning and hint, as JSON) goes in the archive bucket.
- **Gating:** the archive blocks publication unless that summary is not empty (the validation has completed) and counts no `ERROR`.

The changes in each repository can be summarized as:

| Repository | Change |
|---|---|
| [dandi-schema](trusted-content-validation-details.md#dandi-schema) | A generic `AnnotationRecord` model, a `ValidationRecord` kind of it, one read-only `Dandiset` field listing such records, and one publication rule (proposed in [dandi/dandi-schema#465](https://github.com/dandi/dandi-schema/pull/465)) |
| [dandi-archive](trusted-content-validation-details.md#dandi-archive) | One table, a reconciler task, new `Version` columns with a one-off backfill, a few lines in draft validation and publishing, `/versions/{version}/info/` fields, a banner, a daily check |
| [dandi-infrastructure](trusted-content-validation-details.md#dandi-infrastructure) | One config var on the archive app |
| [dandi-cli](trusted-content-validation-details.md#dandi-cli) | A release with the streaming stack and small fixes |
| [datalad-fuse](trusted-content-validation-details.md#dandi-cli) | A release with the remfile backend, so dandi-cli can depend on it |
| [Validation worker](trusted-content-validation-worker.md) | A job API and the worker's container image with its daily build in dandi-archive, and a new Heroku app in dandi-infrastructure |

# Proposed solution

The main decisions are:

- **Gating through the schema.** dandischema gains one read-only `Dandiset` field, `annotationRecords`, a list of generic annotation records. The archive adds a `ValidationRecord` to it, with the required versions and a `validationSummary`. dandischema's publication check rejects a `ValidationRecord` whose summary is empty or counts an `ERROR`, so the archive's existing publish gating blocks publication without a new check in the publish service (see [dandi-schema](trusted-content-validation-details.md#dandi-schema) and [Stamping](trusted-content-validation-details.md#stamping)).
- **An isolated worker.** The validators run in a separate worker that holds no database, bucket or Django credentials. Everything it needs comes with each job (see [Validation Worker](trusted-content-validation-worker.md)).
- **Automatic validator updates.** No validator version is committed anywhere. New releases are picked up automatically, and the archive targets the newest version code the worker runs (see [Version updates](trusted-content-validation-worker.md#version-updates)).
- **Whole-Dandiset runs.** A file's result can depend on other files, so results aren't cached from one job to the next, and every run validates the whole Dandiset (see [No caching across jobs](trusted-content-validation-details.md#no-caching-across-jobs)).
- **Results tied to content.** Each result is stored with the content fingerprint and version code it was produced for, so a draft is validated again only when its files change (see [Content fingerprint](trusted-content-validation-details.md#content-fingerprint) and [Required versions](trusted-content-validation-details.md#required-versions)).
- **Everything kept.** Summary rows and bucket records are never deleted, and each run keeps its own record (see [Summary table](trusted-content-validation-details.md#summary-table) and [Record storage](trusted-content-validation-details.md#record-storage)).
- **What owners see.** After a file change, the landing page shows that validation is queued or running, with its progress. Once gating is on, publishing waits for the result: a pass enables it, and errors block it. Errors and warnings are counted in a banner and listed in the existing validation dialog, and fixing the files starts a new run. Metadata-only edits keep the existing result and start no run. If a run cannot complete, staff are notified and can re-run it, or override a result they judge a false positive, which updates the draft's status (see [Frontend](trusted-content-validation-details.md#frontend) and [Management commands](trusted-content-validation-details.md#management-commands)).

## Schema strategies

The current proposal is the annotation record ([dandi/dandi-schema#465](https://github.com/dandi/dandi-schema/pull/465)). It replaces two earlier strategies:

| | Annotation record ([#465](https://github.com/dandi/dandi-schema/pull/465)) | Content validation fields ([#456](https://github.com/dandi/dandi-schema/pull/456)) | Validation record path ([#458](https://github.com/dandi/dandi-schema/pull/458), closed) |
|---|---|---|---|
| **Schema** | A generic list of annotation records, with a `ValidationRecord` that holds the required versions and the counts of `ERROR`, `WARNING` and `INFO` results | A `ValidatorVersions` model and three fields: the required versions, and whether a validation with them completed and passed | One field: the bucket key or prefix of the record for the required version code and content fingerprint |
| **Gating** | A schema publication rule on the summary: not empty and no `ERROR` | A schema publication rule on the two booleans | A new publish check in the archive, which blocks publishing if no record exists at the path or the record has errors |
| **Source of truth** | Counts the archive stamps into metadata from its summary table | Booleans the archive stamps into metadata from its summary table | The record itself |
| **Validator updates** | The archive re-stamps the required versions | The archive re-stamps the required versions | The archive updates the path for all drafts in one operation |

The rest of this document describes the annotation record. [Earlier strategies](trusted-content-validation-details.md#earlier-strategies) says how it relates to the other two.

## Publication latency (accepted trade-off)

After a content change, the owner can publish only once the worker has validated the new content: the queue wait plus a full validation of the Dandiset. Embargoed drafts are validated too, and their record carries over at unembargo because the fingerprint doesn't change, so publishing right after unembargo is not delayed. This delay is accepted in exchange for publishing only validated content.

Because every run validates the whole Dandiset, adding one file to a very large Dandiset means re-validating all of it. The pilot measures how long that takes (see the "Large Dandisets" [open question](trusted-content-validation-worker.md#open-questions) of the worker).

To notice a stalled worker, a daily email tells developers about every draft that has waited more than three days for a result (see [Monitoring](trusted-content-validation-details.md#monitoring)).

## Old files vs. new checks (accepted trade-off)

Once a draft's files change, the whole Dandiset is validated with the latest validation target, so files carried over from earlier releases are re-checked with the latest validators. A small content change, such as adding one file, could therefore be blocked by a check that did not exist when the other files were published. This is accepted, because it means content and structure enhancements go hand-in-hand. Metadata-only changes are unaffected (see [Required versions](trusted-content-validation-details.md#required-versions)).

# Proposed Rollout Order

[Rollout details](trusted-content-validation-details.md#rollout-details) gives the specifics of each step, and the worker's [Rollout](trusted-content-validation-worker.md#rollout) its part in them.

1. **dandi-schema:** merge the [annotation records](#schema-strategies) into `master`, then release them.
2. **datalad-fuse:** release the remfile backend.
3. **dandi-cli:** release the streaming stack and fixes.
4. **dandi-infrastructure:** add the worker app, with no dynos running yet, staging first.
5. **dandi-archive:** ship the archive changes, the job API and the daily version scan, with gating off.
6. **Pilot:** test the whole flow on staging, and measure the cost on a small, a BIDS and a large production Dandiset by running the image outside the archive. Then choose the worker's dyno size and count.
7. **Shadow mode:** start the production worker. Its first claim sets the target and queues every draft, which starts step 8.
8. **Sweep** every draft (see the "Sweep capacity" [open question](trusted-content-validation-worker.md#open-questions) of the worker).
9. **Review:** when the majority of records are available, review them for accuracy and summarize potential effects and performance.
10. **Turn gating on**, after telling the owners whose drafts the review found would be blocked.

# Alternatives to consider

- **A dedicated publish check in the archive instead of a schema rule.** This would need changes to `Version.publishable` and `_lock_dandiset_for_publishing`, a new exception, and frontend gating, all of which the schema rule reuses. The schema rule also makes the requirement visible to anyone validating DANDI metadata.
- **One tri-state field, or two booleans, instead of a summary.** An earlier draft had a single `validatedBy` field: `null` when no validation had completed, `false` when it failed and `true` when it passed. A later one had two booleans that were never `null` (see [Schema strategies](#schema-strategies)). The `validationSummary` says the same with its counts: empty means not completed, and no `ERROR` means passed.
- **Store full records in the archive database.** They are large, and it would tie the archive to dandi-cli's record model, which rejects unknown enum values.
- **A richer provenance object**, e.g. a `ValidationActivity(Activity)` with `Software` entries in `wasAssociatedWith`, mirroring `publishedBy: PublishActivity`. It is more expressive, but the flat `ValidatorVersions` object and the summary counts are simpler to look up and to enforce in `check_publication_status`.

Alternatives for where and how the validators run are discussed in the worker's [Alternatives to consider](trusted-content-validation-worker.md#alternatives-to-consider).

# Open questions

1. **Retry thresholds.** How many retries, and how much backoff, before a run is marked failed?
2. **Zarr.** Every asset should be NWB or BIDS, and either can be stored as Zarr. Zarr-backed assets are reported as "not checked" for now, and Dandisets containing Zarr [can't be published](https://github.com/dandi/dandi-archive/blob/4f7637d7ef1f61a237a937c2f7f4eff6c4d16fd1/dandiapi/api/services/publish/__init__.py#L64-L65) today. Should validation include them? Including them would also require adding each Zarr's checksum to the version's asset listings.
3. **Overridden results.** The publication rule reads only `validationSummary`, so a result that staff override as passing is stamped with 0 `ERROR` (see [Stamping](trusted-content-validation-details.md#stamping)). Should the `ValidationRecord` say that it was overridden?
4. **Source of a record.** A `ValidationRecord` could also name who produced it, such as the uploader or the archive, so the two can be compared. Publication would then be gated only on the archive's record. Should it be added now or later?

Questions about the worker's capacity, long runs and access are in the worker's [Open questions](trusted-content-validation-worker.md#open-questions).
