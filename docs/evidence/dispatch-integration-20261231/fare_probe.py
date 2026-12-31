"""두 버전에서 같은 1042 운임 비교 API를 호출한다. 임시 사본의 backend/tests에서만 실행한다."""
import csv
import os
from pathlib import Path

from dispatch.models import Driver
from .test_dispatch import at
from .test_fare_compare import URL, body


def box(x, y, z, n):
    return dict(length_cm=str(x), width_cm=str(y), height_cm=str(z), quantity=n)


# 기대값은 6m³ × 80%, 250×150×160cm, 바닥 회전 허용, 총중량 800kg을 기준으로 정했다.
CASES = [
    ("부피 4.7999m³", {"volume_m3": "4.7999"}, ""),
    ("부피 4.8000m³", {"volume_m3": "4.8000"}, ""),
    ("부피 4.8001m³", {"volume_m3": "4.8001"}, "CAPACITY"),
    ("긴 변 250cm × 2개", box(250, 100, 50, 2), ""),
    ("긴 변 250.1cm × 2개", box(250.1, 100, 50, 2), "CARGO_DIMENSIONS"),
    ("바닥 회전 100×250cm", box(100, 250, 50, 2), ""),
    ("높이 161cm", box(100, 100, 161, 1), "CARGO_DIMENSIONS"),
    ("2.4m³ × 2개", box(100, 150, 160, 2), ""),
    ("2.4m³ × 3개", box(100, 150, 160, 3), "CAPACITY"),
]


def test_export_comparison(login, demo):
    Driver.objects.exclude(pk__in=["A", "B"]).update(approval_status="SUSPENDED")
    shipper = login("shipper")
    with Path(os.environ["FARE_EVIDENCE"]).open("w", encoding="utf-8-sig", newline="") as f:
        out = csv.writer(f, lineterminator="\n")
        out.writerow(["조건", "금액 구분", "운임(원)", "기대 후보(명)", "실제 후보(명)", "기대 사유", "실제 사유", "일치"])
        for title, inputs, expected in CASES:
            result = shipper.post(URL, body(demo, preferred_at=at(demo, 11).isoformat(), **inputs))
            assert result.status_code == 200, result.data
            rows = result.data["scenarios"]
            assert [r["source"] for r in rows] == ["CURRENT", "MODEL", "CUSTOM"]
            for row in rows:
                [slot] = row["slots"]
                n = 0 if expected else 2
                reasons = "|".join(slot["reason_codes"])
                actual = slot["eligible_count"]
                match = (n, expected) == (actual, reasons)
                out.writerow([title, row["source"], row["fare_krw"], n, actual, expected, reasons, int(match)])
