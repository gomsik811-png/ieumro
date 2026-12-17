"""공유 시연 자료로 계산한 비교표, 기사별 근거와 화주용 예시를 재생성한다."""

import csv
from io import StringIO
import json
from pathlib import Path

from .demo_data import demo_inputs, expected_slots
from .schedule import snapshot_lookup
from .slot_view import render
from .slots import compare_slots, shipper_preview


DEST = Path(__file__).parent / "fixtures" / "slots"


def comparisons():
    for payload, shifts in demo_inputs():
        # 시연에는 예약 이력이 없다. 겹치는 운행이 없다고 가정한다.
        yield payload["request"], compare_slots(payload, snapshot_lookup(shifts, []))


def build_reports(results):
    expected = expected_slots()
    reports = []
    for request, comparison in results:
        slots = []
        for entry in comparison["slots"]:
            result = entry["result"]
            run = result["run"]
            key = (run["request_id"], run["pickup_at"])
            if key not in expected:
                raise ValueError(f"정답표에 없거나 중복된 시각 {key}")
            drivers = [{
                "driver_id": c["driver_id"], "reason_codes": c["reason_codes"],
                "primary_reason": entry["primary_by_driver"][c["driver_id"]],
                "remaining_min": c["remaining_min"], "eligible": c["eligible"],
            } for c in sorted(result["candidates"], key=lambda c: c["driver_id"])]
            eligible = [c["driver_id"] for c in drivers if c["eligible"]]
            if len(eligible) != run["eligible_count"]:
                raise ValueError(f"집계와 실제 후보 목록 불일치 {key}")
            slots.append({
                "pickup_at": run["pickup_at"], "expected_unload_at": result["expected_unload_at"],
                "eligible_ids": eligible, "expected_ids": expected.pop(key),
                "added_ids": entry["added_ids"], "lost_ids": entry["lost_ids"], "drivers": drivers,
            })
        reports.append({"request": request, "evaluated_at": comparison["evaluated_at"], "slots": slots})
    if expected:
        raise ValueError(f"조회하지 않은 시각 {list(expected)}")
    return reports


def audit_csv(reports):
    stream = StringIO(newline="")
    writer = csv.writer(stream, lineterminator="\n")
    writer.writerow(["요청", "상차", "하차 완료", "기사", "기대", "결과", "일치", "주요 사유",
                     "전체 제외 사유", "근무 여유(분)", "직전 시각 대비"])
    for report in reports:
        for slot in report["slots"]:
            for row in slot["drivers"]:
                driver = row["driver_id"]
                expected = driver in slot["expected_ids"]
                change = "추가" if driver in slot["added_ids"] else "이탈" if driver in slot["lost_ids"] else ""
                writer.writerow([
                    report["request"]["request_id"], slot["pickup_at"], slot["expected_unload_at"],
                    driver, "가능" if expected else "제외", "가능" if row["eligible"] else "제외",
                    "일치" if expected == row["eligible"] else "불일치",
                    row["primary_reason"] or "", "|".join(row["reason_codes"]), row["remaining_min"], change,
                ])
    return stream.getvalue().encode("utf-8-sig")


def artifacts(results, reports):
    public = [shipper_preview(comparison) for _, comparison in results]
    return {
        "시간대비교.html": render(reports).encode("utf-8"),
        "기사별판정.csv": audit_csv(reports),
        "shipper.json": (json.dumps(public, ensure_ascii=False, indent=2) + "\n").encode("utf-8"),
    }


if __name__ == "__main__":
    results = list(comparisons())
    reports = build_reports(results)
    failures = []
    for report in reports:
        for slot in report["slots"]:
            key = report["request"]["request_id"], slot["pickup_at"]
            print(*key, "expected", slot["expected_ids"], "actual", slot["eligible_ids"])
            if slot["expected_ids"] != slot["eligible_ids"]:
                failures.append(key)
    if failures:
        raise SystemExit(f"후보 불일치 {failures}")
    DEST.mkdir(parents=True, exist_ok=True)
    for name, data in artifacts(results, reports).items():
        (DEST / name).write_bytes(data)
