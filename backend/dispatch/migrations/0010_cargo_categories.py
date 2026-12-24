from pathlib import Path

from django.db import migrations, models

SQL = Path(__file__).resolve().parent.parent / "sql" / "0010_cargo_categories.sql"


class Migration(migrations.Migration):
    """화물 종류를 목록에서 고를 수 있게 코드표를 만들고 화물 품목에 연결한다."""

    dependencies = [("dispatch", "0009_cargo_size_checks")]
    operations = [
        migrations.RunSQL([SQL.read_text(encoding="utf-8")]),
        migrations.CreateModel(
            name="CargoCategory",
            fields=[
                ("code", models.TextField(primary_key=True, serialize=False)),
                ("name", models.TextField(unique=True)),
                ("default_mixing", models.TextField(default="REVIEW")),
                ("sort_order", models.IntegerField()),
                ("active", models.BooleanField(default=True)),
            ],
            options={"db_table": "cargo_categories", "managed": False},
        ),
    ]
