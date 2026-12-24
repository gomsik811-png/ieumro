from pathlib import Path

from django.db import migrations

SQL = Path(__file__).resolve().parent.parent / "sql" / "0016_add_ons.sql"


class Migration(migrations.Migration):
    """차량의 문 크기를 추가하고, 혼적 규칙을 화물 종류 코드로 확인한다."""

    dependencies = [("dispatch", "0015_vehicle_types")]
    operations = [migrations.RunSQL([SQL.read_text(encoding="utf-8")])]
