from __future__ import annotations

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('api', '0034_version_asset_count_size'),
    ]

    operations = [
        migrations.AlterField(
            model_name='auditrecord',
            name='username',
            field=models.CharField(max_length=150),
        ),
    ]
