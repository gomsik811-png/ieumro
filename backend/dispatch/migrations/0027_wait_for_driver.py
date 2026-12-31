from pathlib import Path

from django.db import migrations

SQL = Path(__file__).resolve().parent.parent / "sql" / "0027_wait_for_driver.sql"


class Migration(migrations.Migration):
    """화주가 기사 기다리기를 켰는지 요청에 저장한다."""

    dependencies = [("dispatch", "0026_contract_places")]
    operations = [migrations.RunSQL([SQL.read_text(encoding="utf-8")])]
