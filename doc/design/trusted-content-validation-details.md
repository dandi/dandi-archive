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
    - [Earlier strategies](#earlier-strategies)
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

Add a generic `AnnotationRecord` model, a `ValidationRecord` kind of it, and one read-only `Dandiset` field that lists such records, all set only by the archive. This is proposed in [dandi/dandi-schema#465](https://github.com/dandi/dandi-schema/pull/465), which is not merged yet. It replaces two earlier strategies (see [Earlier strategies](#earlier-strategies)).

- **`annotationRecords`:** a list of the records the archive made of the version. Every record is a kind of `AnnotationRecord`, so later kinds of record can join the list without new `Dandiset` fields. The archive adds one `ValidationRecord` to it. That record also acts as the switch for the publication rule below: the archive adds none unless gating is on, so the rule changes nothing for other archive instances or for already-published metadata.
- **`ValidationRecord.validatorVersions`:** the exact validator versions whose validation of the version's contents decides whether it can be published (the draft's [required versions](#required-versions)).
- **`ValidationRecord.validationSummary`:** the number of results of each severity that the validation with exactly those versions found for the version's current contents, as an object with the counts `ERROR`, `WARNING` and `INFO`. It is an empty object until that validation has completed.

Throughout these documents, "record" alone still means the full output of a run in the bucket (see [Record storage](#record-storage)). The entry in the metadata is always written `ValidationRecord`.

`ValidatorVersions` has one required field per validator package: `dandiCli`, `dandischema`, `nwbinspector`, `pynwb`, `hdmf` and `bidsValidatorDeno`. These are the six packages of the version code, which the dandi-validations project also uses to tag its images. A set of required versions therefore always names all six, and nothing else:

- **Plain releases only.** Each version must match `MAJOR.MINOR.PATCH`, reusing dandischema's `VERSION_NUM_PATTERN` (`\d+\.\d+\.\d+`), so pre-release, post-release and local versions are rejected (see [Validator versions](#validator-versions)).
- **No unknown validators.** Any other key is a validation error rather than being dropped, and the JSON schema sets `additionalProperties` to `false`.
- **String form.** `str()` of a `ValidatorVersions` lists its versions as `name==version` pairs, which the publication errors below use.

`validationSummary` is one of two models, so it is either pending or complete:

- **`PendingValidationSummary`:** an empty object, the default. It means the validation has not completed.
- **`CompletedValidationSummary`:** the counts `ERROR`, `WARNING` and `INFO`, each a required non-negative integer. A completed validation that found nothing is therefore `{"ERROR": 0, "WARNING": 0, "INFO": 0}`, which differs from the empty object of a validation that has not completed.
- **Three severities.** `CRITICAL` is left out: dandi-cli gives that severity to no result (see [Validation results](#validation-results)). `HINT` results are not counted here either. They stay in the full record and in the archive's summary table.
- **No partial summaries.** Both models forbid other fields, so a summary with only some of the counts, or with another severity, matches neither. The JSON Schema enforces this too, since each model is its own definition.
- **Not records.** The two models are plain values with no `schemaKey`, unlike `ValidationRecord` and the other DANDI models. In JSON-LD, `ERROR`, `WARNING` and `INFO` are therefore terms only inside `validationSummary`, not global ones.
- **Telling them apart.** In Python, a pending summary is an instance like any other, so it is truthy. Code checks `isinstance(summary, PendingValidationSummary)`, and reads a count as an attribute (`summary.ERROR`).

<details>
<summary>Implementation</summary>

```python
class ValidatorVersions(DandiBaseModel):
    """Exact versions of the validators that together identify a content validation

    Each version is a plain ``MAJOR.MINOR.PATCH`` release, as installed in the
    validation environment.
    """

    model_config = ConfigDict(extra="forbid")

    dandiCli: str = Field(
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


class ValidationSeverity(Enum):
    """Severities of validation results counted in a validation summary"""

    #: Data is invalid
    ERROR = "ERROR"

    #: Data is not recognized as valid
    WARNING = "WARNING"

    #: Not an indication of a problem
    INFO = "INFO"


class PendingValidationSummary(BaseModel):
    """An empty object means validation has not completed.

    It is an instance like any other, so it is truthy: tell a pending summary
    from a completed one with ``isinstance``.
    """

    model_config = ConfigDict(
        extra="forbid", title=name2title("PendingValidationSummary")
    )


class CompletedValidationSummary(BaseModel):
    """A completed run reports every count, including zeros.

    The counts are attributes named after the severities (``summary.ERROR``),
    not items keyed by `ValidationSeverity`.
    """

    model_config = ConfigDict(
        extra="forbid", title=name2title("CompletedValidationSummary")
    )

    ERROR: int = Field(ge=0)
    WARNING: int = Field(ge=0)
    INFO: int = Field(ge=0)


class AnnotationRecord(DandiBaseModel):
    """Record of an annotation that the archive makes of a Dandiset

    Base of the specific kinds of record, such as `ValidationRecord`.
    """

    schemaKey: Literal["AnnotationRecord"] = Field(
        "AnnotationRecord", validate_default=True, json_schema_extra={"readOnly": True}
    )

    _ldmeta = {
        "rdfs:subClassOf": ["prov:Entity"],
        "nskey": DANDI_NSKEY,
    }


class ValidationRecord(AnnotationRecord):
    """Record of a validation of a Dandiset's contents with exact validator versions"""

    validatorVersions: ValidatorVersions = Field(
        title="Validator versions",
        description="Exact versions of the validators that the validation must use.",
        json_schema_extra={"readOnly": True, "nskey": DANDI_NSKEY},
    )
    validationSummary: PendingValidationSummary | CompletedValidationSummary = Field(
        default_factory=PendingValidationSummary,
        title="Validation summary",
        description="Number of results of each severity (ERROR, WARNING and INFO) that "
        "the validation with validatorVersions found. Empty until that validation has "
        "completed.",
        json_schema_extra={"readOnly": True, "nskey": DANDI_NSKEY},
    )
    schemaKey: Literal["ValidationRecord"] = Field(  # type: ignore[assignment]
        "ValidationRecord", validate_default=True, json_schema_extra={"readOnly": True}
    )


class Dandiset(CommonModel):
    ...
    # Set by the archive
    annotationRecords: Optional[List[ValidationRecord]] = Field(
        None,
        title="Annotation records",
        description="Records of the annotations that the archive made of this version. "
        "A validation record whose validationSummary is empty or counts an ERROR "
        "blocks publication.",
        json_schema_extra={"readOnly": True, "nskey": DANDI_NSKEY},
    )
```

`annotationRecords` is optional and unset by default, so existing draft and published records stay valid, as does every `Dandiset(...)` call in the archive and dandi-cli. The list holds only `ValidationRecord` entries for now, and its item type widens as other kinds of record are added.

</details>

A `ValidationRecord` has three states:

| `validationSummary` | Meaning |
|---|---|
| `{}` (`PendingValidationSummary`) | Not completed: no complete record exists yet for the current content. This covers queued and running validation, and runs that could not complete. |
| `ERROR` above 0 | Failed: the record has at least one `ERROR` result. |
| `ERROR` equal to 0 | Passed, whatever the `WARNING` and `INFO` counts. |

Extend `Dandiset.check_publication_status` so that a published Dandiset is rejected if it has a `ValidationRecord` whose `validationSummary` is pending or counts an `ERROR`. The error is reported against `annotationRecords`, and names the required versions, for example:

> validationSummary counts 2 ERROR: content validation with dandiCli==0.75.0, dandischema==0.12.0, nwbinspector==0.7.1, pynwb==3.1.0, hdmf==4.1.0, bidsValidatorDeno==2.1.0 found errors, and it must pass before publishing

When the summary is pending, the error starts with "validationSummary is empty" instead, and says that content validation "has not completed for the current files".

<details>
<summary>Implementation</summary>

Inside the branch for published Dandisets (the one where `datePublished` is set):

```python
for record in self.annotationRecords or []:
    summary = record.validationSummary
    if isinstance(summary, PendingValidationSummary):
        err(
            "annotationRecords",
            f"validationSummary is empty: content validation with "
            f"{record.validatorVersions} has not completed for the "
            f"current files, and it must pass before publishing",
        )
    elif summary.ERROR:
        err(
            "annotationRecords",
            f"validationSummary counts {summary.ERROR} ERROR: "
            f"content validation with {record.validatorVersions} found "
            f"errors, and it must pass before publishing",
        )
```

Reading `summary.ERROR` is safe because a summary that is not pending is a `CompletedValidationSummary`, which always has every count. The messages follow the shape of the existing ones (e.g. "publishedBy is required for a published Dandiset").

</details>

The field goes into schema version 0.8.1 (`DANDI_SCHEMA_VERSION`), which is not released yet, so it needs no version bump of its own.

<details>
<summary>Implementation</summary>

`migrate()` drops `annotationRecords` when downgrading below 0.8.1, even when it is set (`LOSSY_DOWNGRADES`): the archive derives it, and re-stamps it anyway.

</details>

### Earlier strategies

Two earlier proposals recorded the result differently. The annotation record replaces both.

- **Content validation fields** ([dandi/dandi-schema#456](https://github.com/dandi/dandi-schema/pull/456), open, on the `trusted-validation-1` branch). Three `Dandiset` fields: `validationRequiredVersions` (a `ValidatorVersions`), and the booleans `contentValidationCompleted` and `contentValidationPassed`. The `ValidationRecord` holds the same information in one place: `validatorVersions` is the required versions, a `validationSummary` that is not empty means completed, and an `ERROR` count of 0 means passed. It also shows the warning and info counts, and leaves room for other kinds of record.
- **Validation record path** ([dandi/dandi-schema#458](https://github.com/dandi/dandi-schema/pull/458), closed). One `validationRecordPath` field holding the bucket key or prefix of the record. The schema cannot read the bucket, so it could not enforce the result, and gating would have needed a dedicated publish check in the archive (see the summary's [Alternatives to consider](trusted-content-validation.md#alternatives-to-consider)).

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

- **`DJANGO_DANDI_VALIDATION_GATING`** (boolean, off by default). When on, a `ValidationRecord` is stamped into each draft's `annotationRecords` and publication is gated. When off, it is removed from each draft the next time it goes `PENDING`, so turning gating off takes effect gradually.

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

**Storing a result.** Only `ERROR` results block publication: for a complete run, `success` is true when there are none. The archive applies this policy, not the worker. If the draft's fingerprint changed during the run, the row is marked `superseded` and the reconciler queues a new run; otherwise the row is marked `complete` and the draft is stamped (see [Stamping](#stamping)). The draft is never set back to `PENDING`.

<details>
<summary>Implementation</summary>

`success` is `counts.ERROR == 0`. dandi-cli gives no result the `CRITICAL` severity, and maps validator severities onto its own as follows:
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

A shared helper, `stamp_validation_record(version)`, is called by `validate_version_metadata`, when a job is stored, and when staff override a result. The last two stamp only a `VALID` or `INVALID` draft: a `PENDING` or `VALIDATING` draft is stamped by the normal path, and a `PUBLISHING` or `PUBLISHED` draft is never touched.

- **One entry.** The helper sets the draft's single `ValidationRecord` in `annotationRecords`, replacing the one already there and leaving any other kind of record alone.
- **No timestamp change.** Stamping doesn't bump `Version.modified` when only the `ValidationRecord` changes, so the "Last update" date only moves for real content changes.
- **Gating.** Draft validation is publish-time validation (see [Current state](#current-state)). So whenever the stamped `validationSummary` is empty or counts an `ERROR`, the new schema rule produces an ordinary validation error on `annotationRecords`, and the draft becomes `INVALID`. The existing publish gating handles the rest, and **the publish service needs no new check**.
- **Owners can't set it.** `Version.strip_metadata` adds `annotationRecords` to its computed fields, so owners cannot set it through the metadata editor or the API.
- **Overrides.** The schema rule reads only the summary. So when staff override a result as passing (see [Management commands](#management-commands)), the stamped summary counts 0 `ERROR`, while the row and the full record keep the real counts (see the "Overridden results" [open question](trusted-content-validation.md#open-questions)).

<details>
<summary>Implementation</summary>

```python
def _validation_record(version: Version) -> dict | None:
    if not settings.DANDI_VALIDATION_GATING or version.required_validators is None:
        return None  # remove the record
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
        'schemaKey': 'ValidationRecord',
        'validatorVersions': validator_versions_metadata(version.required_validators),
        # No complete row: no complete record for this content yet
        'validationSummary': {} if row is None else validation_summary_metadata(row),
    }
```

- **Versions.** `validator_versions_metadata` parses the version code and returns it as `ValidatorVersions` metadata: the same six versions under the model's field names (`dandi` becomes `dandiCli`, and `bids-validator-deno` becomes `bidsValidatorDeno`), plus `"schemaKey": "ValidatorVersions"`.
- **Summary.** `validation_summary_metadata` returns the row's `ERROR`, `WARNING` and `INFO` counts, with 0 for a severity that has no results, and 0 `ERROR` for a row that staff overrode as passing.
- **Writes.** The helper merges the record into the draft's metadata, re-runs schema validation, and writes `status`, `validation_errors` and `metadata` with `.update()`. Today `validate_version_metadata` always sets `modified=now`; it skips that when the only metadata change is to this record, since content changes already bump `modified` themselves (see also [#2950](https://github.com/dandi/dandi-archive/pull/2950)).
- **Concurrency.** The concurrent `aggregate_assets_summary` task already uses optimistic concurrency on `metadata`, so it retries if stamping changed the metadata underneath it.

</details>

### Publication

Published versions are frozen. The published Version inherits the `ValidationRecord` from the draft's metadata, and the draft's fingerprint and required code, and never changes them. Published metadata is immutable, so the published Version stays tied to those validator versions permanently, and since publication requires a `validationSummary` that is not empty and counts no `ERROR`, its result is always a passing one.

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

The `ValidationRecord` also appears in the raw metadata at `GET /api/dandisets/{id}/versions/{version}/`, under `annotationRecords`. Its `validationSummary` holds only the three counts, whereas `validation_summary` above is the archive's fuller summary row.

<details>
<summary>Implementation</summary>

The three fields above (`validation_summary`, `stale` and `validation_run`) are added to `VersionDetailSerializer`.

</details>

### Frontend

- **Banner** at the top of the landing page, driven by `/versions/{version}/info/`:
  - "Content validation queued", "Running (n of m files)", or "Could not complete — staff notified";
  - error styling if errors were found, warning styling if only warnings were found, and a small "validated" chip if it passed;
  - text naming the validators and their versions;
  - "results predate the latest changes" when `stale`;
  - "Zarr assets not checked" when applicable.
- **Pending, not error.** While the `ValidationRecord`'s `validationSummary` is empty, its validation error is shown as pending, not counted in the error total, and the Publish button says "Waiting for content validation". The page polls `/info/` while a run is queued or running.
- **Details:** the validation dialog gains a tab built from `top_issues`, plus a link to the full record. Each issue maps to the dialog's existing `{field, message, path}` shape, so grouping by path works unchanged.
- **Validation error:** a clearer message and icon for the error of a `validationSummary` that counts an `ERROR`.

<details>
<summary>Implementation</summary>

- **Banner:** `DandisetMain.vue`.
- **Pending:** `DandisetPublish.vue` (`publishDisabledMessage`, `publishButtonDisabled`) disables publishing on any version validation error, and `DandisetValidationErrors.vue` counts every one as a "metadata validation error". Both treat the `annotationRecords` error as pending instead while the metadata's `validationSummary` is empty.
- **Details:** a new tab in `ValidationErrorDialog.vue`.
- **Validation error:** an entry for `annotationRecords` in `VALIDATION_ICONS`.

</details>

### Search

Free-text search leaves out `annotationRecords`, so searches for "pynwb" or "hdmf" don't match every stamped version.

<details>
<summary>Implementation</summary>

Free-text search casts the whole metadata to text (`Cast('metadata', TextField())` in `views/dandiset.py`). Remove `annotationRecords` with the jsonb `-` operator before the cast.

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
2. Stamping sets a `ValidationRecord` with the required versions and an empty `validationSummary`. The draft becomes `INVALID` with the rule's "has not completed" error (see [dandi-schema](#dandi-schema)), which the UI shows as pending.
3. A job is queued and run (see [Triggering](#triggering) and [Validation results](#validation-results)).
4. When the result is stored, the `validationSummary` is stamped with its counts. A summary with no `ERROR` makes the draft `VALID` and publishable; one that counts an `ERROR` keeps it `INVALID` with the issues listed. A superseded run leaves the draft at step 2.

**Metadata-only edit.**

1. The owner edits only the draft's metadata, and it goes `PENDING`.
2. The draft keeps its required versions and result (see [Required versions](#required-versions)). No run is queued.
3. If that result passed, the draft becomes `VALID` straight away and can be published, even if the target has moved on since.

# Rollout details

The specifics of each step of the [Proposed Rollout Order](trusted-content-validation.md#proposed-rollout-order), with the same numbering. The worker's part in steps 4 to 8 is under its [Rollout](trusted-content-validation-worker.md#rollout).

1. **dandi-schema:** merge the annotation records ([dandi/dandi-schema#465](https://github.com/dandi/dandi-schema/pull/465)) into `master`, then release them. The earlier [dandi/dandi-schema#456](https://github.com/dandi/dandi-schema/pull/456) and its `trusted-validation-1` branch are then closed without merging (see [Earlier strategies](#earlier-strategies)).
2. **datalad-fuse:** release with the remfile backend, so the dandi-cli release can depend on it (see [dandi-cli](#dandi-cli)).
3. **dandi-cli:** release with the changes under [dandi-cli](#dandi-cli).
4. **dandi-infrastructure:** add the gating variable as `"false"` (see [dandi-infrastructure](#dandi-infrastructure)), and create the worker apps.
5. **dandi-archive:** upgrade dandischema and run `migrate_version_metadata --all` first, then ship everything under [dandi-archive](#dandi-archive) with gating off. The fingerprint backfill runs here; report how long it took. No target is set until the worker runs.
6. **Pilot:** on staging, test the whole flow, including stamping and the banner. For cost, run the worker's image outside the archive on a small, a BIDS and a large production Dandiset, and measure seconds per file, peak memory, bytes read, and how long re-validating the largest Dandiset takes after a one-file change.
7. **Shadow mode:** start the production worker. Its first claim sets the target, existing drafts get it as their required versions (see [Required versions](#required-versions)), and every draft is queued, which starts step 8.
8. **Sweep:** only drafts are swept (see [Publication](#publication)).
9. **Review:** from the summary table and the full records, count how many drafts gating would block and by which checks, and look for false positives. Summarize run time and memory from the summaries. Archive-side fixes are re-run with `revalidate_content --force`; worker fixes ship with the next validator release (see [Management commands](#management-commands)).
10. **Turn gating on:** tell the owners whose drafts the review found would be blocked, set `DJANGO_DANDI_VALIDATION_GATING` to `"true"`, then set drafts to `PENDING` so they are stamped. The existing `revalidate --versions` management command cannot do this as is: `validate_version_metadata` returns early unless a version is `PENDING`, so the command must first set them `PENDING`.
