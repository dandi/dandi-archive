from __future__ import annotations

import pytest
from rest_framework import status
from rest_framework.test import APIClient

from dandiapi.api.tests.factories import UserFactory
from dandiapi.zarr.models import ZarrArchive, ZarrArchiveStatus
from dandiapi.zarr.tasks import ingest_deferred_zarr_archives
from dandiapi.zarr.tests.factories import ZarrArchiveFactory, ZarrFileFactory
from tests.async_integration.support import InjectedTaskError, task_gate

pytestmark = pytest.mark.ai_generated

LIST_ZARR_FILES = 'dandiapi.zarr.tasks.yield_files_s3'


class ZarrIngestionStuckError(Exception):
    """A failed ingestion left the Zarr Ingesting and prevented another finalize."""


@pytest.fixture
def pending_zarr():
    user = UserFactory.create()
    zarr = ZarrArchiveFactory.create(dandiset__owners=[user])
    uploaded_file = ZarrFileFactory.create(
        zarr_archive=zarr, path='.zgroup', blob=b'{"zarr_format": 2}'
    )
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f'Token {user.auth_token.key}')
    url = f'/api/zarr/{zarr.zarr_id}/'
    return zarr, uploaded_file, client, url


def _zarr_info(client, url):
    response = client.get(url)
    assert response.status_code == status.HTTP_200_OK, response.data
    return response.data


def _assert_zarr_complete(client, url, uploaded_file):
    info = _zarr_info(client, url)
    assert info['status'] == ZarrArchiveStatus.COMPLETE
    assert info['checksum']
    assert info['file_count'] == 1
    assert info['size'] == uploaded_file.size


def test_worker_finalizes_zarr_from_storage(pending_zarr):
    zarr, uploaded_file, client, url = pending_zarr
    with task_gate(LIST_ZARR_FILES, match=zarr.s3_path(''), mode='observe') as gate:
        response = client.post(f'{url}finalize/')
        assert response.status_code == status.HTTP_204_NO_CONTENT, response.data
        assert gate.outcome() == 'SUCCESS'

    _assert_zarr_complete(client, url, uploaded_file)


@pytest.mark.xfail(
    strict=True,
    raises=ZarrIngestionStuckError,
    reason='dandi/dandi-archive#2219: a failed storage listing leaves the Zarr Ingesting',
)
def test_worker_ingestion_failure_leaves_zarr_recoverable(pending_zarr):
    zarr, uploaded_file, client, url = pending_zarr
    # The worker commits Ingesting before listing objects. An injected listing
    # failure reproduces the stuck state reported in #2219. The cause of the
    # production incidents remains unresolved.
    with task_gate(LIST_ZARR_FILES, match=zarr.s3_path(''), mode='fail') as gate:
        response = client.post(f'{url}finalize/')
        assert response.status_code == status.HTTP_204_NO_CONTENT, response.data
        gate.wait()
        assert _zarr_info(client, url)['status'] == ZarrArchiveStatus.INGESTING
        gate.release()
        assert gate.outcome() == 'FAILURE'
        assert gate.failure_type() == (
            f'{InjectedTaskError.__module__}.{InjectedTaskError.__qualname__}'
        )

    info = _zarr_info(client, url)
    assert info['checksum'] is None
    assert info['file_count'] == info['size'] == 0
    if info['status'] == ZarrArchiveStatus.INGESTING:
        retry = client.post(f'{url}finalize/')
        assert retry.status_code == status.HTTP_400_BAD_REQUEST, retry.data
        assert retry.data == ZarrArchive.INGEST_ERROR_MSG
        raise ZarrIngestionStuckError(f'{info["status"]} after worker failure, retry: {retry.data}')

    # The owner can finalize a Pending Zarr again. The deferred ingestion
    # scheduler can pick up an Uploaded Zarr.
    assert info['status'] in {ZarrArchiveStatus.PENDING, ZarrArchiveStatus.UPLOADED}, info

    with task_gate(LIST_ZARR_FILES, match=zarr.s3_path(''), mode='observe') as retry_gate:
        if info['status'] == ZarrArchiveStatus.PENDING:
            response = client.post(f'{url}finalize/')
            assert response.status_code == status.HTTP_204_NO_CONTENT, response.data
        else:
            retry_sweep = ingest_deferred_zarr_archives.apply_async(ignore_result=False)
            retry_sweep.get(timeout=30)
        assert retry_gate.outcome() == 'SUCCESS'

    _assert_zarr_complete(client, url, uploaded_file)
