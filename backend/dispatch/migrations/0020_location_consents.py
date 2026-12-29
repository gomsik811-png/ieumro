from pathlib import Path

import django.db.models.deletion
from django.db import migrations, models

SQL = Path(__file__).resolve().parent.parent / "sql" / "0020_location_consents.sql"


class Migration(migrations.Migration):
    """기사의 위치 제공 동의와 철회를 남긴다."""

    dependencies = [("dispatch", "0019_preferred_regions")]
    operations = [
        migrations.RunSQL([SQL.read_text(encoding="utf-8")]),
        migrations.CreateModel(
            name="LocationConsent",
            fields=[
                ("consent_id", models.TextField(primary_key=True, serialize=False)),
                ("policy_version", models.TextField()),
                ("agreed_at", models.DateTimeField()),
                ("withdrawn_at", models.DateTimeField(null=True)),
                (
                    "driver",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.DO_NOTHING,
                        related_name="location_consents",
                        to="dispatch.driver",
                    ),
                ),
            ],
            options={"db_table": "location_consents", "managed": False},
        ),
    ]
