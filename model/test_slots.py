"""공유 시연 자료의 7개 상차 시각 × 8명. ZIP에서 CSV 세 개만 읽는다."""

import csv
import unittest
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
        "driver_state": "EMPTY", "has_overlap": False, "current_unload_at": None,
        "next_pickup_at": None, "transfer_min": None,
    }


def make_cases():
    with ZipFile(DEMO) as archive:
        orders = {r["request_id"]: r for r in _rows(archive, "requests.csv")}
        drivers = _rows(archive, "drivers.csv")
        slots = _rows(archive, "expected_slots.csv")

    for index, slot in enumerate(slots, 1):
        order = orders[slot["request_id"]]
        expected = sorted(filter(None, slot["eligible_ids"].split("|")))
        if len(expected) != int(slot["eligible_count"]):
            raise ValueError(f"시연 자료의 기대 인원과 기사 목록이 다릅니다. {slot}")
        yield {
            "schema_version": "recommendation.v1", "run_id": f"preview-{index}",
            "purpose": "PREVIEW", "match_mode": "INITIAL", "data_mode": order["source"],
            "evaluated_at": "2026-12-24T07:00:00+09:00", "pickup_at": slot["pickup_at"],
            "request": _request(order), "candidates": [_candidate(row) for row in drivers],
        }, expected


class SlotTests(unittest.TestCase):
    def test_shared_slots(self):
        from model.recommendation import recommend

        cases = list(make_cases())
        self.assertEqual(len(cases), 7)
        seen = set()
        for payload, expected in cases:
            key = payload["request"]["request_id"], payload["pickup_at"]
            with self.subTest(request_id=key[0], pickup_at=key[1]):
                self.assertNotIn(key, seen)
                seen.add(key)
                ids = [c["driver_id"] for c in payload["candidates"]]
                self.assertEqual(len(set(ids)), 8)
                result = recommend(payload)
                rows = result["candidates"]
                self.assertCountEqual([c["driver_id"] for c in rows], ids)
                self.assertEqual(result["run"]["eligible_count"], len(expected))
                self.assertEqual(sorted(c["driver_id"] for c in rows if c["eligible"]), expected)
                for row in rows:
                    passed = row["driver_id"] in expected
                    self.assertIs(row["eligible"], passed)
                    self.assertEqual(row["score"] is not None, passed)
