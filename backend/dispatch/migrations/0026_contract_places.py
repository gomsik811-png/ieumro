from pathlib import Path

from django.db import migrations

SQL = Path(__file__).resolve().parent.parent / "sql" / "0026_contract_places.sql"


class Migration(migrations.Migration):
    """계약서의 상차지·하차지를 화주가 입력한 주소로 적고, 받는 사람의 이름을 넣는다."""

    # 번호와 달리 0025, 0024, 0023 다음에 적용된다.
    dependencies = [("dispatch", "0023_preference_score")]
    operations = [migrations.RunSQL([SQL.read_text(encoding="utf-8")])]
