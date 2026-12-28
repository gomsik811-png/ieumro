from pathlib import Path

from django.db import migrations

SQL = Path(__file__).resolve().parent.parent / "sql" / "0017_contract_terms.sql"


class Migration(migrations.Migration):
    """계약서의 차량 형태와 화물 종류를 이름으로 적고, 혼적 화물의 상·하차 예정 시각을 맞춘다."""

    dependencies = [("dispatch", "0016_add_ons")]
    operations = [migrations.RunSQL([SQL.read_text(encoding="utf-8")])]
