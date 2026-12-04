from __future__ import annotations

import djclick as click

from dandiapi.api.asset_paths import reset_version_totals
from dandiapi.api.models import Version


@click.command()
def recompute_version_totals():
    """
    Set the asset count and size stored on every version from its asset paths.

    The stored totals are kept up to date as assets are added and removed, so this is only
    needed to correct any that have become out of sync. It's safe to run at any time.
    """
    versions = Version.objects.select_related('dandiset').defer('metadata')
    corrected = 0
    for version in versions.iterator():
        if reset_version_totals(version):
            corrected += 1
            click.echo(f'Corrected {version}')

    click.echo(f'Corrected {corrected} of {versions.count()} versions')
