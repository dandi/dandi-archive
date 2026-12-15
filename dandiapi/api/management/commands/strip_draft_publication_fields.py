from __future__ import annotations

from django.db import transaction
import djclick as click

from dandiapi.api.manifests import write_dandiset_jsonld, write_dandiset_yaml
from dandiapi.api.models import Dandiset, Version
from dandiapi.api.services import audit


@click.command()
@click.argument('dandisets', type=click.INT, nargs=-1)
@click.option('-a', '--all', 'include_all', is_flag=True, help='Run on all dandisets.')
@click.option('--check', is_flag=True, help='Only report the affected draft versions.')
def strip_draft_publication_fields(dandisets: tuple[int, ...], *, include_all: bool, check: bool):
    """
    Remove the publication fields left in the metadata of draft versions.

    Only published versions are to have them, but drafts got them through bugs fixed since
    (see https://github.com/dandi/dandi-archive/issues/2638), and dandischema >= 0.13 validates
    any Dandiset with `datePublished` as a published one. Saving a draft removes them, so this
    just saves the drafts which have them, without waiting for something else to. The status
    of the version is kept, so that an unmodified `Published` draft does not become
    publishable again.
    """
    if bool(dandisets) == include_all:
        raise click.UsageError("Must specify exactly one of 'dandisets' or --all")

    # As for a metadata update through the API, not while a Dandiset is being unembargoed
    versions = Version.objects.filter(
        version='draft', metadata__has_any_keys=Version.PUBLICATION_FIELDS
    ).exclude(dandiset__embargo_status=Dandiset.EmbargoStatus.UNEMBARGOING)
    if dandisets:
        versions = versions.filter(dandiset__in=dandisets)

    count = 0
    for version_id in versions.order_by('dandiset').values_list('id', flat=True):
        with transaction.atomic():
            version = Version.objects.select_for_update().get(id=version_id)
            found = [
                field
                for field in Version.PUBLICATION_FIELDS
                # `save()` sets `doi` anew from the DOI of the version itself, if it has one
                if field in version.metadata and not (field == 'doi' and version.doi)
            ]
            if not found:
                continue
            count += 1
            click.echo(f'{version}: {", ".join(found)}')
            if check:
                continue

            # Removes the fields, recomputes `citation` (which cites `doi` if there is one)
            # and bumps `modified`
            version.save()
            audit.update_metadata(
                dandiset=version.dandiset,
                metadata=version.metadata,
                user=None,
                admin=True,
                description='Remove publication fields from the draft version, see '
                'https://github.com/dandi/dandi-archive/issues/2638',
            )
            # Nothing else rewrites them, as the version is not set to PENDING. Done before
            # the commit, so that a failure here leaves the version to be found again.
            write_dandiset_yaml(version)
            write_dandiset_jsonld(version)

    click.echo(f'{"Found" if check else "Corrected"} {count} draft versions')
