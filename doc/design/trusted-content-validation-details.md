# Trusted Content Validation: Details

Authors: Cody Baker

Status: proposal

This document specifies the changes proposed in [Trusted Content Validation](trusted-content-validation.md), which gives the goals, terminology, flow and trade-offs.

The worker that runs the validators, and how it is set up, are described in [Trusted Content Validation: Validation Worker](trusted-content-validation-worker.md). Here it is a black box that takes queued jobs, writes each record to the bucket (see [Record storage](#record-storage)) and reports a summary of it (see [Validation results](#validation-results)).

# Contents

- [Current state](#current-state)
- [Validator versions](#validator-versions)
- [Proposed solution](#proposed-solution)
  - [dandi-schema](#dandi-schema)
    - [Alternative: a validation record path](#alternative-a-validation-record-path)
  - [dandi-archive](#dandi-archive)
    - [Content fingerprint](#content-fingerprint)
    - [Required versions](#required-versions)
    - [No caching across jobs](#no-caching-across-jobs)
    - [Settings](#settings)
    - [Summary table](#summary-table)
    - [Triggering](#triggering)
    - [Validation results](#validation-results)
    - [Record storage](#record-storage)
    - [Stamping](#stamping)
    - [Publication](#publication)
    - [Read API](#read-api)
    - [Frontend](#frontend)
    - [Search](#search)
    - [Management commands](#management-commands)
    - [Monitoring](#monitoring)
  - [dandi-infrastructure](#dandi-infrastructure)
  - [dandi-cli](#dandi-cli)
- [Lifecycles](#lifecycles)
- [Rollout details](#rollout-details)

# Current state

These are the parts of the archive this design builds on. Links point to dandi-archive and dandi-infrastructure `master` at the time of writing.

- **Version status and publishing.** [`Version.status`](https://github.com/dandi/dandi-archive/blob/4f7637d7ef1f61a237a937c2f7f4eff6c4d16fd1/dandiapi/api/models/version.py#L57) reflects *Dandiset metadata* validation only. [`Version.publishable`](https://github.com/dandi/dandi-archive/blob/4f7637d7ef1f61a237a937c2f7f4eff6c4d16fd1/dandiapi/api/models/version.py#L93-L102) requires `status == VALID` and every asset `VALID`, and [`_lock_dandiset_for_publishing`](https://github.com/dandi/dandi-archive/blob/4f7637d7ef1f61a237a937c2f7f4eff6c4d16fd1/dandiapi/api/services/publish/__init__.py#L67) refuses to publish otherwise.
- **Draft validation is publish-time validation.** [`validate_version_metadata`](https://github.com/dandi/dandi-archive/blob/4f7637d7ef1f61a237a937c2f7f4eff6c4d16fd1/dandiapi/api/services/metadata/__init__.py#L119) does three things:
  - it [builds](https://github.com/dandi/dandi-archive/blob/4f7637d7ef1f61a237a937c2f7f4eff6c4d16fd1/dandiapi/api/services/metadata/__init__.py#L127) the would-be published metadata with [`_build_publishable_version_from_draft`](https://github.com/dandi/dandi-archive/blob/4f7637d7ef1f61a237a937c2f7f4eff6c4d16fd1/dandiapi/api/services/publish/__init__.py#L91-L115), which injects `datePublished` and `publishedBy`;
  - it [validates](https://github.com/dandi/dandi-archive/blob/4f7637d7ef1f61a237a937c2f7f4eff6c4d16fd1/dandiapi/api/services/metadata/__init__.py#L154-L158) that metadata against `PublishedDandiset`;
  - it [stores](https://github.com/dandi/dandi-archive/blob/4f7637d7ef1f61a237a937c2f7f4eff6c4d16fd1/dandiapi/api/services/metadata/__init__.py#L200) the outcome in `Version.status` / `Version.validation_errors`.

  Any rule dandischema enforces on *published* Dandisets therefore already marks the draft `INVALID`. That blocks re-publishing at a later time, and the UI shows the error in its existing validation dialog.
- **When validation runs.** Every change to a draft sets it to `PENDING`: [adding](https://github.com/dandi/dandi-archive/blob/4f7637d7ef1f61a237a937c2f7f4eff6c4d16fd1/dandiapi/api/services/asset/__init__.py#L83-L85) or [removing](https://github.com/dandi/dandi-archive/blob/4f7637d7ef1f61a237a937c2f7f4eff6c4d16fd1/dandiapi/api/services/asset/__init__.py#L96-L98) assets, [editing metadata](https://github.com/dandi/dandi-archive/blob/4f7637d7ef1f61a237a937c2f7f4eff6c4d16fd1/dandiapi/api/views/version.py#L126), [unembargoing](https://github.com/dandi/dandi-archive/blob/4f7637d7ef1f61a237a937c2f7f4eff6c4d16fd1/dandiapi/api/services/embargo/__init__.py#L71) and [Zarr ingestion](https://github.com/dandi/dandi-archive/blob/4f7637d7ef1f61a237a937c2f7f4eff6c4d16fd1/dandiapi/zarr/tasks/__init__.py#L89-L91). A beat job, [`validate_draft_version_metadata`](https://github.com/dandi/dandi-archive/blob/4f7637d7ef1f61a237a937c2f7f4eff6c4d16fd1/dandiapi/api/tasks/scheduled.py#L91-L107), runs every [`DANDI_VALIDATION_JOB_INTERVAL`](https://github.com/dandi/dandi-archive/blob/4f7637d7ef1f61a237a937c2f7f4eff6c4d16fd1/dandiapi/settings/base.py#L219) seconds and queues metadata validation, the assets summary, and `write_manifest_files` for it. Publishing also [writes manifests](https://github.com/dandi/dandi-archive/blob/4f7637d7ef1f61a237a937c2f7f4eff6c4d16fd1/dandiapi/api/services/publish/__init__.py#L208) for the new published version.
- **Checksums arrive later.** A new blob's `sha256` is computed later by [`calculate_sha256`](https://github.com/dandi/dandi-archive/blob/4f7637d7ef1f61a237a937c2f7f4eff6c4d16fd1/dandiapi/api/tasks/__init__.py#L36-L43) on the [`checksum-worker`](https://github.com/dandi/dandi-archive/blob/4f7637d7ef1f61a237a937c2f7f4eff6c4d16fd1/Procfile#L11) dyno, and asset validation [waits for it](https://github.com/dandi/dandi-archive/blob/4f7637d7ef1f61a237a937c2f7f4eff6c4d16fd1/dandiapi/api/tasks/scheduled.py#L68-L78). When the asset then validates, the draft's `modified` [is bumped](https://github.com/dandi/dandi-archive/blob/4f7637d7ef1f61a237a937c2f7f4eff6c4d16fd1/dandiapi/api/services/metadata/__init__.py#L86), but the draft is not set back to `PENDING`.
- **Publishing copies the draft's metadata.** `_build_publishable_version_from_draft` [deep-copies](https://github.com/dandi/dandi-archive/blob/4f7637d7ef1f61a237a937c2f7f4eff6c4d16fd1/dandiapi/api/services/publish/__init__.py#L93) the draft's metadata into the new published Version. Published metadata is immutable.
- **External validation reports.** The dandi-validations project runs the content validators outside the archive, and full reports are available for the majority of Dandisets on its [dashboard](https://dandi-validations.github.io/dandi-validations-dashboard). The archive does not read them, and they do not affect `Version.status` or publishing.
- **Server-computed fields** such as `assetsSummary` are removed from user-supplied metadata by [`Version.strip_metadata`](https://github.com/dandi/dandi-archive/blob/4f7637d7ef1f61a237a937c2f7f4eff6c4d16fd1/dandiapi/api/models/version.py#L185-L201).
- **Dynos.** The [`Procfile`](https://github.com/dandi/dandi-archive/blob/4f7637d7ef1f61a237a937c2f7f4eff6c4d16fd1/Procfile) defines [`web`](https://github.com/dandi/dandi-archive/blob/4f7637d7ef1f61a237a937c2f7f4eff6c4d16fd1/Procfile#L2), [`worker`](https://github.com/dandi/dandi-archive/blob/4f7637d7ef1f61a237a937c2f7f4eff6c4d16fd1/Procfile#L4-L9) (the default queue, which also runs beat, so its tasks must stay lightweight) and [`checksum-worker`](https://github.com/dandi/dandi-archive/blob/4f7637d7ef1f61a237a937c2f7f4eff6c4d16fd1/Procfile#L10-L11).
- **Bucket.** Objects are [publicly readable](https://github.com/dandi/dandi-infrastructure/blob/6b79cf5a76ffd776b9d553d61ac5b9366ce3d39c/terraform/modules/dandiset_bucket/main.tf#L144-L159) except [those tagged `embargoed=true`](https://github.com/dandi/dandi-infrastructure/blob/6b79cf5a76ffd776b9d553d61ac5b9366ce3d39c/terraform/modules/dandiset_bucket/main.tf#L161-L186), and the archive's IAM user [can read embargoed objects too](https://github.com/dandi/dandi-infrastructure/blob/6b79cf5a76ffd776b9d553d61ac5b9366ce3d39c/terraform/modules/dandiset_bucket/main.tf#L178-L185). Under `dandisets/`, a [lifecycle rule](https://github.com/dandi/dandi-infrastructure/blob/6b79cf5a76ffd776b9d553d61ac5b9366ce3d39c/terraform/modules/dandiset_bucket/main.tf#L309-L323) keeps only the newest noncurrent version of each object and deletes older ones after a day.

# Validator versions

[Terminology](trusted-content-validation.md#terminology) defines validator versions and the version code.

- **Keys:** plain distribution names, and all six are always present.
- **Source:** all six versions are read from the validator image that produced the record (see [Validator image](trusted-content-validation-worker.md#validator-image)). `dandischema` here is that image's dandischema, not the archive's own dandischema library or the metadata's `schemaVersion`.
- **Sanity check:** every result whose origin is one of these validators carries the image's version of it as `origin.validator_version`. hdmf produces no results of its own, so its version is recorded alongside pynwb's (see [dandi-cli](#dandi-cli)).
- **Order:** a version code lists the packages in the fixed order of `VALIDATOR_CODES` below, so equal maps always give identical codes.
- **Plain releases only:** every version must be a proper semver `MAJOR.MINOR.PATCH` release made only of digits and periods (e.g. `0.75.0`). dandischema's `ValidatorVersions` requires the same of each version it holds (see [dandi-schema](#dandi-schema)), so metadata can only ever name such versions. The archive checks them earlier, when it builds or parses a version code, so a code that breaks the rule is refused before it is used anywhere. Since a version is only digits and periods, each one-letter code marks where the next entry starts, so a code is unambiguous without separators. Anything else, such as a pre-release, dev or local version (e.g. `1.0rc1`, `0.75.0+12.gabc`) or a different number of parts, is rejected by the archive with an error naming the package and version.

<details>
<summary>Implementation</summary>

A dependency-free module in dandi-archive, used by both the archive and the worker image, holds the code table and two helpers that build and parse version codes:

```python
#: One-letter code of each validator distribution in a version code, in the code's order
VALIDATOR_CODES = {
    "dandi": "d",
    "dandischema": "s",
    "nwbinspector": "n",
    "pynwb": "p",
    "hdmf": "h",
    "bids-validator-deno": "b",
}
```

- **Building** a code from resolved versions checks each version against `^\d+\.\d+\.\d+$`.
- **Parsing** a code requires exactly the six entries, in table order: `d(\d+\.\d+\.\d+)s(\d+\.\d+\.\d+)n(\d+\.\d+\.\d+)p(\d+\.\d+\.\d+)h(\d+\.\d+\.\d+)b(\d+\.\d+\.\d+)`.
- Both raise an error naming the package and version that doesn't match.

</details>

# Proposed solution

## dandi-schema

Two strategies for the schema change are open, and the team needs to choose one (see [Alternative: a validation record path](#alternative-a-validation-record-path)). The rest of this document describes the first, which is the current proposal.

Add a `ValidatorVersions` model and three read-only fields to `Dandiset`, all set only by the archive ([dandi/dandi-schema#455](https://github.com/dandi/dandi-schema/pull/455)):

- **`validationRequiredVersions`:** the exact validator versions whose validation of the version's contents decides whether it can be published. It also acts as the switch for the rules below: the archive leaves it unset unless gating is on, so they change nothing for other archive instances or for already-published metadata.
- **`contentValidationCompleted`:** whether a validation record with exactly those versions has completed for the version's current contents.
- **`contentValidationPassed`:** whether that completed validation record found no `ERROR` or `CRITICAL` results.

`ValidatorVersions` has one required field per validator package: `dandi`, `dandischema`, `nwbinspector`, `pynwb`, `hdmf` and `bidsValidatorDeno`. A set of required versions therefore always names all six, and nothing else:

- **Plain releases only.** Each version must match `MAJOR.MINOR.PATCH`, reusing dandischema's `VERSION_NUM_PATTERN` (`\d+\.\d+\.\d+`), so pre-release, post-release and local versions are rejected (see [Validator versions](#validator-versions)).
- **No unknown validators.** Any other key is a validation error rather than being dropped, and the JSON schema sets `additionalProperties` to `false`.
- **String form.** `str()` of a `ValidatorVersions` lists its versions as `name==version` pairs, which the publication error below uses.

<details>
<summary>Implementation</summary>

```python
class ValidatorVersions(DandiBaseModel):
    """Exact versions of the validators that together identify a content validation

    Each version is a plain ``MAJOR.MINOR.PATCH`` release, as installed in the
    validation environment.
    """

    model_config = ConfigDict(extra="forbid")

    dandi: str = Field(
        pattern=rf"^{VERSION_NUM_PATTERN}$",
        title="dandi-cli version",
        description="Exact version of dandi-cli, which runs the validators and "
        "checks the DANDI layout.",
        json_schema_extra={"readOnly": True},
    )
    dandischema: str = Field(
        pattern=rf"^{VERSION_NUM_PATTERN}$",
        title="dandischema version",
        description="Exact version of the dandischema package.",
        json_schema_extra={"readOnly": True},
    )
    nwbinspector: str = Field(
        pattern=rf"^{VERSION_NUM_PATTERN}$",
        title="NWB Inspector version",
        description="Exact version of the NWB Inspector.",
        json_schema_extra={"readOnly": True},
    )
    pynwb: str = Field(
        pattern=rf"^{VERSION_NUM_PATTERN}$",
        title="PyNWB version",
        description="Exact version of PyNWB.",
        json_schema_extra={"readOnly": True},
    )
    hdmf: str = Field(
        pattern=rf"^{VERSION_NUM_PATTERN}$",
        title="HDMF version",
        description="Exact version of HDMF, which PyNWB validation runs on.",
        json_schema_extra={"readOnly": True},
    )
    bidsValidatorDeno: str = Field(
        pattern=rf"^{VERSION_NUM_PATTERN}$",
        title="BIDS validator version",
        description="Exact version of bids-validator-deno.",
        json_schema_extra={"readOnly": True},
    )
    schemaKey: Literal["ValidatorVersions"] = Field(
        "ValidatorVersions", validate_default=True, json_schema_extra={"readOnly": True}
    )

    _ldmeta = {
        "rdfs:subClassOf": ["prov:Entity"],
        "nskey": DANDI_NSKEY,
    }

    def __str__(self) -> str:
        validators = [
            name
            for name in type(self).model_fields
            if name not in DandiBaseModel.model_fields
        ]
        versions = ", ".join(f"{name}=={getattr(self, name)}" for name in validators)
        return versions


class Dandiset(CommonModel):
    ...
    # Set at time of Dandiset creation; draft versions updated periodically across the archive
    validationRequiredVersions: Optional[ValidatorVersions] = Field(
        None,
        title="Validator versions required for content validation",
        description="Exact validator versions whose validation of this version's contents "
        "determines whether it can be published. Unset if content validation is not required.",
        json_schema_extra={"readOnly": True, "nskey": DANDI_NSKEY},
    )
    contentValidationCompleted: bool = Field(
        False,
        title="Content validation completed",
        description="Whether a validation record for this version's contents with exactly "
        "validationRequiredVersions has completed.",
        json_schema_extra={"readOnly": True, "nskey": DANDI_NSKEY},
    )
    contentValidationPassed: bool = Field(
        False,
        title="Content validation passed",
        description="Whether the completed validation record for this version's contents "
        "found no errors.",
        json_schema_extra={"readOnly": True, "nskey": DANDI_NSKEY},
    )
```

The booleans default to `false` instead of being required with no default, which would make every existing draft and published record invalid, and break every `Dandiset(...)` call in the archive and dandi-cli.

</details>

The booleans are never `null`, and together they have three states:

| `contentValidationCompleted` | `contentValidationPassed` | Meaning |
|---|---|---|
| `false` | `false` | Not completed: no complete record exists yet for the current content. This covers queued and running validation, and runs that could not complete. |
| `true` | `false` | Failed: the record has at least one `ERROR` or `CRITICAL` result. |
| `true` | `true` | Passed. |

A new `check_content_validation` validator rejects the fourth combination (passed but not completed), and a completed validation without `validationRequiredVersions`.

Extend `Dandiset.check_publication_status` so that a published Dandiset with `validationRequiredVersions` set must have both booleans `true`. The error is reported against the boolean that is `false`, and names the required versions, for example:

> contentValidationPassed is false: content validation with dandi==0.75.0, dandischema==0.12.0, nwbinspector==0.7.1, pynwb==3.1.0, hdmf==4.1.0, bidsValidatorDeno==2.1.0 found errors, and it must pass before publishing

When `contentValidationCompleted` is `false`, the error is reported against it instead, and says that content validation "has not completed for the current files".

<details>
<summary>Implementation</summary>

Inside the branch for published Dandisets (the one where `datePublished` is set):

```python
requires_validation = self.validationRequiredVersions is not None
if requires_validation and not self.contentValidationCompleted:
    err(
        "contentValidationCompleted",
        f"contentValidationCompleted is false: content validation with "
        f"{self.validationRequiredVersions} has not completed for the "
        f"current files, and it must pass before publishing",
    )
elif requires_validation and not self.contentValidationPassed:
    err(
        "contentValidationPassed",
        f"contentValidationPassed is false: content validation with "
        f"{self.validationRequiredVersions} found errors, and it must "
        f"pass before publishing",
    )
```

The `elif` relies on `check_content_validation`: a validation that passed has always completed. The messages follow the shape of the existing ones (e.g. "publishedBy is required for a published Dandiset").

</details>

The fields go into schema version 0.8.1 (`DANDI_SCHEMA_VERSION`), which is not released yet, so they need no version bump of their own.

<details>
<summary>Implementation</summary>

`migrate()` drops the three fields when downgrading below 0.8.1, even when they are set (`LOSSY_DOWNGRADES`): the archive derives them, and re-stamps them anyway.

</details>

### Alternative: a validation record path

The competing strategy adds a single read-only `Dandiset` field instead, set only by the archive ([dandi/dandi-schema#458](https://github.com/dandi/dandi-schema/pull/458)):

- **`validationRecordPath`:** the object key or prefix, in the archive bucket, of the content validation record of the version's files. It is a plain string, so it stays valid across instances that use different buckets.

How the archive would use it:

- **The path encodes the validation environment.** It would point at the record prefix for the required version code and content fingerprint, `dandisets/{id}/validation/{code}/{fingerprint}/` (see [Record storage](#record-storage)). When the validation target changes, the archive updates the path of every draft in one operation.
- **No record means not validated.** If no record exists at the path, the version cannot be published.
- **The record decides the result.** If a record exists, the archive reads it, and allows publishing only if it has no `ERROR` or `CRITICAL` results.

Compared with the three fields:

- **Smaller schema.** No `ValidatorVersions` model, no booleans and no publication rule. The versions remain readable from the version code in the path.
- **Gating moves to the archive.** The schema cannot read the bucket, so it cannot enforce the result. The archive needs the dedicated publish check listed under the summary's [Alternatives to consider](trusted-content-validation.md#alternatives-to-consider), instead of the schema rule and [Stamping](#stamping)'s reuse of draft validation.
- **The record is the source of truth.** No booleans are copied into metadata that could fall out of step with the record. Checking a version means reading its record.

The field also goes into the unreleased 0.8.1, and `migrate()` drops it when downgrading below that.

## dandi-archive

### Content fingerprint

The fingerprint is a dataset-level checksum of the version's `(path, digest)` pairs. `digest` is the blob's DANDI etag (`AssetBlob.etag`) or the Zarr checksum (`ZarrArchive.checksum`). Zarr assets are included because layout and BIDS checks still see their paths, even though their content is not checked. Dandiset-level metadata is excluded, because the archive already validates it independently.

- **Updated in O(1).** The fingerprint is a multiset hash, so each asset change updates it in constant time instead of rehashing every asset.
- **Pairing.** Each result is stored with the fingerprint and version code it was produced for.

<details>
<summary>Implementation</summary>

- **How.** Each `(path, digest)` pair is hashed to an element. The version stores the element-wise sum of its pairs' elements as its fingerprint state, and the fingerprint is the SHA-256 of that state.
- **Assets.** Adding an asset adds its element, removing one subtracts it, and replacing one does both. Every asset change goes through `_add_asset_to_version` and `_remove_asset_from_version` (`services/asset/`), which update the state in the same transaction after locking the Version row with `select_for_update()`, so parallel uploads can't lose an update. The etag is known at upload, so the later arrival of `sha256` does not change the fingerprint.
- **Zarr checksums.** A Zarr's checksum changes several times: `mark_pending()` sets it to `None` on every Zarr upload or delete ([`zarr/models.py`](https://github.com/dandi/dandi-archive/blob/4f7637d7ef1f61a237a937c2f7f4eff6c4d16fd1/dandiapi/zarr/models.py#L111-L115), called from [`zarr/views/__init__.py`](https://github.com/dandi/dandi-archive/blob/4f7637d7ef1f61a237a937c2f7f4eff6c4d16fd1/dandiapi/zarr/views/__init__.py#L331)), ingestion [sets it to `None`](https://github.com/dandi/dandi-archive/blob/4f7637d7ef1f61a237a937c2f7f4eff6c4d16fd1/dandiapi/zarr/tasks/__init__.py#L44-L46) when it starts, and ingestion [sets the new value](https://github.com/dandi/dandi-archive/blob/4f7637d7ef1f61a237a937c2f7f4eff6c4d16fd1/dandiapi/zarr/tasks/__init__.py#L79) when it ends. Each of these replaces the element of every draft asset that points to the Zarr, in the same transaction. A Zarr without a checksum contributes the element of `(path, '')`.
- **Construction.** Use a multiset hash with a large state, such as LtHash (1024 16-bit lanes, 2 KB; Lewi et al., 2019). A plain sum of SHA-256 digests modulo 2^256 is cheaper, but generalized-birthday attacks make it practical to craft a set of files that collides with another.
- **Backfill.** Existing versions get a one-off O(n) computation. The same management command can recompute any version from scratch to check for drift.

</details>

### Required versions

Each draft stores its required version code in a new `Version` column, next to its content fingerprint.

- **Moved on file changes.** A file change is any change to the fingerprint's value: an asset added, removed, or replaced by different content or at a different path. The same update sets the required code to the current target. A draft therefore moves to newer validators only when its files change, and a new validator release re-validates nothing and doesn't interrupt publication.
- **Kept otherwise.** Metadata-only changes leave the fingerprint, and so the required code, unchanged. That includes edits to an asset's metadata alone: [`change_asset`](https://github.com/dandi/dandi-archive/blob/4f7637d7ef1f61a237a937c2f7f4eff6c4d16fd1/dandiapi/api/services/asset/__init__.py#L141-L148) removes and re-adds the asset, but with the same blob and path the fingerprint's value doesn't change. The draft keeps its result, needs no new run, and is never blocked by checks added later.
- **Published versions:** see [Publication](#publication).
- **Unset.** Drafts without a required code get the current target as soon as one exists.
- **Retired codes.** If a draft's required code is not the target and the draft has no complete row for it (for example, its run failed before a new image was released), the draft moves to the target, and the reconciler marks the draft's queued or running rows for the retired code `superseded`.

<details>
<summary>Implementation</summary>

New `Version` columns:

```python
class Version(PublishableMetadataMixin, TimeStampedModel):
    ...
    fingerprint_state = models.BinaryField(null=True)  # multiset hash state
    content_fingerprint = models.CharField(max_length=64, null=True)  # SHA-256 of the state
    required_validators = models.CharField(max_length=255, null=True)  # version code
```

</details>

### No caching across jobs

Per-asset results are not kept from one job to the next, because an asset's result can depend on other files. For example, if a video file's path changes without updating the `ImageSeries` that points to it, the NWB file itself becomes invalid even though its own content is unchanged. So every job validates the whole Dandiset.

### Settings

- **`DJANGO_DANDI_VALIDATION_GATING`** (boolean, off by default). When on, the content validation fields are stamped into draft metadata and publication is gated. When off, the fields are removed from each draft the next time it goes `PENDING`, so turning gating off takes effect gradually.

The validation target is not a setting (see [Version updates](trusted-content-validation-worker.md#version-updates)), and the worker's token is described under [Credentials and access](trusted-content-validation-worker.md#credentials-and-access).

### Summary table

Each validation attempt is a row in a new `VersionValidationSummary` table, which also serves as the job queue: the worker needs no Celery broker.

- **One row per attempt.** Rows are keyed by version, version code and fingerprint. A rerun of the same key (after a failure, a stopped heartbeat, or `--force`) adds a row instead of overwriting one, and at most one row per key is queued or running at a time. The current result for a key is its newest `complete` row. Only the current result for the Version's required code and fingerprint affects publication; rows for other codes are informational.
- **Provenance.** Each row's summary records the archive release (`importlib.metadata.version('dandiapi')`) and the digest of the worker image that ran it.
- **History.** Rows and their records are never deleted, so every past result, including failed and superseded ones, stays available. Rows also outlive their Version: deleting a Dandiset sets the foreign key to null, and the row keeps the Dandiset identifier and version string.
- **Admin.** The table is registered in Django admin, so staff can review rows.

**Job states.** Each row moves through these states:

| State | Entered when | Left when |
|---|---|---|
| `queued` | The manifest hook or the reconciler queues the draft (see [Triggering](#triggering)). | A worker claims it (→ `running`), or the draft's fingerprint or required code changes first (→ `superseded`). |
| `running` | A worker claims it. The worker sends heartbeats with its progress (files done of total; see [Job API](trusted-content-validation-worker.md#job-api)). | The worker reports a summary (→ `complete`, or `superseded` if the draft changed during the run), or reports a failure, stops sending heartbeats, or passes the job's time limit (→ `failed`). |
| `complete` | The worker reported a summary and the draft still has the job's fingerprint. | `revalidate_content --force` (→ `superseded`). |
| `failed` | See `running`. `success` stays empty and Sentry is notified. | Never. The reconciler queues a new row for the key, up to a fixed number of attempts (see the "Retry thresholds" [open question](trusted-content-validation.md#open-questions)). After that, only `--force`, a file change, or a new target starts another, and the banner says "Could not complete — staff notified". |
| `superseded` | The draft's content or required code changed before the result could be used, or `--force`. | Never. |

<details>
<summary>Implementation</summary>

```python
class VersionValidationSummary(TimeStampedModel):
    version = models.ForeignKey(
        Version, related_name='validation_summaries', null=True, on_delete=models.SET_NULL
    )
    dandiset_identifier = models.CharField(max_length=16)  # kept if the Version is deleted
    version_string = models.CharField(max_length=16)
    validators = models.CharField(max_length=255)  # version code
    content_fingerprint = models.CharField(max_length=64)
    state = models.CharField(max_length=10)  # queued, running, complete, failed, superseded
    success = models.BooleanField(null=True)  # set only for complete runs
    files_done = models.PositiveIntegerField(default=0)  # progress, from heartbeats
    files_total = models.PositiveIntegerField(default=0)
    summary = models.JSONField(default=dict)  # counts, top issues, checked/not-checked counts, record path, resource usage, archive release, image digest
    requested_at = models.DateTimeField(auto_now_add=True)
    heartbeat_at = models.DateTimeField(null=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['version', 'validators', 'content_fingerprint'],
                condition=models.Q(state__in=['queued', 'running']),
                name='unique-live-validation-run',
            )
        ]
```

A key's attempts are its rows, so there is no attempts counter.

</details>

### Triggering

Validation jobs are `queued` rows of the summary table. The archive queues them in two ways, both only once a target exists (see [Version updates](trusted-content-validation-worker.md#version-updates)):

- **Manifest hook:** at the end of `write_manifest_files`, for drafts only.
- **Reconciler:** a beat task every few minutes. It is what guarantees coverage, because checksums arrive after the manifests are written and the draft is not re-pended then. The hook only cuts latency. The reconciler also queues retries of failed runs (see [Summary table](#summary-table)).

A draft is eligible when all of these hold. Queuing is idempotent, and the claim checks them again:

- every blob asset has a `sha256` and every Zarr is `COMPLETE`;
- it has no complete row for its required code and current fingerprint, and no queued or running row for them.

Published versions are never queued (see [Publication](#publication)), and versions published before this feature have no result.

<details>
<summary>Implementation</summary>

Publishing and some management commands also call `write_manifest_files` for published versions, so the hook checks `version.version == 'draft'`.

</details>

### Validation results

The worker turns each job into a record and a summary; how it does so is described under [Running a job](trusted-content-validation-worker.md#running-a-job). Seen from the archive, a job's inputs and outputs are:

- **Input:** the draft's stored fingerprint and its assets: each asset's path, size, `sha256` and a URL to read it from, plus the Dandiset's `identifier`, `name` and `description`.
- **Record:** the full output of `dandi validate` for the whole Dandiset, as JSON lines, and a provenance file, written to the bucket at the paths under [Record storage](#record-storage). Paths in the record are relative to the Dandiset, and the record contains no URLs and no results for `dandiset.yaml`, since the archive validates Dandiset metadata itself.
- **Summary:** the counts by severity, the top issues, the counts of checked and not-checked files, the run's peak memory and wall time, and the digest of the image that ran it. While a job runs, the worker also reports its progress (files done of total).

**Complete runs.** A run is complete when every NWB and BIDS file has an outcome. Zarr-backed assets (NWB or BIDS stored as Zarr) are counted as "not checked" for now (see [Open questions](trusted-content-validation.md#open-questions)). Files are streamed rather than downloaded, and in stream mode dandi-cli skips the checks that need a BIDS file's content, such as reading NIfTI headers, so those checks don't run. A failure of the worker itself, such as a file it could not read, never counts as a content error: the worker retries it and, if it persists, reports the job as failed.

**Storing a result.** Only `ERROR` and `CRITICAL` results block publication: for a complete run, `success` is true when there are none. The archive applies this policy, not the worker. If the draft's fingerprint changed during the run, the row is marked `superseded` and the reconciler queues a new run; otherwise the row is marked `complete` and the draft is stamped (see [Stamping](#stamping)). The draft is never set back to `PENDING`.

<details>
<summary>Implementation</summary>

`success` is `counts.CRITICAL + counts.ERROR == 0`. dandi-cli maps validator severities onto its own as follows:
- NWB Inspector: `CRITICAL`, `PYNWB_VALIDATION` and `ERROR` → `ERROR`, best-practice violations → `WARNING`. Best-practice suggestions are never reported, because dandi-cli runs NWB Inspector with `importance_threshold=BEST_PRACTICE_VIOLATION`.
- BIDS validator: errors → `ERROR`, warnings → `HINT`.

The fingerprint comparison runs under `select_for_update` on the Version row.

</details>

### Record storage

Each row's full JSONL record goes in the archive bucket at:

```
dandisets/{id}/validation/{code}/{fingerprint}/{row id}.jsonl
dandisets/{id}/validation/{code}/{fingerprint}/{row id}.provenance.json
```

The provenance file holds the `datalad containers-run` record, duct's `info.json` and the image digest (see [Running a job](trusted-content-validation-worker.md#running-a-job)).

- **Written once.** Each row's record is written once, so it never needs pinning to an object version.
- **Shared.** The published Version's copied row points to the draft row's record, so the two share the same object.
- **Embargo.** The bucket is otherwise publicly readable, so the record of an embargoed Dandiset is written with the `embargoed` tag, and the archive removes the tag at unembargo. If the Dandiset is unembargoed while a run is in progress, the archive removes the tag from the new record when it stores the result.

The worker writes records without holding any bucket credentials (see [Credentials and access](trusted-content-validation-worker.md#credentials-and-access)).

<details>
<summary>Implementation</summary>

- Pinning to an object version wouldn't work anyway, since the lifecycle rule deletes older noncurrent versions under `dandisets/`.
- At unembargo, tags are removed by listing the `dandisets/{id}/validation/` prefix, since the existing helper only covers the five fixed manifest paths.

</details>

### Stamping

A shared helper, `stamp_validation_fields(version)`, is called by `validate_version_metadata`, when a job is stored, and when staff override a result. The last two stamp only a `VALID` or `INVALID` draft: a `PENDING` or `VALIDATING` draft is stamped by the normal path, and a `PUBLISHING` or `PUBLISHED` draft is never touched.

- **No timestamp change.** Stamping doesn't bump `Version.modified` when only the content validation fields change, so the "Last update" date only moves for real content changes.
- **Gating.** Draft validation is publish-time validation (see [Current state](#current-state)). So whenever `contentValidationCompleted` or `contentValidationPassed` is `false`, the new schema rule produces an ordinary validation error on that field, and the draft becomes `INVALID`. The existing publish gating handles the rest, and **the publish service needs no new check**.
- **Owners can't set them.** `Version.strip_metadata` adds the three fields to its computed fields, so owners cannot set them through the metadata editor or the API.

<details>
<summary>Implementation</summary>

```python
def _validation_fields(version: Version) -> dict | None:
    if not settings.DANDI_VALIDATION_GATING or version.required_validators is None:
        return None  # remove the fields
    row = (
        version.validation_summaries.filter(
            validators=version.required_validators,
            content_fingerprint=version.content_fingerprint,
            state='complete',
        )
        .order_by('-created')
        .first()
    )
    return {
        'validationRequiredVersions': validator_versions_metadata(version.required_validators),
        # No complete row: no complete record for this content yet
        'contentValidationCompleted': row is not None,
        'contentValidationPassed': row is not None and row.success,
    }
```

- **Versions.** `validator_versions_metadata` parses the version code and returns it as `ValidatorVersions` metadata: the same six versions under the model's field names (`bids-validator-deno` becomes `bidsValidatorDeno`), plus `"schemaKey": "ValidatorVersions"`.
- **Writes.** The helper merges the fields into the draft's metadata, re-runs schema validation, and writes `status`, `validation_errors` and `metadata` with `.update()`. Today `validate_version_metadata` always sets `modified=now`; it skips that when the only metadata changes are to these fields, since content changes already bump `modified` themselves (see also [#2950](https://github.com/dandi/dandi-archive/pull/2950)).
- **Concurrency.** The concurrent `aggregate_assets_summary` task already uses optimistic concurrency on `metadata`, so it retries if stamping changed the metadata underneath it.

</details>

### Publication

Published versions are frozen. The published Version inherits the content validation fields from the draft's metadata, and the draft's fingerprint and required code, and never changes them. Published metadata is immutable, so the published Version stays tied to those validator versions permanently, and since publication requires both booleans to be `true`, its result is always a passing one.

Publishing also copies the draft's current result for its required code to the new published Version, as a row pointing at the same record (see [Record storage](#record-storage)). The published Version's banner shows the result straight away, and its content is never validated twice.

<details>
<summary>Implementation</summary>

`_publish_dandiset`'s final `validate(..., 'PublishedDandiset')` enforces the rule a second time.

</details>

### Read API

There are no separate validation endpoints. `/api/dandisets/{id}/versions/{version}/info/`, which the landing page already loads, applies the existing embargo check and gains:

- **`validation_summary`:** the current result for the Version's required code and current fingerprint. If there is none, the newest complete row for this version, with `stale` set. `null` if there is no complete row at all.
- **`stale`:** true when `validation_summary` was produced for content or validators the version no longer has.
- **`validation_run`:** the state of the current run, if any: queued, running (with files done of total), or failed.

The content validation fields also appear in the raw metadata at `GET /api/dandisets/{id}/versions/{version}/`.

<details>
<summary>Implementation</summary>

The three fields are added to `VersionDetailSerializer`.

</details>

### Frontend

- **Banner** at the top of the landing page, driven by `/versions/{version}/info/`:
  - "Content validation queued", "Running (n of m files)", or "Could not complete — staff notified";
  - error styling if errors were found, warning styling if only warnings were found, and a small "validated" chip if it passed;
  - text naming the validators and their versions;
  - "results predate the latest changes" when `stale`;
  - "Zarr assets not checked" when applicable.
- **Pending, not error.** While `contentValidationCompleted` is `false`, its validation error is shown as pending, not counted in the error total, and the Publish button says "Waiting for content validation". The page polls `/info/` while a run is queued or running.
- **Details:** the validation dialog gains a tab built from `top_issues`, plus a link to the full record. Each issue maps to the dialog's existing `{field, message, path}` shape, so grouping by path works unchanged.
- **Validation error:** a clearer message and icon for the `contentValidationPassed` error.

<details>
<summary>Implementation</summary>

- **Banner:** `DandisetMain.vue`.
- **Pending:** `DandisetPublish.vue` (`publishDisabledMessage`, `publishButtonDisabled`) disables publishing on any version validation error, and `DandisetValidationErrors.vue` counts every one as a "metadata validation error". Both treat the `contentValidationCompleted` error as pending instead.
- **Details:** a new tab in `ValidationErrorDialog.vue`.
- **Validation error:** entries for `contentValidationCompleted` and `contentValidationPassed` in `VALIDATION_ICONS`.

</details>

### Search

Free-text search leaves out the content validation fields, so searches for "pynwb" or "hdmf" don't match every stamped version.

<details>
<summary>Implementation</summary>

Free-text search casts the whole metadata to text (`Cast('metadata', TextField())` in `views/dandiset.py`). Remove the three fields with the jsonb `-` operator before the cast.

</details>

### Management commands

A `revalidate_content` command does two things:

- **`--force`** marks a version code's complete rows on drafts `superseded`, so the reconciler re-runs them. It is meant for problems outside the image, such as a fix to the archive's store step or a storage outage that spoiled results. A fix to the worker program ships with the next validator release (see [Version updates](trusted-content-validation-worker.md#version-updates)). Published versions' rows are never touched.
- **Override** sets a row's `success`, writes an admin audit record, and re-stamps the draft (see [Stamping](#stamping)).

### Monitoring

The archive monitors how long drafts wait for a result, so a stalled worker is noticed (see [Publication latency](trusted-content-validation.md#publication-latency-accepted-trade-off)).

- **Daily check.** A daily task emails `DANDI_DEV_EMAIL` with each draft that has waited more than three days for a result, and how long it has waited. Embargoed drafts are listed in a separate section, since they don't block owners yet.

  <details>
  <summary>Implementation</summary>

  The task is a beat task scheduled like `send_pending_users_email`. It looks only at each draft's newest row for its required code and current fingerprint, and selects:
  - drafts whose newest row has been queued or running for more than three days since its first attempt's `requested_at`, or has failed with no retries left;
  - as a fallback, drafts that were never queued: no row for their required code and current fingerprint, and `modified` older than three days.

  </details>
- **Alerts.** Sentry reports errors from both apps, and an alert fires when the number of queued jobs grows past a threshold.

## dandi-infrastructure

- **Archive config var.** `DJANGO_DANDI_VALIDATION_GATING` (off until the last rollout step).
- **No storage changes.** Records go in the existing bucket (see [Record storage](#record-storage)).

The worker's own app, and the token it shares with the archive, are described under [Heroku setup](trusted-content-validation-worker.md#heroku-setup).

<details>
<summary>Implementation</summary>

Add the gating variable under `# DANDI-specific variables` in `terraform/api.tf`, and in `staging.tf` if staging should validate too:

```hcl
DJANGO_DANDI_VALIDATION_GATING = "false"  # "true" at the last rollout step
```

</details>

## dandi-cli

- **Release the streaming stack** ([#1955](https://github.com/dandi/dandi-cli/pull/1955), [#1956](https://github.com/dandi/dandi-cli/pull/1956)). It currently depends on datalad-fuse by git URL, which PyPI rejects, so it needs a datalad-fuse release with the remfile backend first.
- **Give streamed-read failures their own ID**, e.g. `DANDI.FILE_CONTENT_STREAM_FAILED`. Today they would share `INTERNAL` origin with results caused by bad content, such as `pynwb.GENERIC` when pynwb can't read a corrupt file, so the worker couldn't tell a read worth retrying from an error to report.
- **Record hdmf's version.** pynwb validation runs on hdmf, but records only carry pynwb's version, because dandi-cli has no `hdmf` validator. Add an optional `Origin` field for the versions of libraries a validator depends on (bumping `record_version`), and fill it with hdmf's version in pynwb and NWB Inspector records.
- **Release the NWB Inspector version fix.** Every NWB Inspector record from dandi-cli 0.81.0 reports `validator_version: ""`. [#1966](https://github.com/dandi/dandi-cli/pull/1966) fixes this on master, and needs a release. The worker reads versions from its image, so this is a consistency fix rather than a prerequisite.
- **Paths, IDs and `dandiset_path`.** Records contain absolute local paths, pynwb result IDs embed the error message (`pynwb.<message>`), and NWB Inspector results set `dandiset_path` and `dataset_path` to the file's parent directories instead of the Dandiset root. Each can be fixed in dandi-cli later; meanwhile the worker works around them (see [Running a job](trusted-content-validation-worker.md#running-a-job), step 3).

# Lifecycles

How a draft's `Version.status` changes. These assume gating is on.

**Draft with changed files.**

1. The owner changes the draft's files. Its fingerprint and required versions update (see [Required versions](#required-versions)), and the draft goes `PENDING`.
2. Stamping sets `contentValidationCompleted` and `contentValidationPassed` to `false`. The draft becomes `INVALID` with the rule's "has not completed" error (see [dandi-schema](#dandi-schema)), which the UI shows as pending.
3. A job is queued and run (see [Triggering](#triggering) and [Validation results](#validation-results)).
4. When the result is stored, `contentValidationCompleted` becomes `true`. A pass also sets `contentValidationPassed` to `true`, which makes the draft `VALID` and publishable; a failure keeps it `INVALID` with the issues listed. A superseded run leaves the draft at step 2.

**Metadata-only edit.**

1. The owner edits only the draft's metadata, and it goes `PENDING`.
2. The draft keeps its required versions and result (see [Required versions](#required-versions)). No run is queued.
3. If that result passed, the draft becomes `VALID` straight away and can be published, even if the target has moved on since.

# Rollout details

The specifics of each step of the [Proposed Rollout Order](trusted-content-validation.md#proposed-rollout-order), with the same numbering. The worker's part in steps 4 to 8 is under its [Rollout](trusted-content-validation-worker.md#rollout).

1. **dandi-schema:** merge the chosen strategy into `master`, then release it. For the content validation fields, that is the [`trusted-validation-1`](https://github.com/dandi/dandi-schema/tree/trusted-validation-1) branch ([dandi/dandi-schema#456](https://github.com/dandi/dandi-schema/pull/456)), into which [dandi/dandi-schema#455](https://github.com/dandi/dandi-schema/pull/455) was merged. For the validation record path, it is [dandi/dandi-schema#458](https://github.com/dandi/dandi-schema/pull/458).
2. **datalad-fuse:** release with the remfile backend, so the dandi-cli release can depend on it (see [dandi-cli](#dandi-cli)).
3. **dandi-cli:** release with the changes under [dandi-cli](#dandi-cli).
4. **dandi-infrastructure:** add the gating variable as `"false"` (see [dandi-infrastructure](#dandi-infrastructure)), and create the worker apps.
5. **dandi-archive:** upgrade dandischema and run `migrate_version_metadata --all` first, then ship everything under [dandi-archive](#dandi-archive) with gating off. The fingerprint backfill runs here; report how long it took. No target is set until the worker runs.
6. **Pilot:** on staging, test the whole flow, including stamping and the banner. For cost, run the worker's image outside the archive on a small, a BIDS and a large production Dandiset, and measure seconds per file, peak memory, bytes read, and how long re-validating the largest Dandiset takes after a one-file change.
7. **Shadow mode:** start the production worker. Its first claim sets the target, existing drafts get it as their required versions (see [Required versions](#required-versions)), and every draft is queued, which starts step 8.
8. **Sweep:** only drafts are swept (see [Publication](#publication)).
9. **Review:** from the summary table and the full records, count how many drafts gating would block and by which checks, and look for false positives. Summarize run time and memory from the summaries. Archive-side fixes are re-run with `revalidate_content --force`; worker fixes ship with the next validator release (see [Management commands](#management-commands)).
10. **Turn gating on:** tell the owners whose drafts the review found would be blocked, set `DJANGO_DANDI_VALIDATION_GATING` to `"true"`, then set drafts to `PENDING` so they are stamped. The existing `revalidate --versions` management command cannot do this as is: `validate_version_metadata` returns early unless a version is `PENDING`, so the command must first set them `PENDING`.
