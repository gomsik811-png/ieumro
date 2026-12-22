from pathlib import Path

from django.db import migrations

SQL = Path(__file__).resolve().parent.parent / "sql" / "0007_initial_offer_visibility.sql"


class Migration(migrations.Migration):
    """자동 최초 콜 일시 중단과 추천 이유 비공개를 적용한다."""

    dependencies = [("dispatch", "0006_offers")]
    operations = [migrations.RunSQL([SQL.read_text(encoding="utf-8")])]
