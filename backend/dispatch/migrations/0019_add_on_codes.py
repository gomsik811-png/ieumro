from pathlib import Path

from django.db import migrations

SQL = Path(__file__).resolve().parent.parent / "sql" / "0019_add_on_codes.sql"


class Migration(migrations.Migration):
    """새 혼적 경로 확정 전 종류·버전 검증을 추가한다. 이미 확정한 운행은 유지한다."""

    dependencies = [("dispatch", "0018_driver_vehicles")]
    operations = [migrations.RunSQL([SQL.read_text(encoding="utf-8")])]
