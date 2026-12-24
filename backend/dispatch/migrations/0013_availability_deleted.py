from pathlib import Path

from django.db import migrations

SQL = Path(__file__).resolve().parent.parent / "sql" / "0013_availability_deleted.sql"


class Migration(migrations.Migration):
    """운행 정보를 지운 시각을 남긴다."""

    dependencies = [("dispatch", "0012_fare_items")]
    operations = [migrations.RunSQL([SQL.read_text(encoding="utf-8")])]
