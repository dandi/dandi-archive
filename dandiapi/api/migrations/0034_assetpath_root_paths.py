from __future__ import annotations

from django.db import migrations, models
import django.db.models.deletion

# Every statement here is safe to run repeatedly: existing root asset paths have their totals
# corrected instead of being duplicated, and existing relations are left alone.

# Create the root asset path of every version, with its totals computed from the top level asset
# paths of that version (zero if it has none).
CREATE_ROOT_PATHS = """
INSERT INTO api_assetpath (path, version_id, asset_id, aggregate_files, aggregate_size)
SELECT
    '',
    api_version.id,
    NULL,
    COALESCE(SUM(top.aggregate_files), 0),
    COALESCE(SUM(top.aggregate_size), 0)
FROM api_version
LEFT JOIN api_assetpath top
    ON top.version_id = api_version.id AND top.path <> '' AND top.path NOT LIKE '%/%'
GROUP BY api_version.id
ON CONFLICT (version_id, path) DO UPDATE SET
    aggregate_files = EXCLUDED.aggregate_files,
    aggregate_size = EXCLUDED.aggregate_size
"""

# Link every root asset path to itself and to every other asset path in its version. The depth of
# a path beneath the root is its number of segments.
CREATE_ROOT_PATH_RELATIONS = """
INSERT INTO api_assetpathrelation (parent_id, child_id, depth)
SELECT
    root.id,
    child.id,
    CARDINALITY(STRING_TO_ARRAY(child.path, '/'))
FROM api_assetpath root
INNER JOIN api_assetpath child ON child.version_id = root.version_id
WHERE root.path = ''
ON CONFLICT (parent_id, child_id) DO NOTHING
"""

# A root asset path is only ever the child of itself, so this removes all of its relations
DELETE_ROOT_PATH_RELATIONS = """
DELETE FROM api_assetpathrelation
WHERE parent_id IN (SELECT id FROM api_assetpath WHERE path = '')
"""

DELETE_ROOT_PATHS = "DELETE FROM api_assetpath WHERE path = ''"


class Migration(migrations.Migration):
    dependencies = [
        ('api', '0033_alter_asset_options'),
    ]

    # The schema changes come before the data changes, as Postgres doesn't allow the schema of a
    # table to be changed once rows have been added to it within the same transaction.
    operations = [
        migrations.AddConstraint(
            model_name='assetpath',
            constraint=models.UniqueConstraint(
                condition=models.Q(('path', '')),
                fields=('version',),
                name='unique-version-root-path',
            ),
        ),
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
        migrations.RunSQL(
            sql=[CREATE_ROOT_PATHS, CREATE_ROOT_PATH_RELATIONS],
            reverse_sql=[DELETE_ROOT_PATH_RELATIONS, DELETE_ROOT_PATHS],
        ),
    ]
