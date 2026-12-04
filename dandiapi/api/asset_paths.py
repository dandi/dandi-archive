from __future__ import annotations

from typing import TYPE_CHECKING

from django.db import IntegrityError, transaction
from django.db.models import Count, F, OuterRef, QuerySet, Subquery, Sum
from django.db.models.functions import Coalesce
from tqdm import tqdm

from dandiapi.api.models.asset_paths import AssetPath, AssetPathRelation
from dandiapi.api.models.version import Version

# Import models for type checking only (prevent cyclic imports)
if TYPE_CHECKING:
    from dandiapi.api.models import Asset
    from dandiapi.zarr.models import ZarrArchive


####################################################################
# Dandiset and version deletion will cascade to asset path deletion.
# Thus, no explicit action is needed for these.
####################################################################


def extract_paths(path: str) -> list[str]:
    nodepaths: list[str] = path.split('/')
    for i in range(len(nodepaths))[1:]:
        nodepaths[i] = f'{nodepaths[i - 1]}/{nodepaths[i]}'

    return nodepaths


def get_root_paths(version: Version) -> QuerySet[AssetPath]:
    """Return all root paths for a version."""
    # Use prefetch_related here instead of select_related,
    # as otherwise the resulting join is very large
    qs = AssetPath.objects.prefetch_related('asset', 'asset__blob', 'asset__zarr')
    return qs.filter(version=version).exclude(path__contains='/').order_by('path')


def get_path_children(path: AssetPath, depth: int | None = 1) -> QuerySet[AssetPath]:
    """
    Get all children from an existing path.

    By default, returns only the direct children.
    If depth is `None`, all children will be returned, regardless of depth.
    """
    relation_qs = AssetPathRelation.objects.filter(parent=path).exclude(child=path)
    if depth is not None:
        relation_qs = relation_qs.filter(depth=depth)

    path_ids = relation_qs.values_list('child', flat=True).distinct()
    return (
        AssetPath.objects.select_related('asset', 'asset__blob', 'asset__zarr')
        .filter(id__in=path_ids)
        .order_by('path')
    )


def get_conflicting_paths(path: str, version: Version) -> list[str]:
    """Return a list of existing paths that conflict with the given path."""
    # Check that this path isn't already occupied by a "folder"
    # Database constraints ensure this queryset could return at most 1 result
    folder = AssetPath.objects.filter(version=version, path=path, asset__isnull=True).first()
    if folder:
        return list(get_path_children(folder, depth=None).values_list('path', flat=True))

    # Check that this path doesn't conflict with any existing "files"
    nodepaths = extract_paths(path)[:-1]
    return list(
        AssetPath.objects.filter(
            version=version, path__in=nodepaths, asset__isnull=False
        ).values_list('path', flat=True)
    )


def search_asset_paths(query: str, version: Version) -> QuerySet[AssetPath] | None:
    """Return all direct children of this path, if there are any."""
    if not query:
        return get_root_paths(version)

    # Ensure no trailing slash
    fixed_query = query.rstrip('/')

    # Retrieve path
    path = AssetPath.objects.filter(version=version, path=fixed_query).first()
    if path is None:
        return None

    return get_path_children(path)


def _update_version_totals(version: Version, *, files: int, size: int):
    """
    Add the given file count and size to the totals stored on a version.

    Negative values subtract. The update is performed in the database, relative to the current
    values, so the totals of the provided version instance are not updated.

    This must be the last thing an operation does, after it has modified all of its asset paths.
    Every change to the assets of a version waits on this row, so it should be locked as briefly as
    possible. Modifying further asset paths afterwards can also deadlock with another operation,
    which has modified those paths and is now waiting on this row.
    """
    if files == 0 and size == 0:
        return

    Version.objects.filter(id=version.id).update(
        asset_count=F('asset_count') + files,
        size=F('size') + size,
    )


@transaction.atomic
def reset_version_totals(version: Version) -> bool:
    """
    Set the totals stored on a version to the sum of its root paths.

    The totals of the provided version instance are updated as well. Returns whether the stored
    totals were changed.
    """
    # Lock the version before reading its paths. Every change to the asset paths of a version
    # updates the version last, so any change still in progress will apply itself to the totals
    # after this, and any change that has finished is included in the sums below.
    stored = Version.objects.select_for_update().values('asset_count', 'size').get(id=version.id)
    totals = get_root_paths(version).aggregate(
        asset_count=Coalesce(Sum('aggregate_files'), 0), size=Coalesce(Sum('aggregate_size'), 0)
    )
    Version.objects.filter(id=version.id).update(**totals)
    version.asset_count = totals['asset_count']
    version.size = totals['size']

    return stored != totals


def insert_asset_paths(asset: Asset, version: Version):
    """Add all intermediate paths from an asset and link them together."""
    try:
        # Get or create leaf path
        leaf, created = AssetPath.objects.get_or_create(
            path=asset.path, asset=asset, version=version
        )
    except IntegrityError as e:
        from dandiapi.api.services.asset.exceptions import AssetAlreadyExistsError

        # If there are simultaneous requests to create the same asset, this check constraint can
        # fail, and should be handled directly, rather than be allowed to bubble up
        if 'unique-version-path' in str(e):
            raise AssetAlreadyExistsError from e

        # Re-raise original exception otherwise
        raise

    # If the asset was not created, return early, as the work is already done
    if not created:
        return leaf

    # Create absolute paths (exclude leaf node)
    nodepaths = extract_paths(asset.path)[:-1]

    # Create nodes
    AssetPath.objects.bulk_create(
        [AssetPath(path=path, version=version, asset=None) for path in nodepaths],
        ignore_conflicts=True,
    )

    # Retrieve all paths
    paths = [*AssetPath.objects.filter(version=version, path__in=nodepaths).order_by('path'), leaf]

    # Create relations between paths
    links = []
    for i in range(len(paths)):
        links.extend(
            [
                AssetPathRelation(parent=paths[i], child=paths[j], depth=j - i)
                for j in range(len(paths))[i:]
            ]
        )

    # Create objects
    AssetPathRelation.objects.bulk_create(links, ignore_conflicts=True)

    return leaf


def _add_asset_paths(asset: Asset, version: Version) -> tuple[int, int]:
    """
    Add the paths of an asset to a version.

    Returns the resulting change to the file count and size of the version. The caller must apply
    these to the totals of the version, once it has finished modifying asset paths.
    """
    leaf = insert_asset_paths(asset, version)

    # Only increment if it hasn't been performed yet
    if leaf.aggregate_files == 1:
        return 0, 0

    # Increment the size and file count of all parent paths.
    # Get all relations (including leaf node)
    parent_ids = (
        AssetPathRelation.objects.filter(child=leaf)
        .distinct('parent')
        .values_list('parent', flat=True)
    )

    # Update size + file count
    AssetPath.objects.filter(id__in=parent_ids).update(
        aggregate_size=F('aggregate_size') + leaf.asset.size,
        aggregate_files=F('aggregate_files') + 1,
    )

    return 1, leaf.asset.size


def _delete_asset_paths(asset: Asset, version: Version) -> tuple[int, int]:
    """
    Delete the paths of an asset from a version.

    Returns the resulting change to the file count and size of the version, which are negative.
    The caller must apply these to the totals of the version, once it has finished modifying asset
    paths.
    """
    leaf: AssetPath | None = AssetPath.objects.filter(asset=asset, version=version).first()
    if leaf is None:
        return 0, 0

    # Fetch ancestors. Materialize the IDs now, as the relation rows backing this queryset are
    # cascade-deleted below, and they're needed afterwards to scope the delete.
    ancestor_ids = list(
        AssetPathRelation.objects.filter(child=leaf)
        .distinct('parent')
        .values_list('parent', flat=True)
    )

    # Get the previously computed size of the leaf node, not the current asset size,
    # in case the size of the AssetBlob/ZarrArchive that it points to has changed
    leaf_size = leaf.aggregate_size

    # Update parents.
    AssetPath.objects.filter(id__in=ancestor_ids).update(
        aggregate_size=F('aggregate_size') - leaf_size,
        aggregate_files=F('aggregate_files') - 1,
    )

    # An asset path always links to itself, so the above update should have
    # decremented the size and file number of the leaf asset path to zero.
    leaf.refresh_from_db()
    if leaf.aggregate_size != 0:
        raise RuntimeError('Remaining non-zero aggregate_size')
    if leaf.aggregate_files != 0:
        raise RuntimeError('Remaining non-zero aggregate_files')

    # Delete leaf node and any other now empty asset paths. Only the leaf and its
    # ancestors can have reached zero, so restrict the delete to those rows.
    AssetPath.objects.filter(id__in=ancestor_ids, aggregate_files=0).delete()

    return -1, -leaf_size


@transaction.atomic
def delete_asset_paths_many(assets: list[Asset], version: Version):
    """Delete the paths of many assets from a version, in one atomic operation."""
    leaf_ids = list(
        AssetPath.objects.filter(asset__in=assets, version=version).values_list('id', flat=True)
    )
    if not leaf_ids:
        return

    # Construct a subquery that summarizes the aggregate_size and file_count of all descendant
    # asset paths of the parent asset path, filtered to only include the provided assets.
    # This subquery can then be directly inserted into the asset path update query.
    deltas = (
        AssetPathRelation.objects.filter(child_id__in=leaf_ids, parent_id=OuterRef('id'))
        .order_by()
        .values('parent_id')
        .annotate(
            size=Sum('child__aggregate_size'),
            files=Count('child_id'),
        )
    )

    # Get the total size of the leaf paths before they're reduced to zero below, as it's
    # needed to update the totals of the version.
    leaf_size = AssetPath.objects.filter(id__in=leaf_ids).aggregate(
        size=Coalesce(Sum('aggregate_size'), 0)
    )['size']

    # Subtract the aggregate size and file count of all relevant child paths from all relevant
    # parent paths. This will also reduce all leaf asset paths to have a size and file count of
    # zero, since all asset paths point to themselves exactly once.
    ancestor_ids = AssetPathRelation.objects.filter(child_id__in=leaf_ids).values('parent_id')
    AssetPath.objects.filter(id__in=ancestor_ids).update(
        aggregate_size=F('aggregate_size') - Subquery(deltas.values('size')),
        aggregate_files=F('aggregate_files') - Subquery(deltas.values('files')),
    )

    # Ensure that none of the leaf nodes have a remaining size or file count
    if AssetPath.objects.filter(id__in=leaf_ids).exclude(aggregate_size=0).exists():
        raise RuntimeError('Remaining non-zero aggregate_size')
    if AssetPath.objects.filter(id__in=leaf_ids).exclude(aggregate_files=0).exists():
        raise RuntimeError('Remaining non-zero aggregate_files')

    # Delete leaf nodes and any other ancestor paths with no contained files
    AssetPath.objects.filter(id__in=ancestor_ids, aggregate_files=0).delete()

    _update_version_totals(version, files=-len(leaf_ids), size=-leaf_size)


@transaction.atomic
def add_asset_paths(asset: Asset, version: Version):
    files, size = _add_asset_paths(asset, version)
    _update_version_totals(version, files=files, size=size)


@transaction.atomic
def delete_asset_paths(asset: Asset, version: Version):
    files, size = _delete_asset_paths(asset, version)
    _update_version_totals(version, files=files, size=size)


@transaction.atomic
def add_version_asset_paths(version: Version):
    """Add every asset from a version."""
    # Just insert the asset paths, don't do aggregation yet (see below)
    for asset in tqdm(version.assets.all()):
        insert_asset_paths(asset, version)

    # Compute aggregate file size + count for each asset path, instead of when each asset
    # is added. This is done because updating the same row many times within a transaction is slow.
    # https://stackoverflow.com/a/60221875
    nodes = AssetPath.objects.filter(version=version, aggregate_files=0)
    for node in tqdm(nodes):
        child_link_ids = node.child_links.distinct('child_id').values_list('child_id', flat=True)
        child_leaves = AssetPath.objects.filter(id__in=child_link_ids, asset__isnull=False)

        # Get all aggregates
        sizes = child_leaves.aggregate(
            size=Coalesce(Sum('asset__blob__size'), 0), zsize=Coalesce(Sum('asset__zarr__size'), 0)
        )

        node.aggregate_files += child_leaves.count()
        node.aggregate_size += sizes['size'] + sizes['zsize']
        node.save()

    # Set the totals of the version to the sum of its root paths, which now account for
    # everything within it. These are set outright instead of incremented, so that this remains
    # correct if some paths had already been added.
    reset_version_totals(version)


@transaction.atomic
def add_zarr_paths(zarr: ZarrArchive):
    """Add all asset paths that are associated with a zarr."""
    # Only act on draft assets/versions
    changes = [
        (version, *_add_asset_paths(asset, version))
        for asset in zarr.assets.filter(published=False).iterator()
        for version in asset.versions.filter(version='draft').iterator()
    ]

    # Only update the versions once the paths of every asset have been added
    for version, files, size in changes:
        _update_version_totals(version, files=files, size=size)


@transaction.atomic
def delete_zarr_paths(zarr: ZarrArchive):
    """Remove all asset paths that are associated with a zarr."""
    # Only act on draft assets/versions
    changes = [
        (version, *_delete_asset_paths(asset, version))
        for asset in zarr.assets.filter(published=False).iterator()
        for version in asset.versions.filter(version='draft').iterator()
    ]

    # Only update the versions once the paths of every asset have been deleted
    for version, files, size in changes:
        _update_version_totals(version, files=files, size=size)
