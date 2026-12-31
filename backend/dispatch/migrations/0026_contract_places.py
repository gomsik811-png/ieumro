from pathlib import Path

from django.db import migrations

SQL = Path(__file__).resolve().parent.parent / "sql" / "0026_contract_places.sql"


class Migration(migrations.Migration):
    """계약서의 상차지·하차지를 화주가 입력한 주소로 적고, 받는 사람의 이름을 넣는다."""

    # 0024는 0025 다음에 이어져 있다.
    dependencies = [("dispatch", "0024_require_receipt")]
    operations = [migrations.RunSQL([SQL.read_text(encoding="utf-8")])]
