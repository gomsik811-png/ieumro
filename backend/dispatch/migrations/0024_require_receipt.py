from pathlib import Path

from django.db import migrations

SQL = Path(__file__).resolve().parent.parent / "sql" / "0024_require_receipt.sql"
UNDO = """
DROP TRIGGER IF EXISTS receipt_check ON freight.requests;
DROP TRIGGER IF EXISTS receipt_check ON freight.assignments;
DROP TRIGGER IF EXISTS receipt_check ON freight.transport_events;
DROP FUNCTION IF EXISTS freight.require_receipt();
"""


class Migration(migrations.Migration):
    """인수 번호나 화주 승인 없이 하차 완료를 저장하지 못하게 한다. 이미 완료된 배차는 그대로 둔다."""

    # 0021은 번호와 달리 0022 다음에 적용된다. 0023은 선호 지역 점수 번호로 비워 두었다.
    dependencies = [("dispatch", "0021_add_on_codes")]
    operations = [migrations.RunSQL([SQL.read_text(encoding="utf-8")], UNDO)]
