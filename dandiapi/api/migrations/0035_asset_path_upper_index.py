from __future__ import annotations

from django.contrib.postgres.operations import AddIndexConcurrently
from django.db import migrations, models
from django.db.models.functions import Upper


class Migration(migrations.Migration):
    # The asset table is large and written to constantly, so build the index without blocking
    # writes. `CREATE INDEX CONCURRENTLY` can't run inside a transaction.
    atomic = False

    dependencies = [
        ('api', '0034_version_asset_count_size'),
    ]

    operations = [
        # A concurrent build that is interrupted (e.g. the release times out) leaves an invalid
        # index of the same name behind, which would make every later attempt fail. Drop any
        # such leftover first, so that this migration can simply be run again.
        migrations.RunSQL(
            sql='DROP INDEX CONCURRENTLY IF EXISTS api_asset_path_upper',
            reverse_sql=migrations.RunSQL.noop,
        ),
        AddIndexConcurrently(
            model_name='asset',
            index=models.Index(Upper('path'), name='api_asset_path_upper'),
        ),
    ]
