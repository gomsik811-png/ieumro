from pathlib import Path

from django.db import migrations

SQL = Path(__file__).resolve().parent.parent / "sql" / "0023_preference_score.sql"


class Migration(migrations.Migration):
    """후보마다 상차지 지역 선호를 저장하고 score-v1.2의 선호 점수를 검사한다. score-v1.1은 그대로 둔다."""

    # 번호와 달리 0024 다음에 적용된다.
    dependencies = [("dispatch", "0024_require_receipt")]
    operations = [migrations.RunSQL([SQL.read_text(encoding="utf-8")])]
