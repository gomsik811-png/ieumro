"""공유 시연 자료의 7개 상차 시각 × 8명. ZIP에서 CSV 세 개만 읽는다."""

import csv
from io import TextIOWrapper
from pathlib import Path
from zipfile import ZipFile


DEMO = Path(__file__).resolve().parents[1] / "docs" / "화물매칭_시연자료.zip"


def _rows(archive, name):
    with TextIOWrapper(archive.open(name), encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def _request(row):
    return {
        "request_id": row["request_id"], "revision": 1, "dispatch_mode": "AUTO",
        "origin_hub_id": row["origin"], "destination_hub_id": row["destination"],
        "required_type": row["required_type"], "weight_kg": int(row["weight_kg"]),
        "volume_m3": None, "delivery_deadline_at": None,
        "preferred_at": row["preferred_at"], "latest_at": row["latest_at"],
        "selected_pickup_at": row["preferred_at"], "step_min": int(row["step_min"]),
        "load_min": int(row["load_min"]), "drive_min": int(row["drive_min"]),
        "unload_min": int(row["unload_min"]), "fare_krw": int(row["fare_krw"]),
    }


def _candidate(row):
    # 원본에는 운행 이력과 승인 여부가 없어 승인된 빈 차로 가정한다.
    driver = row["driver_id"]
    return {
        "driver_id": driver, "availability_id": f"av-{driver}", "vehicle_id": f"v-{driver}",
        "data_mode": row["source"], "approval_status": "APPROVED", "accepting_calls": True,
        "origin_hub_id": row["origin"], "destination_hub_id": row["destination"],
        "vehicle_type": row["vehicle_type"], "capacity_kg": int(row["capacity_kg"]),
        "capacity_volume_m3": None, "available_from": row["available_from"],
        "available_to": row["available_to"], "deadhead_km": float(row["deadhead_km"]),
        "approach_min": int(row["approach_min"]),
        "prefers_destination": {"0": False, "1": True, "": None}[row["prefers_destination"]],
        "driver_state": "EMPTY", "current_unload_at": None,
        "next_pickup_at": None, "transfer_min": None,
    }


EVALUATED_AT = "2026-12-24T07:00:00+09:00"


def demo_inputs():
    """상차 시각과 기사 판정은 요청과 근무 자료 두 파일에서만 계산한다."""
    with ZipFile(DEMO) as archive:
        orders = _rows(archive, "requests.csv")
        drivers = _rows(archive, "drivers.csv")
    for order in orders:
        yield {
            "schema_version": "recommendation.v1", "preview_id": f"demo-{order['request_id']}-r1",
            "match_mode": "INITIAL", "data_mode": order["source"],
            "evaluated_at": EVALUATED_AT, "request": _request(order),
        }, [_candidate(row) for row in drivers]


def expected_slots():
    """계산 후 대조할 정답표. 후보의 순서는 검사하지 않는다."""
    with ZipFile(DEMO) as archive:
        slots = _rows(archive, "expected_slots.csv")
    expected = {}
    for slot in slots:
        key = slot["request_id"], slot["pickup_at"]
        ids = sorted(filter(None, slot["eligible_ids"].split("|")))
        if key in expected or len(set(ids)) != len(ids) or len(ids) != int(slot["eligible_count"]):
            raise ValueError(f"시연 자료의 기대 인원과 기사 목록을 확인하세요. {slot}")
        expected[key] = ids
    return expected


def make_cases():
    """기존 단건 입출력 회귀 시험용. 3.2의 시간대 생성에는 사용하지 않는다."""
    inputs = {p["request"]["request_id"]: (p, drivers) for p, drivers in demo_inputs()}
    for index, ((request_id, pickup), ids) in enumerate(expected_slots().items(), 1):
        base, drivers = inputs[request_id]
        yield {
            "schema_version": base["schema_version"], "run_id": f"preview-{index}",
            "purpose": "PREVIEW", "match_mode": "INITIAL", "data_mode": base["data_mode"],
            "evaluated_at": base["evaluated_at"], "pickup_at": pickup,
            "request": base["request"].copy(),
            "candidates": [dict(driver, has_overlap=False) for driver in drivers],
        }, ids
