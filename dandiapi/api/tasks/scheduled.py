"""
Define and register any scheduled celery tasks.

This module is imported from celery.py in a post-app-load hook.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import timedelta
import time
from typing import TYPE_CHECKING

from celery import shared_task
from celery.schedules import crontab
from celery.utils.log import get_task_logger
from django.conf import settings
from django.contrib.auth.models import User
from django.db import connection
from django.db.models import Exists, OuterRef
from django.db.models.query_utils import Q
from django.utils import timezone

from dandiapi.api.mail import send_pending_users_message
from dandiapi.api.models import UserMetadata, Version
from dandiapi.api.models.asset import Asset
from dandiapi.api.models.dandiset import Dandiset
from dandiapi.api.models.stats import ApplicationStats
from dandiapi.api.services.garbage_collection import garbage_collect
from dandiapi.api.services.metadata import version_aggregate_assets_summary
from dandiapi.api.services.metadata.exceptions import VersionMetadataConcurrentlyModifiedError
from dandiapi.api.tasks import (
    validate_asset_metadata_task,
    validate_version_metadata_task,
    write_manifest_files,
)
from dandiapi.zarr.models import ZarrArchiveStatus
from dandiapi.zarr.tasks import delete_expired_zarr_upload_urls, ingest_deferred_zarr_archives

if TYPE_CHECKING:
    from collections.abc import Iterable

    from celery.app.base import Celery

logger = get_task_logger(__name__)

# An asset can only be validated once the checksum of its blob or zarr has been computed.
VALIDATABLE_ASSET_Q = (Q(blob__isnull=False) & Q(blob__sha256__isnull=False)) | (
    Q(zarr__isnull=False)
    & Q(zarr__checksum__isnull=False)
    & Q(zarr__status=ZarrArchiveStatus.COMPLETE)
)

# The longest that validation of a pending draft version is deferred while it still has assets
# awaiting validation.
MAX_VERSION_VALIDATION_DEFERRAL = timedelta(hours=1)


def throttled_iterator(iterable: Iterable, max_per_second: int = 100) -> Iterable:
    """
    Yield items from iterable, throttling to max_per_second.

    This is useful for putting messages on a queue, where you don't want to
    overwhelm the queue with too many messages at once.
    """
    for item in iterable:
        yield item
        time.sleep(1 / max_per_second)


@shared_task(
    soft_time_limit=300,
    autoretry_for=(VersionMetadataConcurrentlyModifiedError,),
    retry_backoff=True,
)
def aggregate_assets_summary_task(version_id: int):
    version = Version.objects.get(id=version_id)
    version_aggregate_assets_summary(version)


@shared_task(soft_time_limit=30)
def validate_pending_asset_metadata():
    validatable_assets = (
        Asset.objects.filter(status=Asset.Status.PENDING)
        .filter(VALIDATABLE_ASSET_Q)
        .values_list('id', flat=True)
    )
    validatable_assets_count = validatable_assets.count()
    if validatable_assets_count > 0:
        logger.info('Found %s assets to validate', validatable_assets_count)
        for asset_id in throttled_iterator(validatable_assets.iterator()):
            validate_asset_metadata_task.delay(asset_id)
    else:
        logger.debug('Found no assets to validate')


@shared_task(soft_time_limit=20)
def validate_draft_version_metadata():
    # Each asset that becomes valid sets its draft version back to PENDING, so validating a
    # version (which also re-aggregates its assetsSummary and rewrites its manifests) is wasted
    # work while it still has assets that are about to be validated. Defer those versions until
    # their assets have been validated.
    assets_awaiting_validation = Asset.objects.filter(
        VALIDATABLE_ASSET_Q, versions=OuterRef('pk'), status=Asset.Status.PENDING
    )
    # Don't defer indefinitely, so that an asset stuck in PENDING can't block its version. A
    # version that has never been validated is not deferred at all.
    validation_overdue = Q(last_validated__isnull=True) | Q(
        last_validated__lt=timezone.now() - MAX_VERSION_VALIDATION_DEFERRAL
    )

    # Select only the id of draft versions that have status PENDING
    pending_draft_versions = (
        Version.objects.filter(status=Version.Status.PENDING, version='draft')
        .filter(~Exists(assets_awaiting_validation) | validation_overdue)
        .values_list('id', flat=True)
    )
    pending_draft_versions_count = pending_draft_versions.count()
    if pending_draft_versions_count > 0:
        logger.info('Found %s versions to validate', pending_draft_versions_count)
        for draft_version_id in pending_draft_versions.iterator():
            validate_version_metadata_task.delay(draft_version_id)
            aggregate_assets_summary_task.delay(draft_version_id)

            # Revalidation should be triggered every time a version is modified,
            # so now is a good time to write out the manifests as well.
            write_manifest_files.delay(draft_version_id)
    else:
        logger.debug('Found no versions to validate')


@shared_task(soft_time_limit=20)
def send_pending_users_email() -> None:
    """Send an email to admins listing users with status set to PENDING."""
    pending_users = User.objects.filter(metadata__status=UserMetadata.Status.PENDING)
    if pending_users.exists():
        send_pending_users_message(pending_users)


REFRESH_MATERIALIZED_VIEW_TIMEOUT = timedelta(minutes=3).total_seconds()


@shared_task(soft_time_limit=REFRESH_MATERIALIZED_VIEW_TIMEOUT)
def refresh_materialized_view_search() -> None:
    """
    Execute a REFRESH MATERIALIZED VIEW query to update the view used by asset search.

    Note that this is a "concurrent" refresh, which means that the view will be
    updated without locking the table.
    """
    with connection.cursor() as cursor:
        # This query may take a long time, so we explicitly set a timeout with
        # postgres that is slightly less (5 seconds) than the Celery soft_time_limit to
        # avoid it running too long.
        # Note that setting Celery time limits alone is not sufficient. If the task times out,
        # Celery will stop the Python execution, but not the DB query.
        cursor.execute('BEGIN;')
        statement_timeout = (REFRESH_MATERIALIZED_VIEW_TIMEOUT * 1000) - 5000
        cursor.execute('SET LOCAL statement_timeout = %s;', [statement_timeout])
        cursor.execute('REFRESH MATERIALIZED VIEW CONCURRENTLY asset_search;')
        cursor.execute('COMMIT;')


@shared_task(soft_time_limit=60)
def garbage_collection() -> None:
    garbage_collect()


@shared_task(soft_time_limit=60)
def compute_application_stats() -> None:
    ApplicationStats.objects.create(
        dandiset_count=Dandiset.objects.count(),
        published_dandiset_count=Dandiset.published_count(),
        user_count=User.objects.filter(metadata__status=UserMetadata.Status.APPROVED).count(),
        size=Asset.total_size(),
    )


def register_scheduled_tasks(sender: Celery, **kwargs):
    """Register tasks with a celery beat schedule."""
    logger.info(
        'Registering scheduled tasks for %s. DANDI_VALIDATION_JOB_INTERVAL is %s seconds.',
        sender,
        settings.DANDI_VALIDATION_JOB_INTERVAL,
    )
    # Check for any draft versions that need validation every minute
    sender.add_periodic_task(
        timedelta(seconds=settings.DANDI_VALIDATION_JOB_INTERVAL),
        validate_draft_version_metadata.s(),
        expires=timedelta(seconds=settings.DANDI_VALIDATION_JOB_INTERVAL).total_seconds(),
    )
    # Check for any assets that need validation every minute
    sender.add_periodic_task(
        timedelta(seconds=settings.DANDI_VALIDATION_JOB_INTERVAL),
        validate_pending_asset_metadata.s(),
        expires=timedelta(seconds=settings.DANDI_VALIDATION_JOB_INTERVAL).total_seconds(),
    )

    # Ingest any zarrs whose ingestion was deferred due to outstanding upload URLs
    sender.add_periodic_task(
        settings.DANDI_DEFERRED_INGESTION_RETRY_INTERVAL,
        ingest_deferred_zarr_archives.s(),
        expires=settings.DANDI_DEFERRED_INGESTION_RETRY_INTERVAL.total_seconds(),
    )
    # Delete records of zarr upload URLs which have expired
    sender.add_periodic_task(timedelta(hours=1), delete_expired_zarr_upload_urls.s())

    # Send daily email to admins containing a list of users awaiting approval
    sender.add_periodic_task(crontab(hour=0, minute=0), send_pending_users_email.s())

    # Refresh the materialized view used by asset search every 10 mins.
    # TODO: temporarily disabled, re-enable by uncommenting
    # sender.add_periodic_task(timedelta(minutes=10), refresh_materialized_view_search.s())

    # Refresh the application stats every 6 hours
    sender.add_periodic_task(timedelta(hours=6), compute_application_stats.s())

    # Run garbage collection once a day
    # TODO: enable this once we're ready to run garbage collection automatically
    # sender.add_periodic_task(timedelta(days=1), garbage_collection.s())
