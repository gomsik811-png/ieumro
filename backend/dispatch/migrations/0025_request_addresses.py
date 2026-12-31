from pathlib import Path

from django.db import migrations

SQL = Path(__file__).resolve().parent.parent / "sql" / "0025_request_addresses.sql"


class Migration(migrations.Migration):
    """요청 차수에 화주가 입력한 상차지·하차지 주소와 좌표를 저장한다."""

    # 0021은 0022 다음에 병합됐다. 0023은 선호 지역 점수, 0024는 하차 완료 차단 번호로 비워 두었다.
    dependencies = [("dispatch", "0021_add_on_codes")]
    operations = [migrations.RunSQL([SQL.read_text(encoding="utf-8")])]
