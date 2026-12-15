from __future__ import annotations

from django.core.management import call_command
import pytest

from dandiapi.api.management.commands.strip_draft_publication_fields import PUBLICATION_FIELDS
from dandiapi.api.models import AuditRecord, Dandiset, Version
from dandiapi.api.tests.factories import DraftVersionFactory, PublishedVersionFactory

DOI = '10.80507/dandi.123456/0.123456.1234'
STALE = {'datePublished': '2024-01-01T00:00:00+00:00', 'publishedBy': {'id': 'x'}, 'doi': DOI}


def _add_stale_fields(version: Version) -> Version:
    # `.update()`, since that is not something `Version.save()` would produce (any more)
    Version.objects.filter(id=version.id).update(
        status=Version.Status.PUBLISHED,
        metadata={**version.metadata, **STALE, 'citation': f'... https://doi.org/{DOI}'},
    )
    version.refresh_from_db()
    return version


@pytest.mark.ai_generated
@pytest.mark.django_db
def test_strip_draft_publication_fields(mocker):
    writers = [
        mocker.patch(f'dandiapi.api.management.commands.strip_draft_publication_fields.{name}')
        for name in ('write_dandiset_yaml', 'write_dandiset_jsonld')
    ]
    stale, other_stale = (_add_stale_fields(DraftVersionFactory.create()) for _ in range(2))
    clean = DraftVersionFactory.create()
    published = PublishedVersionFactory.create(dandiset=stale.dandiset)
    untouched = {v.id: (v.metadata, v.modified) for v in (other_stale, clean, published)}

    # Nothing is changed by --check
    call_command('strip_draft_publication_fields', '--all', '--check')
    unchanged = Version.objects.get(id=stale.id)
    assert (unchanged.metadata, unchanged.modified) == (stale.metadata, stale.modified)

    # Only the Dandiset asked for is corrected
    call_command('strip_draft_publication_fields', str(stale.dandiset.id), str(clean.dandiset.id))
    for version_id, state in untouched.items():
        version = Version.objects.get(id=version_id)
        assert (version.metadata, version.modified) == state

    corrected = Version.objects.get(id=stale.id)
    assert not set(PUBLICATION_FIELDS) & set(corrected.metadata)
    assert {**corrected.metadata, 'citation': None} == {
        **{k: v for k, v in stale.metadata.items() if k not in STALE},
        'citation': None,
    }
    assert corrected.metadata['citation'].endswith(corrected.metadata['url'])
    assert corrected.status == Version.Status.PUBLISHED
    assert corrected.modified > stale.modified
    for writer in writers:
        writer.assert_called_once()
        assert writer.call_args.args[0].metadata == corrected.metadata
    audit_record = AuditRecord.objects.get(dandiset_id=stale.dandiset.id)
    assert audit_record.record_type == 'update_metadata'
    assert audit_record.details == {'metadata': corrected.metadata}

    call_command('strip_draft_publication_fields', '--all')
    assert not set(PUBLICATION_FIELDS) & set(Version.objects.get(id=other_stale.id).metadata)
    assert Version.objects.get(id=published.id).metadata == published.metadata


@pytest.mark.ai_generated
@pytest.mark.django_db
def test_strip_draft_publication_fields_skipped(mocker):
    mocker.patch(
        'dandiapi.api.management.commands.strip_draft_publication_fields.write_dandiset_yaml'
    )
    mocker.patch(
        'dandiapi.api.management.commands.strip_draft_publication_fields.write_dandiset_jsonld'
    )
    # A Dandiset being unembargoed is left alone, and so is a `doi` which `Version.save()`
    # would set again
    unembargoing = _add_stale_fields(
        DraftVersionFactory.create(dandiset__embargo_status=Dandiset.EmbargoStatus.UNEMBARGOING)
    )
    with_doi = _add_stale_fields(DraftVersionFactory.create())
    Version.objects.filter(id=with_doi.id).update(doi=DOI)

    call_command('strip_draft_publication_fields', '--all')

    assert Version.objects.get(id=unembargoing.id).metadata == unembargoing.metadata
    assert set(with_doi.metadata) - set(Version.objects.get(id=with_doi.id).metadata) == {
        'datePublished',
        'publishedBy',
    }
    call_command('strip_draft_publication_fields', '--all')
    assert AuditRecord.objects.count() == 1
