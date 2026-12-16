from __future__ import annotations

import datetime
from typing import TYPE_CHECKING

from dandischema.conf import get_instance_config
from dandischema.metadata import aggregate_assets_summary, migrate, validate
from django.contrib.auth.models import User
from django.db import transaction
from more_itertools import ichunked

from dandiapi.api import doi
from dandiapi.api.asset_paths import add_version_asset_paths
from dandiapi.api.models import Asset, Dandiset, Version
from dandiapi.api.services import audit
from dandiapi.api.services.exceptions import NotAllowedError
from dandiapi.api.services.permissions.dandiset import is_dandiset_owner
from dandiapi.api.services.publish.exceptions import (
    DandisetAlreadyPublishedError,
    DandisetAlreadyPublishingError,
    DandisetBeingValidatedError,
    DandisetInvalidMetadataError,
    DandisetNotLockedError,
    DandisetValidationPendingError,
    DandisetZarrsNotCompleteError,
)
from dandiapi.api.tasks import write_manifest_files
from dandiapi.zarr.models import ZarrArchive, ZarrArchiveStatus

if TYPE_CHECKING:
    from django.db.models import QuerySet


def publish_asset(*, asset: Asset) -> None:
    with transaction.atomic():
        # Lock asset to ensure it doesn't change out from under us while publishing
        locked_asset = Asset.objects.select_for_update().get(id=asset.id)

        if locked_asset.published:
            raise RuntimeError('Asset is already published')
        if locked_asset.status != Asset.Status.VALID:
            raise RuntimeError('Asset does not have VALID status')

        # Publish the asset
        locked_asset.metadata = asset.published_metadata()
        locked_asset.published = True
        locked_asset.save()


def _lock_unpublished_draft_zarrs(dandiset_id: int) -> list[ZarrArchive]:
    """
    Lock and return all unpublished zarr archives referenced by the draft version of a dandiset.

    This MUST be called before locking the draft version itself. Zarr ingestion and the zarr
    modification endpoints lock the zarr archive before touching the version, so acquiring
    locks in the same order here avoids deadlocks. Holding these locks also guarantees that no
    zarr can be modified between checking its state and changing the draft version status.
    """
    draft_zarr_ids = Asset.objects.filter(
        versions__dandiset_id=dandiset_id,
        versions__version='draft',
        zarr__isnull=False,
    ).values('zarr_id')

    return list(
        ZarrArchive.objects.filter(id__in=draft_zarr_ids, published=False)
        .order_by('id')
        .select_for_update()
    )


def _lock_dandiset_for_publishing(*, user: User, dandiset: Dandiset) -> None:  # noqa: C901
    """
    Prepare a dandiset to be published by locking it and setting its status to PUBLISHING.

    This function MUST be called before _publish_dandiset is called.
    """
    if not is_dandiset_owner(dandiset, user):
        raise NotAllowedError

    if dandiset.embargo_status != Dandiset.EmbargoStatus.OPEN:
        raise NotAllowedError('Operation only allowed on OPEN dandisets', 400)

    with transaction.atomic():
        # The zarrs MUST be locked before the draft version. Zarr ingestion locks a zarr and then
        # updates (and therefore locks) the draft version, so acquiring these locks in the
        # opposite order here could deadlock with a concurrent ingestion.
        draft_zarrs = _lock_unpublished_draft_zarrs(dandiset.id)
        draft_version: Version = dandiset.versions.select_for_update().get(version='draft')

        if not draft_version.publishable:
            match draft_version.status:
                case Version.Status.PUBLISHED:
                    raise DandisetAlreadyPublishedError
                case Version.Status.PUBLISHING:
                    raise DandisetAlreadyPublishingError
                case Version.Status.VALIDATING:
                    raise DandisetBeingValidatedError
                case Version.Status.INVALID:
                    raise DandisetInvalidMetadataError
                case Version.Status.PENDING:
                    raise DandisetValidationPendingError
                case Version.Status.VALID:
                    raise DandisetInvalidMetadataError
                case other:
                    raise NotImplementedError(
                        f'Draft version of dandiset {dandiset.identifier} '
                        f'has unknown status "{other}".'
                    )

        # Any zarr archives which are to be published must be fully ingested. Since these zarrs
        # are locked, and the zarr endpoints refuse modifications while the draft version is
        # PUBLISHING, they cannot change between here and when they're marked as published.
        # Ingestion also verifies that no outstanding upload URL can change a COMPLETE zarr.
        if any(zarr.status != ZarrArchiveStatus.COMPLETE for zarr in draft_zarrs):
            raise DandisetZarrsNotCompleteError

        # A draft validated before the last deployment may no longer be migratable. Refuse it
        # here, as `_publish_dandiset` failing on it would leave the draft PUBLISHING.
        try:
            _migrate_metadata(draft_version.metadata)
        except ValueError as e:
            raise DandisetInvalidMetadataError(str(e)) from e

        draft_version.status = Version.Status.PUBLISHING
        draft_version.save()


def _migrate_metadata(metadata: dict) -> dict:
    """
    Return a copy of a draft's metadata in the current schema version.

    A draft may still be in the schema version it was last saved with.

    :raises ValueError: if the metadata cannot be migrated
    """
    try:
        return migrate(metadata, skip_validation=True)
    except TypeError as e:
        # `migrate` does not check the types of what it goes through. Report it the way it
        # reports the metadata it refuses.
        raise ValueError(f'Cannot migrate metadata to the current schema version: {e!r}') from e


def _build_publishable_version_from_draft(draft_version: Version) -> Version:
    publishable_version_metadata = _migrate_metadata(draft_version.metadata)

    now = datetime.datetime.now(datetime.UTC)
    # inject the publishedBy and datePublished fields
    publishable_version_metadata.update(
        {
            'publishedBy': draft_version.published_by(now),
            'datePublished': now.isoformat(),
        }
    )

    release_notes = draft_version.release_notes
    if release_notes:
        publishable_version_metadata['releaseNotes'] = release_notes

    return Version(
        dandiset=draft_version.dandiset,
        name=draft_version.name,
        metadata=publishable_version_metadata,
        release_notes=draft_version.release_notes,
        status=Version.Status.VALID,
        version=Version.next_published_version(draft_version.dandiset),
    )


def _publish_dandiset(dandiset_id: int, user_id: int) -> None:
    """
    Publish a dandiset.

    Calling `_lock_dandiset_for_publishing()` is a precondition for calling this function.
    """
    with transaction.atomic():
        draft_zarrs = _lock_unpublished_draft_zarrs(dandiset_id)
        old_version: Version = Version.objects.select_for_update().get(
            dandiset_id=dandiset_id,
            version='draft',
        )

        if old_version.status != Version.Status.PUBLISHING:
            raise DandisetNotLockedError(
                'Dandiset must be in PUBLISHING state. Call `_lock_dandiset_for_publishing()` '
                'before this function.'
            )

        # This should already be guaranteed by `_lock_dandiset_for_publishing()`
        if any(zarr.status != ZarrArchiveStatus.COMPLETE for zarr in draft_zarrs):
            raise DandisetZarrsNotCompleteError

        # Mark all zarrs contained in this version as published, preventing any future changes
        ZarrArchive.objects.filter(id__in=[zarr.id for zarr in draft_zarrs]).update(published=True)

        new_version: Version = _build_publishable_version_from_draft(old_version)
        new_version.save()

        # Bulk create the join table rows to optimize linking assets to new_version
        AssetVersions = Version.assets.through  # noqa: N806

        # Add a new many-to-many association directly to any already published assets
        already_published_assets: QuerySet[Asset] = old_version.assets.filter(published=True)

        # Batch bulk creates to avoid blowing up memory when there are a lot of assets
        for asset_ids_batch in ichunked(
            already_published_assets.values_list('id', flat=True).iterator(), 5_000
        ):
            AssetVersions.objects.bulk_create(
                [
                    AssetVersions(asset_id=asset_id, version_id=new_version.id)
                    for asset_id in asset_ids_batch
                ]
            )

        draft_assets: QuerySet[Asset] = old_version.assets.filter(published=False)

        # Batch bulk creates to avoid blowing up memory when there are a lot of assets
        for asset_ids_batch in ichunked(
            draft_assets.values_list('id', flat=True).iterator(), 5_000
        ):
            AssetVersions.objects.bulk_create(
                [
                    AssetVersions(asset_id=asset_id, version_id=new_version.id)
                    for asset_id in asset_ids_batch
                ]
            )

        # Publish any draft assets
        for draft_asset in draft_assets.iterator():
            publish_asset(asset=draft_asset)

        # Since all assets in new_version are published, their metadata is already compliant,
        # and there is no need to use `.full_metadata`
        new_version.metadata['assetsSummary'] = aggregate_assets_summary(
            new_version.assets.values_list('metadata', flat=True).iterator()
        )
        new_version.save()

        # Add asset paths with new version
        add_version_asset_paths(version=new_version)

        # Leave the draft as it was published: in the current schema version, and with the
        # finalized assetsSummary, in case it wasn't up to date before starting the publish.
        old_version.metadata = _migrate_metadata(old_version.metadata)
        old_version.metadata['assetsSummary'] = new_version.metadata['assetsSummary']
        # Set the version of the draft to PUBLISHED so that it cannot be published again without
        # being modified and revalidated
        old_version.status = Version.Status.PUBLISHED
        old_version.save()

        # Inject a dummy DOI so the metadata is valid
        schema_config = get_instance_config()
        new_version.metadata['doi'] = (
            f'{schema_config.doi_prefix}/{schema_config.instance_name.lower()}.123456/0.123456.1234'
        )

        validate(new_version.metadata, schema_key='PublishedDandiset', json_validation=True)

        def _create_doi(version_id: int):
            version = Version.objects.get(id=version_id)
            version.doi = doi.create_doi(version)
            version.save()

        # Call _create_doi before writing manifest files, so that the new DOI is included in the
        # manifests. If DOI creation fails, proceed to writing manifests anyway, to maintain
        # existing behavior.
        transaction.on_commit(lambda: _create_doi(new_version.id), robust=True)
        transaction.on_commit(lambda: write_manifest_files.delay(new_version.id))
        # The draft's own metadata changed above. Its asset manifests, as costly to write as
        # the published version's, are left for the draft's next change, as they were before.
        transaction.on_commit(lambda: write_manifest_files.delay(old_version.id, assets=False))

        user = User.objects.get(id=user_id)
        audit.publish_dandiset(
            dandiset=new_version.dandiset, user=user, version=new_version.version
        )


def publish_dandiset(*, user: User, dandiset: Dandiset, release_notes: str | None = None) -> None:
    from dandiapi.api.tasks import publish_dandiset_task

    with transaction.atomic():
        _lock_dandiset_for_publishing(user=user, dandiset=dandiset)

        Version.objects.filter(dandiset=dandiset, version='draft').update(
            release_notes=release_notes or ''
        )

        transaction.on_commit(lambda: publish_dandiset_task.delay(dandiset.id, user.id))
