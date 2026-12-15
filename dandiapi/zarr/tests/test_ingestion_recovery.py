from __future__ import annotations

from unittest.mock import patch

import pytest
from rest_framework import status

from dandiapi.api.tests.factories import UserFactory
from dandiapi.zarr.models import ZarrArchive, ZarrArchiveStatus
from dandiapi.zarr.tasks import ingest_deferred_zarr_archives


class ZarrIngestionStuckError(Exception):
    """A failed ingestion left the Zarr Ingesting and blocked another finalize request."""


@pytest.mark.ai_generated
@pytest.mark.django_db(transaction=True)
@pytest.mark.xfail(
    strict=True,
    raises=ZarrIngestionStuckError,
    reason='dandi/dandi-archive#2219: a failed storage listing leaves the Zarr Ingesting',
)
def test_zarr_ingestion_failure_allows_retry(api_client, zarr_archive_factory, zarr_file_factory):
    user = UserFactory.create()
    zarr = zarr_archive_factory(dandiset__owners=[user])
    uploaded_file = zarr_file_factory(zarr_archive=zarr, path='.zgroup', blob=b'{"zarr_format": 2}')
    api_client.force_authenticate(user=user)
    url = f'/api/zarr/{zarr.zarr_id}/finalize/'

    # The eager task lists files after committing the Ingesting status.
    with (
        patch('dandiapi.zarr.tasks.yield_files_s3', side_effect=RuntimeError('S3 listing failed')),
        pytest.raises(RuntimeError, match='S3 listing failed'),
    ):
        api_client.post(url)

    zarr.refresh_from_db()
    assert zarr.checksum is None
    assert zarr.file_count == zarr.size == 0
    if zarr.status == ZarrArchiveStatus.UPLOADED:
        ingest_deferred_zarr_archives.delay()
    else:
        retry = api_client.post(url)
        if (
            zarr.status == ZarrArchiveStatus.INGESTING
            and retry.status_code == status.HTTP_400_BAD_REQUEST
            and retry.data == ZarrArchive.INGEST_ERROR_MSG
        ):
            raise ZarrIngestionStuckError(retry.data)
        assert zarr.status == ZarrArchiveStatus.PENDING
        assert retry.status_code == status.HTTP_204_NO_CONTENT

    zarr.refresh_from_db()
    assert zarr.status == ZarrArchiveStatus.COMPLETE
    assert zarr.checksum
    assert zarr.file_count == 1
    assert zarr.size == uploaded_file.size
