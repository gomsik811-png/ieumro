"""Django 내부 계약, 가상 1042번, 잘못된 데이터 및 장애 격리 검증."""

import json
import unittest
from copy import deepcopy
from unittest.mock import patch

from model import scoring
from model.io_examples import DEST, artifacts
from model.recommendation import ContractError, recommend, to_db_rows


def load(name):
    return json.loads((DEST / name).read_text(encoding="utf-8"))


class ContractTests(unittest.TestCase):
    def setUp(self):
        self.p = load("1042.input.json")
        self.r = self.p["request"]
        self.a, self.b, self.c, self.d, self.e, self.h = self.p["candidates"]

    def row(self, driver):
        return next(c for c in recommend(self.p)["candidates"] if c["driver_id"] == driver)

    def invalid(self, code="INVALID_INPUT"):
        with self.assertRaises(ContractError) as exc:
            recommend(self.p)
        self.assertEqual(exc.exception.code, code)
        return exc.exception.as_dict()

    def test_reproducible_files(self):
        for name, value in artifacts():
            with self.subTest(name=name):
                self.assertEqual(load(name), value)

    def test_golden_1042(self):
        saved = deepcopy(self.p)
        result = recommend(self.p)
        self.assertEqual(self.p, saved)
        self.assertEqual(result, load("1042.output.json"))
        self.assertEqual(result["expected_unload_at"], "2026-12-24T15:00:00+09:00")
        self.assertEqual(result["run"]["eligible_count"], 3)
        valid = [r for r in result["candidates"] if r["eligible"]]
        self.assertEqual([(r["driver_id"], r["score"], r["grade"], r["rank"]) for r in valid],
                         [("B", 91.5, "A", 1), ("A", 67.3, "B", 2), ("H", 29.8, "C", 3)])
        self.assertEqual(scoring.opening_offsets(r["grade"] for r in valid),
                         {"A": 0, "B": 60, "C": 180})
        for driver, reason in [("C", "TOO_LATE"), ("D", "TYPE"), ("E", "CAPACITY")]:
            row = self.row(driver)
            self.assertEqual(row["reason_codes"], [reason])
            self.assertEqual(row["recommend_reasons"], [])
            for key in ("score", "grade", "rank", "score_parts"):
                self.assertIsNone(row[key])
        self.p["candidates"].reverse()
        self.assertEqual(result, recommend(self.p))

    def test_db_mapping_and_three_way_preference(self):
        result = recommend(self.p)
        run, rows = to_db_rows(result)
        self.assertEqual(run["model_version"], "score-v1.1")
        self.assertEqual(run["request_id"], "1042")
        self.assertEqual(run["revision"], 2)
        self.assertEqual([r["prefers_destination"] for r in rows[:3]], [True, False, None])
        self.assertEqual([r["score_parts"]["preference"] for r in rows[:3]], [10, 0, 5])
        self.assertIn("score", result["candidates"][0])
        for c in rows:
            self.assertNotIn("score", c)
            self.assertNotIn("open_at", c)
            self.assertNotIn("model_version", c)
            self.assertEqual(c["run_id"], run["run_id"])
            self.assertIn("slack_min", c["feature_snapshot"])
            if c["eligible"]:
                self.assertLessEqual(abs(sum(c["score_parts"].values()) - c["model_score"]), .051)

    def test_unsupported_modes_unknown_key_and_mixed_source(self):
        for obj, key, wrong in [
            (self.p, "schema_version", "v99"), (self.p, "match_mode", "ADD_ON"),
            (self.p, "purpose", "SEND"), (self.r, "dispatch_mode", "DIRECT"),
            (self.a, "driver_state", "CONSOLIDATION"), (self.a, "driver_state", "READY"),
            (self.a, "approval_status", "SUSPENDED"), (self.b, "approval_status", "PENDING"),
            (self.h, "data_mode", "REAL"), (self.p, "data_mode", "PUBLIC"),
        ]:
            with self.subTest(key=key, wrong=wrong), patch.dict(obj, {key: wrong}):
                self.invalid()
        self.a["phone"] = "private-value"
        self.assertNotIn("private-value", str(self.invalid()))

    def test_strict_wire_types(self):
        for obj, key, wrong in [
            (self.p, "run_id", "abc:def"), (self.a, "driver_id", " A"),
            (self.r, "revision", 0), (self.r, "request_id", 1042), (self.r, "weight_kg", True),
            (self.r, "load_min", -1), (self.r, "drive_min", 0), (self.a, "capacity_kg", 0),
            (self.a, "approach_min", "10"), (self.a, "deadhead_km", 12.06001),
            (self.a, "deadhead_km", -1), (self.a, "deadhead_km", float("nan")),
            (self.a, "deadhead_km", float("inf")), (self.a, "deadhead_km", True),
            (self.a, "prefers_destination", "false"), (self.a, "prefers_destination", 1),
            (self.p, "evaluated_at", "2026-12-24T10:15:00"), (self.p, "pickup_at", 1234),
            (self.r, "latest_at", "2026-02-31T12:00:00+09:00"),
            (self.h, "available_from", self.h["available_to"]),
            (self.r, "fare_krw", -1), (self.r, "delivery_deadline_at", self.p["evaluated_at"]),
        ]:
            with self.subTest(key=key, wrong=wrong), patch.dict(obj, {key: wrong}):
                self.invalid()
        del self.r["request_id"]
        self.assertEqual(self.invalid()["error"]["fields"], ["request.request_id"])

    def test_selected_vs_preview_and_zero_fare(self):
        self.r["selected_pickup_at"] = self.r["preferred_at"]
        self.invalid()
        self.r["fare_krw"] = None
        self.p["purpose"] = "PREVIEW"
        self.assertEqual(recommend(self.p)["run"]["eligible_count"], 3)
        self.r["selected_pickup_at"] = self.p["pickup_at"]
        self.p["purpose"] = "SELECTED"
        self.invalid()
        self.r["fare_krw"] = 0
        self.assertEqual(recommend(self.p)["run"]["eligible_count"], 3)
        for at in ["09:30:00", "10:37:00", "11:30:00"]:
            self.p["pickup_at"] = self.r["selected_pickup_at"] = f"2026-12-24T{at}+09:00"
            self.invalid()

    def test_current_time_and_exact_boundaries(self):
        self.p["evaluated_at"] = "2026-12-24T01:40:00Z"  # 한국 10:40
        self.a.update(deadhead_km=30, approach_min=20, available_to="2026-12-24T15:00:00+09:00",
                      capacity_kg=800)
        self.assertTrue(self.row("A")["eligible"])
        self.p["evaluated_at"] = "2026-12-24T10:40:01+09:00"
        self.a.update(deadhead_km=30.001, available_to="2026-12-24T14:59:59+09:00")
        self.assertEqual(self.row("A")["reason_codes"], ["DISTANCE_LIMIT", "TOO_EARLY", "TOO_LATE"])

    def test_reserved_effective_slack_is_not_training_remaining(self):
        self.b.update(driver_state="RESERVED", next_pickup_at="2026-12-24T15:30:00+09:00",
                      transfer_min=20)
        row = self.row("B")
        self.assertEqual((row["remaining_min"], row["feature_snapshot"]["slack_min"]), (150, 10))
        self.assertEqual((row["score"], row["grade"]), (58.2, "B"))
        self.b["transfer_min"] = 30
        self.assertTrue(self.row("B")["eligible"])
        self.b["transfer_min"] = 31
        self.assertEqual(self.row("B")["reason_codes"], ["OVERLAP"])
        self.b["transfer_min"] = None
        self.assertEqual(self.row("B")["reason_codes"], ["MISSING_DATA"])

    def test_delivery_deadline_and_driving_end(self):
        self.r["delivery_deadline_at"] = "2026-12-24T15:00:00+09:00"
        self.assertEqual(self.row("B")["feature_snapshot"]["slack_min"], 0)
        self.assertEqual(self.row("B")["remaining_min"], 150)
        self.h["current_unload_at"] = "2026-12-24T10:25:01+09:00"
        self.assertEqual(self.row("H")["reason_codes"], ["TOO_EARLY"])
        self.h["current_unload_at"] = None
        self.assertEqual(self.row("H")["reason_codes"], ["MISSING_DATA"])
        self.r["delivery_deadline_at"] = "2026-12-24T14:59:59+09:00"
        self.assertEqual(self.row("B")["reason_codes"], ["TOO_LATE"])

    def test_missing_is_per_candidate_not_a_fallback(self):
        for field in ["approach_min", "deadhead_km", "has_overlap"]:
            with self.subTest(field=field), patch.dict(self.a, {field: None}):
                self.assertEqual(self.row("A")["reason_codes"], ["MISSING_DATA"])
                self.assertEqual(recommend(self.p)["run"]["policy"], "SCORE")
                self.assertEqual(self.row("B")["score"], 91.5)
        self.a.update(deadhead_km=0, approach_min=0)
        self.assertTrue(self.row("A")["eligible"])

    def test_multiple_reasons_volume_and_display(self):
        self.r["volume_m3"] = 1.2
        self.assertEqual(self.row("B")["reason_codes"], ["MISSING_DATA"])
        self.b.update(accepting_calls=False, origin_hub_id="BS", destination_hub_id="DJ",
                      capacity_volume_m3=1.1999, has_overlap=True)
        self.assertEqual(self.row("B")["reason_codes"],
                         ["OFF_DUTY", "ROUTE", "CAPACITY", "OVERLAP"])
        self.h.update(capacity_volume_m3=1.5, capacity_kg=900)  # 80% = 1.2m³
        self.assertEqual(self.row("H")["recommend_reasons"], ["적재율 88.9%"])

    def test_one_per_driver_and_all_excluded_reasons(self):
        other = dict(self.a, availability_id="av-0", deadhead_km=15, approach_min=9)
        self.p["candidates"].append(other)
        self.assertEqual(self.row("A")["availability_id"], "av-0")
        other["approach_min"] = 10
        self.assertEqual(self.row("A")["availability_id"], "av-0")
        other.update(deadhead_km=31, approach_min=1)
        self.assertEqual(self.row("A")["availability_id"], "av-A")
        self.a["vehicle_type"] = "DRY"
        other["vehicle_id"] = "v-0"
        self.assertCountEqual(self.row("A")["reason_codes"], ["DISTANCE_LIMIT", "TYPE"])
        self.assertEqual(len(self.row("A")["feature_snapshot"]["by_availability"]), 2)

    def test_conflicting_snapshot(self):
        for change in ({}, {"availability_id": "X", "capacity_kg": 999},
                       {"availability_id": "X", "accepting_calls": False}):
            with self.subTest(change=change):
                self.p["candidates"].append(dict(self.a, **change))
                self.invalid()
                self.p["candidates"].pop()

    def test_many_same_scores_no_limit(self):
        self.p["candidates"] = [
            dict(self.b, driver_id=f"B{i:02d}", vehicle_id=f"v{i}", availability_id=f"av{i}")
            for i in reversed(range(12))
        ]
        result = recommend(self.p)
        self.assertEqual(result["run"]["eligible_count"], 12)
        self.assertEqual([(c["driver_id"], c["grade"], c["rank"]) for c in result["candidates"]],
                         [(f"B{i:02d}", "A", i + 1) for i in range(12)])

    def test_empty_and_all_rejected(self):
        for candidates in [[], [self.c, self.d, self.e]]:
            self.p["candidates"] = candidates
            result = recommend(self.p)
            self.assertEqual(result["run"]["eligible_count"], 0)
            self.assertEqual(len(result["candidates"]), len(candidates))
            self.assertEqual(result["run"]["policy"], "SCORE")

    def test_atomic_fallback_only_for_calculation_failure(self):
        real = scoring.score_candidate

        def fail_second(**kwargs):
            if kwargs["driver_id"] == "B":
                raise ArithmeticError("scoring failure")
            return real(**kwargs)

        with patch.object(scoring, "score_candidate", side_effect=fail_second):
            result = recommend(self.p)
        run = result["run"]
        self.assertEqual((run["policy"], run["fallback_reason"], run["model_version"]),
                         ("DISTANCE", "SCORE_UNAVAILABLE", None))
        self.assertEqual([c["driver_id"] for c in result["candidates"] if c["eligible"]], ["A", "B", "H"])
        for row in result["candidates"]:
            self.assertIsNone(row["score"])
            self.assertIsNone(row["grade"])
            self.assertIsNone(row["score_parts"])
        with patch.object(scoring, "score_candidate", side_effect=TypeError("programming error")):
            with self.assertRaises(TypeError):
                recommend(self.p)

    def test_duration_overflow_is_input_error(self):
        self.r["drive_min"] = 2_147_483_647
        self.invalid("TIME_RANGE")
