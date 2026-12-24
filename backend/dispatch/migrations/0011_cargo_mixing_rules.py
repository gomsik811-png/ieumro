from pathlib import Path

from django.db import migrations

SQL = Path(__file__).resolve().parent.parent / "sql" / "0011_cargo_mixing_rules.sql"


class Migration(migrations.Migration):
    """화물 종류를 14개로 바꾸고 종류 쌍별 혼적 규칙 CARGO-v1을 넣는다."""

    dependencies = [("dispatch", "0010_cargo_categories")]
    operations = [migrations.RunSQL([SQL.read_text(encoding="utf-8")])]
