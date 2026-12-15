from __future__ import annotations

from unittest.mock import patch

from django.db import transaction
import pytest
from rest_framework import status

from dandiapi.api.models import Version
from dandiapi.api.services.metadata import validate_asset_metadata, validate_version_metadata
from dandiapi.api.tests.factories import DraftVersionFactory, UserFactory


class PublicationStuckError(Exception):
    """A failed publication left the draft locked and blocked a retry."""


@pytest.mark.ai_generated
@pytest.mark.django_db(transaction=True)
@pytest.mark.xfail(
    strict=True,
    raises=PublicationStuckError,
    reason='dandi/dandi-archive#2966: a failed publication leaves the draft Publishing',
)
def test_publication_failure_recovers_draft(api_client, draft_asset):
    user = UserFactory.create()
    draft = DraftVersionFactory.create(dandiset__owners=[user])
    draft.assets.add(draft_asset)
    validate_asset_metadata(asset=draft_asset)
    validate_version_metadata(version=draft)
    draft.refresh_from_db()
    assert draft.publishable
    draft_asset.refresh_from_db()
    original_metadata = draft_asset.metadata

    api_client.force_authenticate(user=user)
    url = f'/api/dandisets/{draft.dandiset.identifier}/versions/draft/'

    @transaction.atomic
    def request_publication():
        response = api_client.post(f'{url}publish/')
        assert response.status_code == status.HTTP_202_ACCEPTED
        draft.refresh_from_db()
        assert draft.status == Version.Status.PUBLISHING

    # The eager task runs on commit. Fail after it writes the version and assets.
    with (
        patch(
            'dandiapi.api.services.publish.audit.publish_dandiset',
            side_effect=RuntimeError('Publication audit failed'),
        ),
        pytest.raises(RuntimeError, match='Publication audit failed'),
    ):
        request_publication()

    assert not draft.dandiset.versions.exclude(version='draft').exists()
    draft_asset.refresh_from_db()
    assert not draft_asset.published
    assert draft_asset.metadata == original_metadata

    info = api_client.get(f'{url}info/')
    assert info.status_code == status.HTTP_200_OK
    retry = api_client.post(f'{url}publish/')
    if (
        info.data['status'] == Version.Status.PUBLISHING
        and not info.data['version_validation_errors']
        and retry.status_code == status.HTTP_423_LOCKED
        and retry.data == 'Dandiset is currently being published'
    ):
        raise PublicationStuckError(retry.data)

    assert info.data['status'] == Version.Status.INVALID
    assert info.data['version_validation_errors']
    assert retry.status_code == status.HTTP_400_BAD_REQUEST
