from __future__ import annotations

from typing import TYPE_CHECKING

from celery.utils.log import get_task_logger
from dandischema.conf import get_instance_config
import dandischema.exceptions
from dandischema.metadata import aggregate_assets_summary, validate
from django.conf import settings
from django.db import transaction
from django.utils import timezone

from dandiapi.api.models import Asset, Version
from dandiapi.api.services.metadata.exceptions import (
    AssetHasBeenPublishedError,
    VersionHasBeenPublishedError,
)
from dandiapi.api.services.publish import _build_publishable_version_from_draft
from dandiapi.api.tasks import write_manifest_files

if TYPE_CHECKING:
    import jsonschema.exceptions

logger = get_task_logger(__name__)


def _encode_pydantic_error(error) -> dict[str, str]:
    # `loc` may be an empty tuple, e.g. for an error raised by a top-level
    # `@model_validator`, which attaches the error to the model root. Mirror how
    # `_encode_jsonschema_error` tolerates an empty path so we don't IndexError.
    loc = error['loc']
    return {'field': str(loc[0]) if loc else '', 'message': error['msg']}


def _encode_jsonschema_error(error: jsonschema.exceptions.ValidationError) -> dict[str, str]:
    return {'field': '.'.join([str(p) for p in error.path]), 'message': error.message}


def _collect_validation_errors(
    error: dandischema.exceptions.ValidationError,
) -> list[dict[str, str]]:
    if type(error) is dandischema.exceptions.PydanticValidationError:
        encoder = _encode_pydantic_error
    elif type(error) is dandischema.exceptions.JsonschemaValidationError:
        encoder = _encode_jsonschema_error
    else:
        raise error
    return [encoder(error) for error in error.errors]


def validate_asset_metadata(*, asset: Asset) -> bool:
    logger.info('Validating asset metadata for asset %s', asset.id)

    # Published assets are immutable
    if asset.published:
        raise AssetHasBeenPublishedError

    # track the state of the asset before to use optimistic locking
    asset_state = asset.status

    with transaction.atomic():
        try:
            metadata = asset.published_metadata()
            validate(metadata, schema_key='PublishedAsset', json_validation=True)
            logger.info('Successfully validated asset %s', asset.id)
            asset.status = Asset.Status.VALID
            asset.validation_errors = []
        except dandischema.exceptions.ValidationError as e:
            logger.info('Error while validating asset %s', asset.id)
            asset.status = Asset.Status.INVALID

            validation_errors = _collect_validation_errors(e)
            asset.validation_errors = validation_errors
        except ValueError as e:
            # A bare ValueError is thrown when dandischema generates its own exceptions, like a
            # mismatched schemaVersion.
            asset.status = Asset.Status.INVALID
            asset.validation_errors = [{'field': '', 'message': str(e)}]

        updated_asset = Asset.objects.filter(
            id=asset.id, status=asset_state, metadata=asset.metadata, published=False
        ).update(status=asset.status, validation_errors=asset.validation_errors)
        if updated_asset:
            # The draft versions this asset belongs to need their assetsSummary aggregated anew,
            # and to be validated with it
            asset.versions.filter(version='draft').exclude(status=Version.Status.PUBLISHING).update(
                status=Version.Status.PENDING, modified=timezone.now()
            )
        else:
            logger.info('Asset %s was modified while validating', asset.id)

        return updated_asset


def _aggregate_assets_summary(version: Version) -> dict:
    return aggregate_assets_summary(
        asset.full_metadata
        for asset in version.assets.filter(status=Asset.Status.VALID)
        .select_related('blob', 'zarr', 'zarr__dandiset')
        .iterator()
    )


def validate_version_metadata(*, version: Version) -> None:  # noqa: C901
    def _build_validatable_version_metadata(version: Version) -> dict:
        schema_config = get_instance_config()

        # since Version.Status.VALID is a proxy for a version being publishable, we need to
        # validate against the PublishedDandiset schema even though we lack several things
        # at validation time: id, url, and doi. this tricks the validator into
        # giving us the useful errors we need but ignoring the other errors we can't satisfy yet.
        publishable_version = _build_publishable_version_from_draft(version)
        metadata_for_validation = publishable_version.metadata

        metadata_for_validation['id'] = (
            f'{schema_config.instance_name}:'
            f'{publishable_version.dandiset.identifier}/{publishable_version.version}'
        )
        metadata_for_validation['url'] = (
            f'{settings.DANDI_WEB_APP_URL}/dandiset/'
            f'{publishable_version.dandiset.identifier}/{publishable_version.version}'
        )
        metadata_for_validation['doi'] = (
            f'{schema_config.doi_prefix}/{schema_config.instance_name.lower()}.123456/0.123456.1234'
        )
        return metadata_for_validation

    def _get_version_validation_result(
        version: Version,
    ) -> tuple[Version.Status, list[dict[str, str]]]:
        try:
            validate(
                _build_validatable_version_metadata(version),
                schema_key='PublishedDandiset',
                json_validation=True,
            )
        except dandischema.exceptions.ValidationError as e:
            logger.info('Error while validating version %s', version.id)
            return (Version.Status.INVALID, _collect_validation_errors(e))
        except ValueError as e:
            # A bare ValueError is thrown when dandischema generates its own exceptions, like a
            # mismatched schemaVersion.
            logger.info('Error while validating version %s', version.id)
            return (Version.Status.INVALID, [{'field': '', 'message': str(e)}])

        logger.info('Successfully validated version %s', version.id)
        return (Version.Status.VALID, [])

    version_id = version.id
    logger.info('Validating dandiset metadata for version %s', version_id)

    # Published versions are immutable
    if version.version != 'draft':
        raise VersionHasBeenPublishedError

    # Aggregating the assets may take minutes, so it is done before locking the version, and
    # counts only if nothing changed meanwhile: any change to the version or to its assets sets
    # `modified`.
    version_qs = Version.objects.filter(id=version_id)
    modified = (
        version_qs.filter(status=Version.Status.PENDING).values_list('modified', flat=True).first()
    )
    if modified is None:
        logger.info('Version %s is gone or not pending, skipping validation', version_id)
        return
    assets_summary, aggregation_errors = None, []
    try:
        assets_summary = _aggregate_assets_summary(version)
    except (KeyError, TypeError, ValueError) as e:
        # E.g. the current dandischema refusing assets which an earlier one found valid. Left
        # pending, the version would be tried again every minute.
        logger.exception('Cannot aggregate the assets of version %s', version_id)
        aggregation_errors = [{'field': 'assetsSummary', 'message': f'Cannot aggregate: {e!r}'}]

    with transaction.atomic():
        # validating version metadata needs to lock the version to avoid racing with
        # other modifications.
        version_qs = version_qs.select_for_update()
        current_version = version_qs.first()

        # The version may have been deleted, or validated by another run, meanwhile
        if current_version is None or current_version.status != Version.Status.PENDING:
            logger.info('Version %s is gone or validated meanwhile, skipping', version_id)
            return

        stored = (
            current_version.status,
            current_version.validation_errors,
            current_version.metadata.get('assetsSummary'),
        )
        if assets_summary is not None:
            current_version.metadata['assetsSummary'] = assets_summary
        status, errors = _get_version_validation_result(current_version)

        # Errors of the assetsSummary are reported only if it is of all the assets as they are
        # now. It is of the valid ones, and until all are such the version cannot be published
        # anyway, and gets pending again whenever an asset is validated.
        changed = current_version.modified != modified
        all_valid = not current_version.assets.exclude(status=Asset.Status.VALID).exists()
        if aggregation_errors or changed or not all_valid:
            errors = [
                e for e in errors if not e['field'].startswith('assetsSummary')
            ] + aggregation_errors
            status = Version.Status.INVALID if errors else Version.Status.VALID
        if changed:
            logger.info('Version %s changed while aggregating, leaving it pending', version_id)
            status = Version.Status.PENDING

        # A run finding nothing new must not set `modified`, or runs overlapping on a large
        # dandiset would keep each other from ever concluding.
        if (status, errors, current_version.metadata.get('assetsSummary')) != stored:
            version_qs.update(
                status=status,
                validation_errors=errors,
                metadata=current_version.metadata,
                modified=timezone.now(),
            )
            # After the commit, for the manifests to have the assetsSummary just stored
            transaction.on_commit(lambda: write_manifest_files.delay(version_id))
