from __future__ import annotations

import json
from uuid import uuid4

from dandischema.consts import DANDI_SCHEMA_VERSION
from dandischema.digests.dandietag import DandiETag
from django.core.files.storage import default_storage
import pytest

from dandiapi.api.models import Asset, Version
from dandiapi.api.tasks import calculate_sha256, validate_asset_metadata_task, write_manifest_files
from dandiapi.api.tasks.scheduled import validate_draft_version_metadata
from dandiapi.api.tests.factories import DraftAssetFactory, DraftVersionFactory
from tests.async_integration.support import (
    published_attempts,
    task_gate,
    wait_for_attempt,
    wait_for_tasks,
)

pytestmark = pytest.mark.ai_generated

AGGREGATION = 'dandiapi.api.tasks.scheduled.version_aggregate_assets_summary'


class StaleDraftSummaryError(AssertionError):
    pass


class StaleDraftManifestError(AssertionError):
    pass


def _asset(subject, **kwargs):
    content = f'Synthetic recording for subject {subject}: {uuid4()}\n'.encode()
    etag = DandiETag(len(content))
    etag.partial_update(content)
    return DraftAssetFactory.create(
        blob__blob__data=content,
        blob__etag=etag.as_str(),
        path=f'sub-{subject}/sub-{subject}_recording.txt',
        metadata={
            'schemaVersion': DANDI_SCHEMA_VERSION,
            'schemaKey': 'Asset',
            'encodingFormat': 'text/plain',
            'wasAttributedTo': [{'schemaKey': 'Participant', 'identifier': subject}],
        },
        **kwargs,
    )


def _run_task(task, *args):
    task.apply_async(args=args, ignore_result=False).get(timeout=30)


def _summary(draft):
    draft.refresh_from_db()
    return draft.metadata['assetsSummary']


def _file_and_subject_counts(summary):
    return summary['numberOfFiles'], summary.get('numberOfSubjects', 0)


def _read_manifest_summary(draft):
    path = f'dandisets/{draft.dandiset.identifier}/{draft.version}/dandiset.jsonld'
    with default_storage.open(path, 'rb') as stream:
        return json.load(stream)['assetsSummary']


@pytest.mark.xfail(
    strict=True,
    raises=StaleDraftSummaryError,
    reason='dandi/dandi-archive#2867: a late valid asset can leave the draft summary stale',
)
def test_draft_summary_includes_asset_validated_after_first_sweep():
    first = _asset('01', status=Asset.Status.VALID)
    late = _asset('02', status=Asset.Status.PENDING, blob__sha256=None)
    draft = DraftVersionFactory.create(assets=[first, late])

    # Run the same task that beat dispatches. The second asset lacks a checksum,
    # so validation cannot run for it before this sweep finishes.
    _run_task(validate_draft_version_metadata)
    wait_for_tasks()
    first_summary = _summary(draft)
    assert draft.status == Version.Status.VALID, draft.validation_errors
    assert _file_and_subject_counts(first_summary) == (1, 1)
    late.refresh_from_db()
    assert late.status == Asset.Status.PENDING

    _run_task(calculate_sha256, str(late.blob.blob_id))
    _run_task(validate_asset_metadata_task, late.pk)
    late.refresh_from_db()
    assert late.status == Asset.Status.VALID, late.validation_errors
    assert draft.assets.filter(status=Asset.Status.VALID).count() == 2

    _run_task(validate_draft_version_metadata)
    wait_for_tasks()
    summary = _summary(draft)
    assert draft.status == Version.Status.VALID, draft.validation_errors
    if summary == first_summary:
        raise StaleDraftSummaryError(
            'Draft summary still lists one file and subject after both assets became valid'
        )
    assert _file_and_subject_counts(summary) == (2, 2)


@pytest.mark.xfail(
    strict=True,
    raises=StaleDraftManifestError,
    reason='dandi/dandi-archive#2998: the manifest can be written before aggregation',
)
def test_scheduled_draft_manifest_uses_refreshed_summary():
    draft = DraftVersionFactory.create(assets=[_asset('01', status=Asset.Status.VALID)])
    old_summary = _summary(draft)
    assert _file_and_subject_counts(old_summary) == (0, 0)

    with task_gate(AGGREGATION, match=draft.pk) as aggregation:
        _run_task(validate_draft_version_metadata)
        aggregation.wait()
        # If the sweep queued a standalone write, let it finish while the
        # summary is still stale. A write chained to aggregation can only start
        # after we release the gate.
        for attempt in published_attempts(write_manifest_files.name, match=draft.pk):
            wait_for_attempt(attempt)
        aggregation.release()
        wait_for_tasks()

    database_summary = _summary(draft)
    assert draft.status == Version.Status.VALID, draft.validation_errors
    assert _file_and_subject_counts(database_summary) == (1, 1)
    manifest_summary = _read_manifest_summary(draft)
    if manifest_summary == old_summary:
        raise StaleDraftManifestError(
            'The stored draft manifest still contains the summary from before aggregation'
        )
    assert manifest_summary == database_summary
