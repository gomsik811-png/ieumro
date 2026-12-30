from pathlib import Path

import django.db.models.deletion
from django.db import migrations, models
from django.db.models.functions import Now

SQL = Path(__file__).resolve().parent.parent / "sql" / "0022_delivery_codes.sql"
ONE = django.db.models.deletion.DO_NOTHING


class Migration(migrations.Migration):
    """받는 사람, 인수 번호, 화주 승인, 인수 확인 기록과 모의 메시지를 저장한다. 하차 완료는 아직 막지 않는다."""

    # 0021은 혼적 최종 검사 번호로 비워 두었다.
    dependencies = [("dispatch", "0020_location_consents")]
    operations = [
        migrations.RunSQL([SQL.read_text(encoding="utf-8")]),
        migrations.CreateModel(
            name="DeliveryCode",
            fields=[
                ("code_id", models.TextField(primary_key=True, serialize=False)),
                ("code_hash", models.TextField()),
                ("sent_to_phone", models.TextField()),
                ("issued_at", models.DateTimeField(db_default=Now())),
                ("expires_at", models.DateTimeField()),
                ("failed_count", models.IntegerField(default=0)),
                ("voided_at", models.DateTimeField(null=True)),
                (
                    "assignment",
                    models.ForeignKey(on_delete=ONE, related_name="delivery_codes", to="dispatch.assignment"),
                ),
            ],
            options={"db_table": "delivery_codes", "managed": False},
        ),
        migrations.CreateModel(
            name="DeliveryApproval",
            fields=[
                ("approval_id", models.TextField(primary_key=True, serialize=False)),
                ("reason", models.TextField()),
                ("status", models.TextField(default="PENDING")),
                ("requested_at", models.DateTimeField(db_default=Now())),
                ("decided_at", models.DateTimeField(null=True)),
                ("reject_reason", models.TextField(null=True)),
                (
                    "assignment",
                    models.ForeignKey(on_delete=ONE, related_name="delivery_approvals", to="dispatch.assignment"),
                ),
            ],
            options={"db_table": "delivery_approvals", "managed": False},
        ),
        migrations.CreateModel(
            name="DeliveryConfirmation",
            fields=[
                (
                    "assignment",
                    models.OneToOneField(
                        on_delete=ONE,
                        primary_key=True,
                        related_name="delivery_confirmation",
                        serialize=False,
                        to="dispatch.assignment",
                    ),
                ),
                ("method", models.TextField()),
                ("confirmed_at", models.DateTimeField(db_default=Now())),
                ("approval", models.ForeignKey(null=True, on_delete=ONE, to="dispatch.deliveryapproval")),
                ("code", models.ForeignKey(null=True, on_delete=ONE, to="dispatch.deliverycode")),
            ],
            options={"db_table": "delivery_confirmations", "managed": False},
        ),
        migrations.CreateModel(
            name="DemoMessage",
            fields=[
                ("message_id", models.TextField(primary_key=True, serialize=False)),
                ("data_mode", models.TextField(default="DEMO")),
                ("to_phone", models.TextField()),
                ("body", models.TextField()),
                ("sent_at", models.DateTimeField(db_default=Now())),
                ("request", models.ForeignKey(on_delete=ONE, related_name="demo_messages", to="dispatch.request")),
            ],
            options={"db_table": "demo_messages", "managed": False},
        ),
    ]
