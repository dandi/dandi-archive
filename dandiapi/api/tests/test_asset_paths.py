from __future__ import annotations

from dandischema.consts import DANDI_SCHEMA_VERSION
from django.db import connection
from django.db.models import Q, QuerySet
from django.test.utils import CaptureQueriesContext
import pytest

from dandiapi.api.asset_paths import (
    add_asset_paths,
    add_version_asset_paths,
    add_zarr_paths,
    delete_asset_paths,
    delete_zarr_paths,
    extract_paths,
    get_root_paths,
    reset_version_totals,
    search_asset_paths,
)
from dandiapi.api.models import Asset, AssetPath, Version
from dandiapi.api.models.asset_paths import AssetPathRelation
from dandiapi.api.services.asset import add_asset_to_version
from dandiapi.api.services.asset.exceptions import AssetAlreadyExistsError
from dandiapi.api.tasks import publish_dandiset_task
from dandiapi.api.tests.factories import DraftVersionFactory, UserFactory


@pytest.fixture
def ingested_asset(asset_factory) -> Asset:
    asset: Asset = asset_factory()
    version: Version = DraftVersionFactory.create()
    version.assets.add(asset)

    # Add asset to paths
    add_asset_paths(asset, version)

    return asset


@pytest.mark.parametrize(
    ('path', 'expected'),
    [
        ('foo.txt', ['foo.txt']),
        ('foo/bar.txt', ['foo', 'foo/bar.txt']),
        ('foo/bar/baz.txt', ['foo', 'foo/bar', 'foo/bar/baz.txt']),
    ],
)
def test_extract_paths(path, expected):
    assert extract_paths(path) == expected


@pytest.mark.django_db
def test_asset_path_add_asset(asset_factory):
    # Create asset with version
    asset: Asset = asset_factory()
    version: Version = DraftVersionFactory.create()
    version.assets.add(asset)

    # Add asset to paths
    add_asset_paths(asset, version)

    # Get asset path
    path: AssetPath = AssetPath.objects.get(asset=asset, version=version)

    # Get parent paths
    parent_paths: QuerySet[AssetPath] = AssetPath.objects.filter(
        version=version, child_links__child=path
    )

    # Assert not empty
    assert parent_paths.exists()

    # Check parent paths and relations
    for path in parent_paths:
        assert path.aggregate_size == asset.size
        assert path.aggregate_files == 1

        # Assert self referencing link
        assert AssetPathRelation.objects.filter(parent=path, child=path).exists()

        # Get child paths
        child_paths = AssetPath.objects.filter(version=version, path__startswith=path.path).exclude(
            id=path.id
        )

        # Assert relation to all of these child paths exists
        assert (
            AssetPathRelation.objects.filter(parent=path, child__in=child_paths).count()
            == child_paths.count()
        )


@pytest.mark.django_db
def test_asset_path_add_asset_idempotent(asset_factory):
    # Create asset with version
    asset: Asset = asset_factory()
    version: Version = DraftVersionFactory.create()
    version.assets.add(asset)

    # Add asset to paths
    add_asset_paths(asset, version)
    add_asset_paths(asset, version)

    # Get asset path
    path: AssetPath = AssetPath.objects.get(asset=asset, version=version)
    assert path.aggregate_files == 1
    assert path.aggregate_size == asset.size


@pytest.mark.django_db
def test_asset_path_add_asset_conflicting_path(asset_factory):
    # Create asset with version
    asset1: Asset = asset_factory()
    asset2: Asset = asset_factory(path=asset1.path)
    version: Version = DraftVersionFactory.create()
    version.assets.add(asset1)
    version.assets.add(asset2)

    # Add asset1 paths
    add_asset_paths(asset1, version)
    assert version.asset_paths.filter(asset__isnull=False).count() == 1

    # Ensure that adding asset2 raises the correct exception
    with pytest.raises(AssetAlreadyExistsError):
        add_asset_paths(asset2, version)

    # Ensure that there no new asset paths created
    assert version.asset_paths.filter(asset__isnull=False).count() == 1


@pytest.mark.django_db
def test_asset_path_add_version_asset_paths(asset_factory):
    # Create asset with version
    version: Version = DraftVersionFactory.create()
    version.assets.add(asset_factory(path='foo/bar/baz.txt'))
    version.assets.add(asset_factory(path='foo/bar/baz2.txt'))
    version.assets.add(asset_factory(path='foo/baz/file.txt'))
    version.assets.add(asset_factory(path='top.txt'))

    # Add version asset paths
    add_version_asset_paths(version)

    # Check paths have expected file count and size
    paths = [
        ('foo', 3, 300),
        ('foo/bar', 2, 200),
        ('foo/baz', 1, 100),
        ('top.txt', 1, 100),
    ]

    # Check parent paths and relations
    for path, count, size in paths:
        asset_path = AssetPath.objects.get(version=version, path=path)
        assert asset_path.aggregate_files == count
        assert asset_path.aggregate_size == size

    # Assert no paths have size or file count of zero
    assert (
        not AssetPath.objects.filter(version=version)
        .filter(Q(aggregate_size=0) | Q(aggregate_files=0))
        .exists()
    )

    # Check the totals of the version, both as returned and as stored
    assert (version.asset_count, version.size) == (4, 400)
    version.refresh_from_db()
    assert (version.asset_count, version.size) == (4, 400)


@pytest.mark.django_db
def test_asset_path_add_version_asset_paths_idempotent(asset_factory):
    # Create asset with version
    version: Version = DraftVersionFactory.create()
    version.assets.add(asset_factory(path='foo/bar/baz.txt'))
    version.assets.add(asset_factory(path='foo/bar/baz2.txt'))
    version.assets.add(asset_factory(path='foo/baz/file.txt'))
    version.assets.add(asset_factory(path='top.txt'))

    # Add version asset paths
    add_version_asset_paths(version)
    add_version_asset_paths(version)

    # Ensure no duplicate counts
    leafpaths = AssetPath.objects.select_related('asset').filter(
        version=version, asset__isnull=False
    )
    for path in leafpaths:
        assert path.aggregate_files == 1
        assert path.asset is not None
        assert path.aggregate_size == path.asset.size

    version.refresh_from_db()
    assert (version.asset_count, version.size) == (4, 400)


@pytest.mark.django_db
def test_asset_path_add_asset_shared_paths(asset_factory):
    # Create asset with version
    version: Version = DraftVersionFactory.create()
    asset1: Asset = asset_factory(path='foo/bar.txt')
    asset2: Asset = asset_factory(path='foo/baz.txt')
    version.assets.add(asset1)
    version.assets.add(asset2)

    # Add asset to paths
    add_asset_paths(asset1, version)
    add_asset_paths(asset2, version)

    # Get path
    path = AssetPath.objects.get(path='foo', version=version)
    assert asset1.blob is not None
    assert asset2.blob is not None
    assert path.aggregate_size == asset1.blob.size + asset2.blob.size
    assert path.aggregate_files == 2


@pytest.mark.django_db
def test_asset_path_delete_asset(ingested_asset):
    asset = ingested_asset
    version = ingested_asset.versions.first()

    # Delete asset
    delete_asset_paths(asset, version)

    # Ensure it no longer exists
    assert not AssetPath.objects.filter(asset=asset, version=version).exists()
    assert not AssetPath.objects.filter(path=asset.path, version=version).exists()


@pytest.mark.django_db
def test_asset_path_delete_asset_idempotent(ingested_asset):
    asset = ingested_asset
    version = ingested_asset.versions.first()

    # Try deleting twice, ensuring no error raised
    delete_asset_paths(asset, version)
    delete_asset_paths(asset, version)


@pytest.mark.django_db
def test_asset_path_delete_asset_shared_paths(asset_factory, asset_blob_factory):
    # Create asset with version
    version: Version = DraftVersionFactory.create()
    asset1: Asset = asset_factory(path='foo/bar.txt', blob=asset_blob_factory(size=128))
    asset2: Asset = asset_factory(path='foo/baz.txt', blob=asset_blob_factory(size=256))
    version.assets.add(asset1)
    version.assets.add(asset2)

    # Add asset to paths
    add_asset_paths(asset1, version)
    add_asset_paths(asset2, version)

    # Delete asset
    delete_asset_paths(asset1, version)

    # Get path
    path = AssetPath.objects.get(path='foo', version=version)
    assert asset2.blob is not None
    assert path.aggregate_size == asset2.blob.size
    assert path.aggregate_files == 1


@pytest.mark.django_db
def test_asset_path_search_asset_paths(asset_factory):
    version: Version = DraftVersionFactory.create()
    assets = [asset_factory(path=path) for path in ['foo/bar.txt', 'foo/baz.txt', 'bar/foo.txt']]
    for asset in assets:
        version.assets.add(asset)
        add_asset_paths(asset, version)

    # Search root path
    qs = search_asset_paths('', version)

    # Assert that there are two folders
    assert qs is not None
    assert qs.count() == 2
    assert sorted([x.path for x in qs]) == ['bar', 'foo']
    assert all(x.asset is None for x in qs)

    # Search foo, assert there are two files
    qs = search_asset_paths('foo', version)
    assert qs is not None
    assert qs.count() == 2
    assert all(x.asset is not None for x in qs)


@pytest.mark.django_db
def test_asset_path_publish_version(asset_factory):
    user = UserFactory.create()
    version: Version = DraftVersionFactory.create()
    asset = asset_factory(path='foo/bar.txt', status=Asset.Status.VALID)
    version.assets.add(asset)
    add_asset_paths(asset, version)

    # Get existing paths
    paths = AssetPath.objects.filter(version=version).values_list('path', flat=True)

    # Pretend this dandiset is locked for publishing
    version.status = Version.Status.PUBLISHING
    version.save()

    # Publish
    publish_dandiset_task(version.dandiset.id, user.id)

    # Get published version
    published_version = (
        Version.objects.filter(dandiset=version.dandiset)
        .exclude(version='draft')
        .order_by('-version')
        .first()
    )
    assert published_version is not None

    # Assert all paths copied
    for path in paths:
        AssetPath.objects.get(path=path, version=published_version)


@pytest.mark.django_db
def test_asset_path_get_root_paths(asset_factory):
    version = DraftVersionFactory.create()
    version.assets.add(asset_factory(path='a'))
    version.assets.add(asset_factory(path='b/c'))
    version.assets.add(asset_factory(path='d'))
    version.assets.add(asset_factory(path='e/f/g'))
    add_version_asset_paths(version)

    assert get_root_paths(version).count() == 4


@pytest.mark.django_db
def test_asset_path_version_totals_add_delete(asset_factory, asset_blob_factory):
    version: Version = DraftVersionFactory.create()
    asset1: Asset = asset_factory(path='foo/bar.txt', blob=asset_blob_factory(size=128))
    asset2: Asset = asset_factory(path='baz.txt', blob=asset_blob_factory(size=256))
    version.assets.add(asset1)
    version.assets.add(asset2)

    # A version starts out empty
    assert (version.asset_count, version.size) == (0, 0)

    # The version totals every asset within it, at any depth
    add_asset_paths(asset1, version)
    add_asset_paths(asset2, version)
    version.refresh_from_db()
    assert (version.asset_count, version.size) == (2, 384)

    # Adding the same asset again changes nothing
    add_asset_paths(asset2, version)
    version.refresh_from_db()
    assert (version.asset_count, version.size) == (2, 384)

    delete_asset_paths(asset1, version)
    version.refresh_from_db()
    assert (version.asset_count, version.size) == (1, 256)

    # Deleting the same asset again changes nothing
    delete_asset_paths(asset1, version)
    version.refresh_from_db()
    assert (version.asset_count, version.size) == (1, 256)

    delete_asset_paths(asset2, version)
    version.refresh_from_db()
    assert (version.asset_count, version.size) == (0, 0)
    assert not AssetPath.objects.filter(version=version).exists()

    # And it can be added to again
    add_asset_paths(asset1, version)
    version.refresh_from_db()
    assert (version.asset_count, version.size) == (1, 128)


@pytest.mark.django_db
def test_asset_path_add_asset_paths_list(asset_factory, asset_blob_factory):
    version: Version = DraftVersionFactory.create()
    assets: list[Asset] = [
        asset_factory(path='foo/bar.txt', blob=asset_blob_factory(size=128)),
        asset_factory(path='foo/baz.txt', blob=asset_blob_factory(size=256)),
    ]
    version.assets.add(*assets)

    add_asset_paths(assets, version)

    folder = AssetPath.objects.get(version=version, path='foo')
    assert (folder.aggregate_files, folder.aggregate_size) == (2, 384)
    version.refresh_from_db()
    assert (version.asset_count, version.size) == (2, 384)


@pytest.mark.django_db
def test_asset_path_version_totals_separate_versions(asset_factory, asset_blob_factory):
    version1: Version = DraftVersionFactory.create()
    version2: Version = DraftVersionFactory.create()
    asset1: Asset = asset_factory(path='a.txt', blob=asset_blob_factory(size=128))
    asset2: Asset = asset_factory(path='a.txt', blob=asset_blob_factory(size=256))
    version1.assets.add(asset1)
    version2.assets.add(asset2)
    add_asset_paths(asset1, version1)
    add_asset_paths(asset2, version2)

    version1.refresh_from_db()
    version2.refresh_from_db()
    assert (version1.asset_count, version1.size) == (1, 128)
    assert (version2.asset_count, version2.size) == (1, 256)


@pytest.mark.django_db
def test_asset_path_version_totals_not_overwritten_by_save(asset_factory, asset_blob_factory):
    version: Version = DraftVersionFactory.create()
    asset: Asset = asset_factory(path='a.txt', blob=asset_blob_factory(size=128))
    version.assets.add(asset)

    # This instance was loaded before the asset was added, so its totals are out of date
    stale_version = Version.objects.get(id=version.id)
    add_asset_paths(asset, version)
    assert (stale_version.asset_count, stale_version.size) == (0, 0)

    # Saving it must still save every other field, without overwriting the totals
    stale_version.name = 'A new name'
    stale_version.save()

    version.refresh_from_db()
    assert version.name == 'A new name'
    assert (version.asset_count, version.size) == (1, 128)

    # The same is true if the totals are explicitly requested, or if all fields are
    for update_fields in (['name', 'asset_count', 'size'], ['asset_count', 'size'], None):
        stale_version.name = f'Saved with {update_fields}'
        stale_version.save(update_fields=update_fields)

        version.refresh_from_db()
        assert (version.asset_count, version.size) == (1, 128)

    # The last save was of all fields, so the name must have been saved
    assert version.name == 'Saved with None'


@pytest.mark.django_db
def test_asset_path_reset_version_totals(asset_factory, asset_blob_factory):
    version: Version = DraftVersionFactory.create()
    for path, size in [('foo/bar.txt', 128), ('baz.txt', 256)]:
        asset: Asset = asset_factory(path=path, blob=asset_blob_factory(size=size))
        version.assets.add(asset)
        add_asset_paths(asset, version)

    # Nothing changes if the totals are already correct
    assert not reset_version_totals(version)
    assert (version.asset_count, version.size) == (2, 384)

    # Incorrect totals are set back to the sum of the asset paths, in both directions
    for asset_count, size in [(0, 0), (5, 1000)]:
        Version.objects.filter(id=version.id).update(asset_count=asset_count, size=size)

        assert reset_version_totals(version)
        assert (version.asset_count, version.size) == (2, 384)
        version.refresh_from_db()
        assert (version.asset_count, version.size) == (2, 384)


@pytest.mark.django_db
def test_asset_path_reset_version_totals_no_paths():
    # A version with no asset paths at all must be set back to zero
    version: Version = DraftVersionFactory.create()
    Version.objects.filter(id=version.id).update(asset_count=5, size=1000)

    assert reset_version_totals(version)
    version.refresh_from_db()
    assert (version.asset_count, version.size) == (0, 0)


@pytest.mark.django_db
def test_asset_path_version_totals_zarr(zarr_archive_factory, draft_asset_factory):
    version: Version = DraftVersionFactory.create()
    zarr = zarr_archive_factory(dandiset=version.dandiset, size=100)
    for path in ['a/data.zarr', 'b/data.zarr']:
        version.assets.add(draft_asset_factory(path=path, blob=None, zarr=zarr))

    add_zarr_paths(zarr)
    version.refresh_from_db()
    assert (version.asset_count, version.size) == (2, 200)

    delete_zarr_paths(zarr)
    version.refresh_from_db()
    assert (version.asset_count, version.size) == (0, 0)


@pytest.mark.django_db
def test_asset_path_zarr_paths_update_version_last(zarr_archive_factory, draft_asset_factory):
    """
    Ensure that the version is only updated once all the paths of a zarr have been modified.

    Modifying further asset paths after the version is updated can deadlock with an asset being
    added to the same version, as that modifies its own paths and then waits on the version.
    """
    version: Version = DraftVersionFactory.create()
    zarr = zarr_archive_factory(dandiset=version.dandiset, size=100)
    for path in ['a/data.zarr', 'b/data.zarr']:
        version.assets.add(draft_asset_factory(path=path, blob=None, zarr=zarr))

    for modify_zarr_paths in [add_zarr_paths, delete_zarr_paths]:
        with CaptureQueriesContext(connection) as context:
            modify_zarr_paths(zarr)

        writes = [
            query['sql']
            for query in context.captured_queries
            if query['sql'].startswith(('INSERT', 'UPDATE', 'DELETE'))
        ]
        is_version_update = [sql.startswith('UPDATE "api_version"') for sql in writes]
        assert any(is_version_update)
        assert all(is_version_update[is_version_update.index(True) :])


@pytest.mark.django_db
def test_asset_path_ordering(asset_blob):
    # The default collation will ignore special characters, including slashes, on the first pass. If
    # there are ties, it uses these characters to break ties. This means that in the below example,
    # removing the slashes leads to a comparison of 'az' and 'aaz', which would obviously sort the
    # latter before the former ('aaz', then 'az'). However, with the slashes, it's clear that 'a/z'
    # should come before 'aa/z'. This is fixed by changing the collation of the path field, and as
    # such this test serves as a regression test.
    user = UserFactory.create()
    draft_version = DraftVersionFactory.create(dandiset__owners=[user])
    add_asset_to_version(
        user=user,
        version=draft_version,
        asset_blob=asset_blob,
        metadata={
            'path': 'a/z',
            'schemaVersion': DANDI_SCHEMA_VERSION,
        },
    )
    add_asset_to_version(
        user=user,
        version=draft_version,
        asset_blob=asset_blob,
        metadata={
            'path': 'aa/z',
            'schemaVersion': DANDI_SCHEMA_VERSION,
        },
    )

    # This listing scenario likely wouldn't occur in the wild, due to how asset paths are
    # implemented. Nonetheless, it is a good test of this functionality.
    paths = AssetPath.objects.filter(version=draft_version, path__in=['a/z', 'aa/z']).order_by(
        'path'
    )
    assert paths[0].path == 'a/z'
    assert paths[1].path == 'aa/z'
