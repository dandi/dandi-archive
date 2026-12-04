from __future__ import annotations

import pytest

from dandiapi.api.asset_paths import add_asset_paths
from dandiapi.api.management.commands.recompute_version_totals import recompute_version_totals
from dandiapi.api.models import Version
from dandiapi.api.tests.factories import DraftVersionFactory


@pytest.mark.django_db
def test_recompute_version_totals(asset_factory, asset_blob_factory):
    versions: list[Version] = [DraftVersionFactory.create() for _ in range(3)]
    for version in versions[:2]:
        asset = asset_factory(path='foo/bar.txt', blob=asset_blob_factory(size=128))
        version.assets.add(asset)
        add_asset_paths(asset, version)

    # Leave the first version correct, and make the totals of the others incorrect. The last
    # of these has no asset paths at all.
    Version.objects.filter(id=versions[1].id).update(asset_count=0, size=0)
    Version.objects.filter(id=versions[2].id).update(asset_count=5, size=1000)

    recompute_version_totals()

    for version, expected in zip(versions, [(1, 128), (1, 128), (0, 0)], strict=True):
        version.refresh_from_db()
        assert (version.asset_count, version.size) == expected
