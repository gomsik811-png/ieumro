from pathlib import Path

from django.db import migrations

SQL = Path(__file__).resolve().parent.parent / "sql" / "0028_mock_payment_demo_only.sql"


class Migration(migrations.Migration):
    """실제 거래가 모의 결제로 정산되지 않게 막는다."""

    dependencies = [("dispatch", "0027_wait_for_driver")]
    operations = [migrations.RunSQL([SQL.read_text(encoding="utf-8")])]
