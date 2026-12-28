from django.db import migrations, models
from django.db.models.functions import Now


class Migration(migrations.Migration):
    """기사 차량 모델을 등록한다. 테이블은 0015에 있어 DB는 바뀌지 않는다."""

    dependencies = [("dispatch", "0017_contract_terms")]
    operations = [
        migrations.CreateModel(
            name="DriverVehicle",
            fields=[
                (
                    "pk",
                    models.CompositePrimaryKey(
                        "driver_id", "vehicle_id", blank=True, editable=False, primary_key=True, serialize=False
                    ),
                ),
                ("registered_at", models.DateTimeField(db_default=Now())),
                ("active", models.BooleanField(default=True)),
            ],
            options={"db_table": "driver_vehicles", "managed": False},
        ),
    ]
