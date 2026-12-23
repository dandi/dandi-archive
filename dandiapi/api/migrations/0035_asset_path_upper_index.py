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
        AddIndexConcurrently(
            model_name='asset',
            index=models.Index(Upper('path'), name='api_asset_path_upper'),
        ),
    ]
