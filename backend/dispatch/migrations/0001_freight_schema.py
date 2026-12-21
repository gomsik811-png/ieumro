from pathlib import Path

from django.db import migrations

SQL = Path(__file__).resolve().parent.parent / "sql" / "0001_schema_v0_4.sql"


class Migration(migrations.Migration):
    """팀 SQL 초안을 그대로 설치한다. 선착순 확정과 계약서 생성 규칙은 SQL 함수와 트리거에 있다."""

    initial = True
    dependencies = []
    # 목록으로 넘겨야 Django가 함수 본문의 세미콜론에서 문장을 나누지 않는다.
    operations = [
        migrations.RunSQL([SQL.read_text(encoding="utf-8")]),
        migrations.RunSQL("CREATE SEQUENCE freight.request_number_seq START 2001"),
    ]
