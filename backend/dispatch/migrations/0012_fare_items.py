from django.db import migrations, models
from django.db.models.functions import Now


class Migration(migrations.Migration):
    """추가 비용 모델을 등록한다. 테이블은 0001에 있어 DB는 바뀌지 않는다."""

    dependencies = [("dispatch", "0011_cargo_mixing_rules")]
    operations = [
        migrations.CreateModel(
            name="FareItem",
            fields=[
                ("fare_item_id", models.TextField(primary_key=True, serialize=False)),
                ("item_type", models.TextField()),
                ("amount_krw", models.BigIntegerField()),
                ("reason", models.TextField()),
                ("registered_by", models.TextField()),
                ("status", models.TextField(default="PENDING")),
                ("created_at", models.DateTimeField(db_default=Now())),
                ("decided_at", models.DateTimeField(null=True)),
                ("reject_reason", models.TextField(null=True)),
            ],
            options={"db_table": "fare_items", "managed": False},
        ),
    ]
