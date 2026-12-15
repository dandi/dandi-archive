from __future__ import annotations

import json

from dandischema.consts import DANDI_SCHEMA_VERSION
from django.core.files.storage import default_storage
import pytest

from dandiapi.api.manifests import _dandiset_jsonld_path
from dandiapi.api.models import Asset, Version
from dandiapi.api.tasks import calculate_sha256, scheduled
from dandiapi.api.tasks.scheduled import (
    validate_draft_version_metadata,
    validate_pending_asset_metadata,
)
from dandiapi.api.tests.factories import DraftAssetFactory, DraftVersionFactory


class StaleDraftSummaryError(AssertionError):
    pass


def _asset(subject: str, **kwargs) -> Asset:
    content = f'Recording for subject {subject}'.encode()
    return DraftAssetFactory.create(
        blob__blob__data=content,
        path=f'sub-{subject}/sub-{subject}_recording.txt',
        metadata={
            'schemaVersion': DANDI_SCHEMA_VERSION,
            'schemaKey': 'Asset',
            'encodingFormat': 'text/plain',
            'wasAttributedTo': [{'schemaKey': 'Participant', 'identifier': subject}],
        },
        **kwargs,
    )


@pytest.mark.ai_generated
@pytest.mark.django_db
@pytest.mark.xfail(
    strict=True,
    raises=StaleDraftSummaryError,
    reason='dandi/dandi-archive#2867: late asset validation can leave the draft summary stale',
)
def test_draft_summary_includes_asset_validated_after_first_sweep():
    first = _asset('01', status=Asset.Status.VALID)
    late = _asset('02', status=Asset.Status.PENDING, blob__sha256=None)
    draft = DraftVersionFactory.create(assets=[first, late])

    # The second asset cannot pass validation until its checksum is available.
    validate_pending_asset_metadata()
    validate_draft_version_metadata()
    late.refresh_from_db()
    assert late.status == Asset.Status.PENDING
    draft.refresh_from_db()
    assert draft.status == Version.Status.VALID, draft.validation_errors
    initial = draft.metadata['assetsSummary']
    assert initial['numberOfFiles'] == initial['numberOfSubjects'] == 1

    calculate_sha256(str(late.blob.blob_id))
    validate_pending_asset_metadata()
    late.refresh_from_db()
    assert late.status == Asset.Status.VALID, late.validation_errors
    assert draft.assets.filter(status=Asset.Status.VALID).count() == 2

    validate_draft_version_metadata()
    draft.refresh_from_db()
    assert draft.status == Version.Status.VALID, draft.validation_errors
    summary = draft.metadata['assetsSummary']
    if summary == initial:
        raise StaleDraftSummaryError(
            'Draft summary still lists one file and subject after both assets became valid'
        )
    assert summary['numberOfFiles'] == summary['numberOfSubjects'] == 2


class StaleDraftManifestError(AssertionError):
    pass


@pytest.mark.ai_generated
@pytest.mark.django_db
@pytest.mark.xfail(
    strict=True,
    raises=StaleDraftManifestError,
    reason='dandi/dandi-archive#2998: the manifest can be written before aggregation',
)
def test_scheduled_draft_manifest_uses_refreshed_summary(monkeypatch):
    draft_version = DraftVersionFactory.create(assets=[_asset('01', status=Asset.Status.VALID)])
    old_summary = draft_version.metadata['assetsSummary']
    assert old_summary['numberOfFiles'] == 0

    # Let any independent manifest write finish before the queued aggregation runs.
    pending = []
    monkeypatch.setattr(scheduled.aggregate_assets_summary_task, 'delay', pending.append)
    validate_draft_version_metadata()
    for version_id in pending:
        scheduled.aggregate_assets_summary_task(version_id)

    draft_version.refresh_from_db()
    assert draft_version.status == Version.Status.VALID, draft_version.validation_errors
    summary = draft_version.metadata['assetsSummary']
    assert summary['numberOfFiles'] == summary['numberOfSubjects'] == 1
    with default_storage.open(_dandiset_jsonld_path(draft_version), 'rb') as stream:
        manifest_summary = json.load(stream)['assetsSummary']
    if manifest_summary == old_summary:
        raise StaleDraftManifestError('The stored draft manifest still contains the old summary')
    assert manifest_summary == summary
