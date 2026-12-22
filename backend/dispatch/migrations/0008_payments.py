from pathlib import Path

from django.db import migrations, models
from django.db.models.functions import Now

SQL = Path(__file__).resolve().parent.parent / "sql" / "0008_payments.sql"


class Migration(migrations.Migration):
    """모의 결제 시도와 수수료를 저장하고, 결제 중에는 정산액이 바뀌지 않게 막는다."""

    dependencies = [("dispatch", "0007_initial_offer_visibility")]
    operations = [
        migrations.RunSQL([SQL.read_text(encoding="utf-8")]),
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
            options={
                "db_table": "fare_items",
                "managed": False,
            },
        ),
        migrations.CreateModel(
            name="Payment",
            fields=[
                ("payment_id", models.TextField(primary_key=True, serialize=False)),
                ("payment_key", models.TextField()),
                ("provider", models.TextField(default="MOCK")),
                ("method", models.TextField()),
                ("settlement_krw", models.BigIntegerField()),
                ("fee_rate", models.DecimalField(decimal_places=4, max_digits=5)),
                ("fee_krw", models.BigIntegerField()),
                ("total_krw", models.BigIntegerField()),
                ("status", models.TextField(default="REQUESTED")),
                ("transaction_id", models.TextField(null=True)),
                ("failure_reason", models.TextField(null=True)),
                ("requested_at", models.DateTimeField(db_default=Now())),
                ("responded_at", models.DateTimeField(null=True)),
                ("data_mode", models.TextField()),
            ],
            options={
                "db_table": "payments",
                "managed": False,
            },
        ),
        migrations.CreateModel(
            name="Settlement",
            fields=[
                ("settlement_id", models.TextField(primary_key=True, serialize=False)),
                ("amount_krw", models.BigIntegerField()),
                ("status", models.TextField(default="PENDING")),
                ("created_at", models.DateTimeField(db_default=Now())),
                ("settled_at", models.DateTimeField(null=True)),
                ("data_mode", models.TextField()),
            ],
            options={
                "db_table": "settlements",
                "managed": False,
            },
        ),
    ]
