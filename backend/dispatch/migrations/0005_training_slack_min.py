from pathlib import Path

from django.db import migrations

SQL = Path(__file__).resolve().parent.parent / "sql" / "0005_training_slack_min.sql"


class Migration(migrations.Migration):
    """실측 학습 뷰에 점수용 실제 여유 slack_min을 더한다. 저장된 자료는 바꾸지 않는다."""

    dependencies = [("dispatch", "0004_schema_v0_5")]
    operations = [migrations.RunSQL([SQL.read_text(encoding="utf-8")])]
