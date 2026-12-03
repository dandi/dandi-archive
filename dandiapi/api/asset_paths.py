from __future__ import annotations

from typing import TYPE_CHECKING

from django.db import IntegrityError, connection, transaction
from django.db.models import F, QuerySet, Sum
from django.db.models.functions import Coalesce
from tqdm import tqdm

# Import only the asset paths models
from dandiapi.api.models.asset_paths import ROOT_PATH, AssetPath, AssetPathRelation

# Import models for type checking only (prevent cyclic imports)
if TYPE_CHECKING:
    from dandiapi.api.models import Asset, Version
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


def get_toplevel_paths(version: Version) -> QuerySet[AssetPath]:
    """
    Return all top level paths for a version.

    These are the folders and files directly beneath the root path of the version. The root path
    itself is not included.
    """
    # Use prefetch_related here instead of select_related,
    # as otherwise the resulting join is very large
    qs = AssetPath.objects.prefetch_related('asset', 'asset__blob', 'asset__zarr')

    # Top level paths are found by their path, instead of by the relations of the root path. This
    # reads them from the index on (version, path) in the order they're returned, so that a page
    # of results doesn't require every top level path to be fetched and sorted first.
    return (
        qs.filter(version=version)
        .exclude(path=ROOT_PATH)
        .exclude(path__contains='/')
        .order_by('path')
    )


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
        return get_toplevel_paths(version)

    # Ensure no trailing slash
    fixed_query = query.rstrip('/')

    # A query of only slashes is not a valid path, and must not match the root path
    if fixed_query == ROOT_PATH:
        return None

    # Retrieve path
    path = AssetPath.objects.filter(version=version, path=fixed_query).first()
    if path is None:
        return None

    return get_path_children(path)


def create_root_path(version: Version):
    """Create the root path of a version, if it doesn't already exist."""
    root, _ = AssetPath.objects.get_or_create(path=ROOT_PATH, version=version, asset=None)

    # Like every other path, the root path links to itself
    AssetPathRelation.objects.get_or_create(parent=root, child=root, depth=0)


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

    # Create absolute paths (exclude leaf node). The root path is an ancestor of every path.
    nodepaths = [ROOT_PATH, *extract_paths(asset.path)[:-1]]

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


def _add_asset_paths(asset: Asset, version: Version):
    leaf = insert_asset_paths(asset, version)

    # Only increment if it hasn't been performed yet
    if leaf.aggregate_files == 1:
        return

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


def _delete_asset_paths(asset: Asset, version: Version):
    leaf: AssetPath | None = AssetPath.objects.filter(asset=asset, version=version).first()
    if leaf is None:
        return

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
    # The root path is the exception, as it always exists.
    AssetPath.objects.filter(id__in=ancestor_ids, aggregate_files=0).exclude(
        path=ROOT_PATH
    ).delete()


@transaction.atomic
def delete_asset_paths_many(assets: list[Asset], version: Version):
    """Delete the paths of many assets from a version, in one atomic operation."""
    leaf_ids = list(
        AssetPath.objects.filter(asset__in=assets, version=version).values_list('id', flat=True)
    )
    if not leaf_ids:
        return

    # Subtract the aggregate size and file count of all relevant child paths from all relevant
    # parent paths. This will also reduce all leaf asset paths to have a size and file count of
    # zero, since all asset paths point to themselves exactly once.
    #
    # The amounts to subtract from each parent path are computed in a single pass over the
    # relations of the leaf paths, which is then joined to the update. This is written in SQL as
    # the ORM can only express it as a subquery that is run once for every parent path, which
    # reads every relation of that parent. For the root path, that is every path in the version.
    with connection.cursor() as cursor:
        cursor.execute(
            f"""
            UPDATE {AssetPath._meta.db_table} AS parent
            SET
                aggregate_size = parent.aggregate_size - deltas.size,
                aggregate_files = parent.aggregate_files - deltas.files
            FROM (
                SELECT relation.parent_id, SUM(child.aggregate_size) AS size, COUNT(*) AS files
                FROM {AssetPathRelation._meta.db_table} AS relation
                INNER JOIN {AssetPath._meta.db_table} AS child ON child.id = relation.child_id
                WHERE relation.child_id = ANY(%s)
                GROUP BY relation.parent_id
            ) AS deltas
            WHERE parent.id = deltas.parent_id
            """,  # noqa: S608
            [leaf_ids],
        )

    # Ensure that none of the leaf nodes have a remaining size or file count
    if AssetPath.objects.filter(id__in=leaf_ids).exclude(aggregate_size=0).exists():
        raise RuntimeError('Remaining non-zero aggregate_size')
    if AssetPath.objects.filter(id__in=leaf_ids).exclude(aggregate_files=0).exists():
        raise RuntimeError('Remaining non-zero aggregate_files')

    # Delete leaf nodes and any other ancestor paths with no contained files.
    # The root path is the exception, as it always exists.
    ancestor_ids = AssetPathRelation.objects.filter(child_id__in=leaf_ids).values('parent_id')
    AssetPath.objects.filter(id__in=ancestor_ids, aggregate_files=0).exclude(
        path=ROOT_PATH
    ).delete()


@transaction.atomic
def add_asset_paths(asset: Asset, version: Version):
    _add_asset_paths(asset, version)


@transaction.atomic
def delete_asset_paths(asset: Asset, version: Version):
    _delete_asset_paths(asset, version)


@transaction.atomic
def update_asset_paths(old_asset: Asset, new_asset: Asset, version: Version):
    _delete_asset_paths(old_asset, version)
    _add_asset_paths(new_asset, version)


@transaction.atomic
def add_version_asset_paths(version: Version):
    """Add every asset from a version."""
    # Leaves
    for asset in tqdm(version.assets.all()):
        insert_asset_paths(asset, version)

    # Compute aggregate file size + count for each asset path, instead of when each asset
    # is added. This is done because updating the same row many times within a transaction is slow.
    # https://stackoverflow.com/a/60221875

    # Get all nodes which haven't been computed yet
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


@transaction.atomic
def add_zarr_paths(zarr: ZarrArchive):
    """Add all asset paths that are associated with a zarr."""
    # Only act on draft assets/versions
    for asset in zarr.assets.filter(published=False).iterator():
        for version in asset.versions.filter(version='draft').iterator():
            _add_asset_paths(asset, version)


@transaction.atomic
def delete_zarr_paths(zarr: ZarrArchive):
    """Remove all asset paths that are associated with a zarr."""
    # Only act on draft assets/versions
    for asset in zarr.assets.filter(published=False).iterator():
        for version in asset.versions.filter(version='draft').iterator():
            _delete_asset_paths(asset, version)
