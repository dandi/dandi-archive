from __future__ import annotations

from dandischema.consts import DANDI_SCHEMA_VERSION
from django.db import IntegrityError
from django.db.models import Q, QuerySet
import pytest

from dandiapi.api.asset_paths import (
    add_asset_paths,
    add_version_asset_paths,
    delete_asset_paths,
    extract_paths,
    get_toplevel_paths,
    search_asset_paths,
    update_asset_paths,
)
from dandiapi.api.models import Asset, AssetPath, Version
from dandiapi.api.models.asset_paths import ROOT_PATH, AssetPathRelation
from dandiapi.api.services.asset import add_asset_to_version
from dandiapi.api.services.asset.exceptions import AssetAlreadyExistsError
from dandiapi.api.services.dandiset import create_open_dandiset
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
        (ROOT_PATH, 4, 400),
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

    root = AssetPath.objects.get(version=version, path=ROOT_PATH)
    assert (root.aggregate_files, root.aggregate_size) == (4, 400)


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
def test_asset_path_update_asset(asset_factory):
    # Create asset with version
    version: Version = DraftVersionFactory.create()
    old_asset: Asset = asset_factory(path='a/b.txt')
    version.assets.add(old_asset)
    add_asset_paths(old_asset, version)

    # Create new asset
    new_asset: Asset = asset_factory(path='c/d.txt')
    version.assets.add(new_asset)
    add_asset_paths(new_asset, version)

    # Update asset (call twice to ensure idempotence)
    update_asset_paths(old_asset=old_asset, new_asset=new_asset, version=version)
    update_asset_paths(old_asset=old_asset, new_asset=new_asset, version=version)

    # Assert none of old paths exist
    old_paths = extract_paths(old_asset.path)
    for path in old_paths:
        assert not AssetPath.objects.filter(path=path, version=version).exists()

    # Assert new paths exist
    new_paths = extract_paths(new_asset.path)
    for path in new_paths:
        assert AssetPath.objects.filter(path=path, version=version).exists()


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
def test_asset_path_get_toplevel_paths(asset_factory):
    version = DraftVersionFactory.create()
    version.assets.add(asset_factory(path='a'))
    version.assets.add(asset_factory(path='b/c'))
    version.assets.add(asset_factory(path='d'))
    version.assets.add(asset_factory(path='e/f/g'))
    add_version_asset_paths(version)

    assert get_toplevel_paths(version).count() == 4

    # The root asset path is the parent of the top level paths, and isn't one itself
    assert AssetPath.objects.filter(version=version, path=ROOT_PATH).exists()
    assert ROOT_PATH not in [path.path for path in get_toplevel_paths(version)]


@pytest.mark.django_db
def test_asset_path_root_path_created_with_version():
    version: Version = DraftVersionFactory.create()

    # Every version has a root path from the start, linked only to itself
    root = AssetPath.objects.get(version=version)
    assert root.path == ROOT_PATH
    assert root.asset is None
    assert (root.aggregate_files, root.aggregate_size) == (0, 0)
    relations = AssetPathRelation.objects.filter(parent__version=version)
    assert list(relations.values_list('parent', 'child', 'depth')) == [(root.id, root.id, 0)]
    assert version.asset_count == 0
    assert version.size == 0


@pytest.mark.django_db
def test_asset_path_root_path_created_with_dandiset():
    user = UserFactory.create()
    _, version = create_open_dandiset(
        user=user, version_name='A dandiset', version_metadata={'description': 'A description'}
    )

    # The draft version of a new dandiset has a root path, linked to itself
    root = AssetPath.objects.get(version=version)
    assert root.path == ROOT_PATH
    assert AssetPathRelation.objects.filter(parent=root, child=root, depth=0).exists()


@pytest.mark.django_db
def test_asset_path_root_path_add_delete(asset_factory, asset_blob_factory):
    version: Version = DraftVersionFactory.create()
    asset1: Asset = asset_factory(path='foo/bar.txt', blob=asset_blob_factory(size=128))
    asset2: Asset = asset_factory(path='baz.txt', blob=asset_blob_factory(size=256))
    version.assets.add(asset1)
    version.assets.add(asset2)
    root = AssetPath.objects.get(version=version, path=ROOT_PATH)

    # The root path totals every asset in the version, at any depth
    add_asset_paths(asset1, version)
    add_asset_paths(asset2, version)
    root.refresh_from_db()
    assert (root.aggregate_files, root.aggregate_size) == (2, 384)
    assert version.asset_count == 2
    assert version.size == 384

    # The root path is the parent of every path in the version, at the depth of that path
    assert sorted(
        AssetPathRelation.objects.filter(parent=root).values_list('child__path', 'depth')
    ) == [('', 0), ('baz.txt', 1), ('foo', 1), ('foo/bar.txt', 2)]
    assert list(AssetPathRelation.objects.filter(child=root).values_list('parent', flat=True)) == [
        root.id
    ]

    # Adding the same asset again changes nothing
    add_asset_paths(asset2, version)
    root.refresh_from_db()
    assert (root.aggregate_files, root.aggregate_size) == (2, 384)

    delete_asset_paths(asset1, version)
    root.refresh_from_db()
    assert (root.aggregate_files, root.aggregate_size) == (1, 256)

    # Deleting the same asset again changes nothing
    delete_asset_paths(asset1, version)
    root.refresh_from_db()
    assert (root.aggregate_files, root.aggregate_size) == (1, 256)

    # The root path is the only path kept once the version is empty
    delete_asset_paths(asset2, version)
    root.refresh_from_db()
    assert (root.aggregate_files, root.aggregate_size) == (0, 0)
    assert list(AssetPath.objects.filter(version=version)) == [root]
    assert list(AssetPathRelation.objects.filter(parent=root).values_list('child', flat=True)) == [
        root.id
    ]

    # And it can be added to again
    add_asset_paths(asset1, version)
    root.refresh_from_db()
    assert (root.aggregate_files, root.aggregate_size) == (1, 128)


@pytest.mark.django_db
def test_asset_path_root_path_update_asset(asset_factory, asset_blob_factory):
    version: Version = DraftVersionFactory.create()
    old_asset: Asset = asset_factory(path='a/b.txt', blob=asset_blob_factory(size=128))
    new_asset: Asset = asset_factory(path='c.txt', blob=asset_blob_factory(size=256))
    version.assets.add(old_asset)
    add_asset_paths(old_asset, version)

    version.assets.remove(old_asset)
    version.assets.add(new_asset)
    update_asset_paths(old_asset=old_asset, new_asset=new_asset, version=version)

    root = AssetPath.objects.get(version=version, path=ROOT_PATH)
    assert (root.aggregate_files, root.aggregate_size) == (1, 256)


@pytest.mark.django_db
def test_asset_path_root_path_separate_versions(asset_factory, asset_blob_factory):
    version1: Version = DraftVersionFactory.create()
    version2: Version = DraftVersionFactory.create()
    asset1: Asset = asset_factory(path='a.txt', blob=asset_blob_factory(size=128))
    asset2: Asset = asset_factory(path='a.txt', blob=asset_blob_factory(size=256))
    version1.assets.add(asset1)
    version2.assets.add(asset2)
    add_asset_paths(asset1, version1)
    add_asset_paths(asset2, version2)

    assert AssetPath.objects.get(version=version1, path=ROOT_PATH).aggregate_size == 128
    assert AssetPath.objects.get(version=version2, path=ROOT_PATH).aggregate_size == 256


@pytest.mark.django_db
def test_asset_path_root_path_unique(ingested_asset):
    version = ingested_asset.versions.first()
    assert AssetPath.objects.filter(version=version, path=ROOT_PATH).count() == 1

    # This violates both unique constraints on the path, either of which may be reported
    with pytest.raises(IntegrityError, match=r'unique-version-(root-)?path'):
        AssetPath.objects.create(version=version, path=ROOT_PATH, asset=None)


@pytest.mark.django_db
def test_asset_path_search_asset_paths_only_slashes(ingested_asset):
    version = ingested_asset.versions.first()

    # A query of only slashes must not resolve to the root asset path
    assert search_asset_paths('/', version) is None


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
