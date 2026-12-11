from __future__ import annotations

from django.db import migrations, models

# Set the asset count and size of every version from its root asset paths. Versions with no
# asset paths keep the default of zero. This is safe to run repeatedly.
SET_VERSION_TOTALS = """
UPDATE api_version
SET asset_count = totals.files, size = totals.size
FROM (
    SELECT version_id, SUM(aggregate_files) AS files, SUM(aggregate_size) AS size
    FROM api_assetpath
    WHERE path NOT LIKE '%/%'
    GROUP BY version_id
) totals
WHERE totals.version_id = api_version.id
"""


class Migration(migrations.Migration):
    dependencies = [
        ('api', '0033_alter_asset_options'),
    ]

    operations = [
        migrations.AddField(
            model_name='version',
            name='asset_count',
            field=models.PositiveBigIntegerField(db_default=0, default=0, editable=False),
        ),
        migrations.AddField(
            model_name='version',
            name='size',
            field=models.PositiveBigIntegerField(db_default=0, default=0, editable=False),
        ),
        migrations.RunSQL(sql=SET_VERSION_TOTALS, reverse_sql=migrations.RunSQL.noop),
    ]
