from __future__ import annotations

import json

from dandischema.consts import DANDI_SCHEMA_VERSION
from dandischema.digests.dandietag import DandiETag
from django.core.files.storage import default_storage
import pytest
from rest_framework import status
from rest_framework.test import APIClient

from dandiapi.api.manifests import _dandiset_jsonld_path, all_manifest_filepaths
from dandiapi.api.models import Asset, Version
from dandiapi.api.services.asset import add_asset_to_version
from dandiapi.api.services.metadata import validate_asset_metadata, validate_version_metadata
from dandiapi.api.tests.factories import AssetBlobFactory, DraftVersionFactory, UserFactory
from tests.async_integration.support import InjectedTaskError, task_gate, wait_for

pytestmark = pytest.mark.ai_generated

# The worker calls this after writing the version and assets and before committing
# the transaction or dispatching the manifest task.
PUBLICATION_AUDIT = 'dandiapi.api.services.publish.audit.publish_dandiset'


class PublicationStuckError(Exception):
    """A failed worker task left the draft Publishing and blocked a retry."""


@pytest.fixture
def publishable_draft():
    user = UserFactory.create()
    draft = DraftVersionFactory.create(dandiset__owners=[user])
    content = f'Synthetic recording for {draft.dandiset.identifier}'.encode()
    etag = DandiETag(len(content))
    etag.update(content)
    blob = AssetBlobFactory.create(blob__data=content, etag=etag.as_str())
    asset = add_asset_to_version(
        user=user,
        version=draft,
        asset_blob=blob,
        metadata={
            'path': 'recording.nwb',
            'schemaVersion': DANDI_SCHEMA_VERSION,
            'schemaKey': 'Asset',
            'encodingFormat': 'application/x-nwb',
        },
    )
    assert validate_asset_metadata(asset=asset)
    validate_version_metadata(version=draft)
    asset.refresh_from_db()
    draft.refresh_from_db()
    assert asset.status == Asset.Status.VALID, asset.validation_errors
    assert draft.publishable, draft.validation_errors

    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f'Token {user.auth_token.key}')
    url = f'/api/dandisets/{draft.dandiset.identifier}/versions/draft/'
    return draft, asset, client, url


def _draft_info(client, url):
    response = client.get(f'{url}info/')
    assert response.status_code == status.HTTP_200_OK, response.data
    return response.data


def test_worker_publishes_version_and_writes_manifests(publishable_draft):
    draft, asset, client, url = publishable_draft
    with task_gate(PUBLICATION_AUDIT, match=draft.dandiset_id, mode='pause') as gate:
        response = client.post(f'{url}publish/')
        assert response.status_code == status.HTTP_202_ACCEPTED, response.data
        gate.wait()
        assert _draft_info(client, url)['status'] == Version.Status.PUBLISHING
        gate.release()
        assert gate.outcome() == 'SUCCESS'

    assert _draft_info(client, url)['status'] == Version.Status.PUBLISHED
    published = draft.dandiset.versions.exclude(version='draft').get()
    assert published.assets.get().pk == asset.pk
    asset.refresh_from_db()
    assert asset.published

    manifest_paths = all_manifest_filepaths(published)
    wait_for(
        lambda: all(default_storage.exists(path) for path in manifest_paths),
        description='published manifests',
    )
    with default_storage.open(_dandiset_jsonld_path(published)) as manifest:
        metadata = json.load(manifest)
    assert published.doi
    assert metadata == published.metadata
    assert metadata['doi'] == published.doi
    assert metadata['assetsSummary']['numberOfFiles'] == 1


@pytest.mark.xfail(
    strict=True,
    raises=PublicationStuckError,
    reason='dandi/dandi-archive#2966: a failed worker task leaves the draft Publishing',
)
def test_worker_publication_failure_recovers_draft(publishable_draft):
    draft, asset, client, url = publishable_draft
    with task_gate(PUBLICATION_AUDIT, match=draft.dandiset_id, mode='fail') as gate:
        response = client.post(f'{url}publish/')
        assert response.status_code == status.HTTP_202_ACCEPTED, response.data
        gate.wait()
        assert _draft_info(client, url)['status'] == Version.Status.PUBLISHING
        gate.release()
        assert gate.outcome() == 'FAILURE'
        assert gate.failure_type() == (
            f'{InjectedTaskError.__module__}.{InjectedTaskError.__qualname__}'
        )

    assert not draft.dandiset.versions.exclude(version='draft').exists()
    asset_metadata = asset.metadata
    asset.refresh_from_db()
    assert not asset.published
    assert asset.metadata == asset_metadata

    info = _draft_info(client, url)
    retry = client.post(f'{url}publish/')
    if (
        info['status'] == Version.Status.PUBLISHING
        and not info['version_validation_errors']
        and retry.status_code == status.HTTP_423_LOCKED
        and retry.data == 'Dandiset is currently being published'
    ):
        raise PublicationStuckError(f'{info["status"]} after worker failure, retry: {retry.data}')

    assert info['status'] == Version.Status.INVALID, info
    assert info['version_validation_errors'], info
    assert retry.status_code == status.HTTP_400_BAD_REQUEST, retry.data
