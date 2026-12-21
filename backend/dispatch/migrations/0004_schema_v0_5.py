from pathlib import Path

from django.db import migrations

SQL = Path(__file__).resolve().parent.parent / "sql" / "0004_upgrade_v0_5.sql"


class Migration(migrations.Migration):
    """v0.4 스키마를 v0.5로 올린다. 기존 평가 기록은 바꾸지 않으며 되돌리기는 지원하지 않는다."""

    dependencies = [("dispatch", "0003_delivery_proof")]
    # 목록으로 넘겨야 Django가 함수 본문의 세미콜론에서 문장을 나누지 않는다.
    operations = [migrations.RunSQL([SQL.read_text(encoding="utf-8")])]
