from pathlib import Path

from django.db import migrations, models

SQL = Path(__file__).resolve().parent.parent / "sql" / "0015_vehicle_types.sql"


class Migration(migrations.Migration):
    """적재함 형태와 톤급을 목록에서 고르고, 기사가 차량을 여러 대 가질 수 있게 한다."""

    # 0014(구간·거리 조건)는 다른 브랜치에 있다. 나중에 병합하는 쪽이 앞 번호를 가리키도록 고친다.
    dependencies = [("dispatch", "0013_availability_deleted")]
    operations = [
        migrations.RunSQL([SQL.read_text(encoding="utf-8")]),
        migrations.CreateModel(
            name="BodyType",
            fields=[
                ("code", models.TextField(primary_key=True, serialize=False)),
                ("name", models.TextField(unique=True)),
                ("sort_order", models.IntegerField()),
                ("active", models.BooleanField(default=True)),
            ],
            options={"db_table": "body_types", "managed": False},
        ),
        migrations.CreateModel(
            name="TonnageClass",
            fields=[
                ("code", models.TextField(primary_key=True, serialize=False)),
                ("name", models.TextField(unique=True)),
                ("size_rank", models.IntegerField(unique=True)),
                ("active", models.BooleanField(default=True)),
            ],
            options={"db_table": "tonnage_classes", "managed": False},
        ),
    ]
