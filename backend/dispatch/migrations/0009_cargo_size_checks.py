from pathlib import Path

from django.db import migrations

SQL = Path(__file__).resolve().parent.parent / "sql" / "0009_cargo_size_checks.sql"


class Migration(migrations.Migration):
    """화물 치수와 부피가 어긋난 채 저장되지 않게 막는다. 0008은 모의 결제 브랜치가 쓴다."""

    dependencies = [("dispatch", "0007_initial_offer_visibility")]
    operations = [migrations.RunSQL([SQL.read_text(encoding="utf-8")])]
