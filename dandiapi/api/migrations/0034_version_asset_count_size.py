from __future__ import annotations

from django.db import migrations, models
import django.db.models.deletion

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
        migrations.AddIndex(
            model_name='assetpathrelation',
            index=models.Index(fields=['parent', 'depth'], name='api_assetpa_parent__f851c7_idx'),
        ),
        # Remove the index on only the parent of an asset path relation. The index is dropped
        # directly, as altering the field would also drop and recreate its foreign key constraint,
        # causing every row in the table to be validated again.
        migrations.SeparateDatabaseAndState(
            state_operations=[
                migrations.AlterField(
                    model_name='assetpathrelation',
                    name='parent',
                    field=models.ForeignKey(
                        db_index=False,
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name='child_links',
                        to='api.assetpath',
                    ),
                ),
            ],
            database_operations=[
                migrations.RunSQL(
                    sql='DROP INDEX IF EXISTS "api_assetpathrelation_parent_id_06818869"',
                    reverse_sql=(
                        'CREATE INDEX "api_assetpathrelation_parent_id_06818869" '
                        'ON "api_assetpathrelation" ("parent_id")'
                    ),
                ),
            ],
        ),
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
