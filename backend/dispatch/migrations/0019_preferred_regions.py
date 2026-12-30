from pathlib import Path

from django.db import migrations, models
from django.db.models.functions import Now

SQL = Path(__file__).resolve().parent.parent / "sql" / "0019_preferred_regions.sql"


class Migration(migrations.Migration):
    """거점에 지역을 붙이고, 기사가 선호 지역을 여러 개 고를 수 있게 한다."""

    dependencies = [("dispatch", "0018_driver_vehicles")]
    operations = [
        migrations.RunSQL([SQL.read_text(encoding="utf-8")]),
        migrations.CreateModel(
            name="Region",
            fields=[
                ("code", models.TextField(primary_key=True, serialize=False)),
                ("name", models.TextField(unique=True)),
                ("full_name", models.TextField(unique=True)),
                ("sort_order", models.IntegerField()),
                ("active", models.BooleanField(default=True)),
            ],
            options={"db_table": "regions", "managed": False},
        ),
        migrations.CreateModel(
            name="DriverPreferredRegion",
            fields=[
                (
                    "pk",
                    models.CompositePrimaryKey(
                        "driver_id", "region_id", blank=True, editable=False, primary_key=True, serialize=False
                    ),
                ),
                ("created_at", models.DateTimeField(db_default=Now())),
            ],
            options={"db_table": "driver_preferred_regions", "managed": False},
        ),
    ]
