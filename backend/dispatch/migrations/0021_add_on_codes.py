from pathlib import Path

from django.db import migrations

SQL = Path(__file__).resolve().parent.parent / "sql" / "0021_add_on_codes.sql"


class Migration(migrations.Migration):
    """새 혼적 경로 확정 전 종류·버전 검증을 추가한다. 이미 확정한 운행은 유지한다."""

    # 먼저 배포된 0022의 이력을 수정하지 않고 기존 DB도 같은 순서로 이어서 설치한다.
    dependencies = [("dispatch", "0022_delivery_codes")]
    operations = [migrations.RunSQL([SQL.read_text(encoding="utf-8")])]
