"""기사 모형의 계산과 공개 정책을 분리하고, 후보 전체의 복귀를 확인한다."""
from copy import deepcopy
from decimal import Decimal
import unittest
from unittest.mock import patch

from model import driver_model
from model.service_ranking import order_active_offers, public_ranking, rank_for_service


def decision(scope="DEMO"):
    rows = []
    for rank, (key, group, km) in enumerate([("B", "A", 9), ("A", "A", 4), ("C", "B", 3)], 1):
        rows.append({
            "driver_id": key, "grade": group, "score": 95 - rank * 10, "deadhead_km": km,
            "prefers_destination": True, "eligible": True, "rank": rank,
            "feature_snapshot": {"weight_kg": 800, "capacity_kg": 1000, "slack_min": 60},
        })
    rows.append({"eligible": False, "driver_id": "X", "rank": None, "reason_codes": ["OVERLAP"]})
    return {
        "run": {"policy": "SCORE", "model_version": "score-v1.1", "data_mode": scope,
                "eligible_count": 3, "fallback_reason": None},
        "candidates": rows,
    }


def rank(result, km=260, fee=312000):
    rank_for_service(result, route_km=km, fare_krw=fee, enabled=True)
    return public_ranking(result)


class ServiceTests(unittest.TestCase):
    def test_same_grade_tie_prefers_closer_driver_then_id(self):
        with patch.object(driver_model, "predict_driver", return_value=80) as predict:
            for distance in (4, 9):
                result = decision()
                rows = result["candidates"]
                rows[1]["deadhead_km"] = distance
                blocked = deepcopy(rows[-1])
                self.assertEqual(rank(result)["source"], "MODEL")
                self.assertEqual([r["driver_id"] for r in result["candidates"]], ["A", "B", "C", "X"])
                self.assertEqual([r["rank"] for r in result["candidates"]], [1, 2, 3, None])
                self.assertEqual(result["candidates"][-1], blocked)
            self.assertEqual(predict.call_count, 6)

    def test_real_is_never_scored_by_synthetic_model(self):
        with patch.object(driver_model, "predict_driver") as predict:
            self.assertEqual(rank(decision("REAL"))["source"], "SCORE")
            predict.assert_not_called()

    def test_invalid_distance_and_rate_preserve_order(self):
        for km, fare in [(None, 100), (False, 1200), (0, 1), (float("nan"), 9), (10**500, 90),
                         (float("inf"), 9), (Decimal("sNaN"), 9), (1, None), (1, True),
                         (1, 899), (1, 2201), (260, 0)]:
            with self.subTest(km=km, fare=fare):
                result = decision()
                self.assertEqual(rank(result, km, fare)["source"], "SCORE")
                self.assertEqual([r["driver_id"] for r in result["candidates"]], ["B", "A", "C", "X"])
        for fee in (900, 2200):
            self.assertEqual(rank(decision(), Decimal("1"), fee)["source"], "MODEL")

    def test_no_partial_scores_or_resurrection(self):
        result = decision()
        result["candidates"][2]["prefers_destination"] = None
        self.assertEqual(rank(result)["source"], "SCORE")
        self.assertEqual([r["feature_snapshot"]["ranking"]["source"] for r in result["candidates"][:3]],
                         ["SCORE"] * 3)
        self.assertNotIn("feature_snapshot", result["candidates"][-1])

    def test_damaged_optional_model_features_fall_back_for_the_whole_batch(self):
        changes = [
            ("weight_kg", None), ("weight_kg", "800"), ("weight_kg", True),
            ("weight_kg", -800), ("weight_kg", float("nan")),
            ("capacity_kg", None), ("capacity_kg", 0), ("capacity_kg", -1000),
            ("capacity_kg", True), ("capacity_kg", float("inf")),
            ("capacity_kg", 10**500),
            ("slack_min", None), ("slack_min", "60"),
        ]
        cases = [(key, value, False) for key, value in changes]
        cases += [(key, None, True) for key in ("weight_kg", "capacity_kg", "slack_min")]
        for key, value, remove in cases:
            with self.subTest(key=key, value=value, remove=remove):
                result = decision()
                snapshot = result["candidates"][2]["feature_snapshot"]
                if remove:
                    snapshot.pop(key)
                else:
                    snapshot[key] = value
                before = [(r["driver_id"], r.get("grade"), r["rank"], r["eligible"])
                          for r in result["candidates"]]
                self.assertEqual(rank(result)["source"], "SCORE")
                self.assertEqual([(r["driver_id"], r.get("grade"), r["rank"], r["eligible"])
                                  for r in result["candidates"]], before)
                self.assertTrue(all(r["feature_snapshot"]["ranking"]["source"] == "SCORE"
                                    for r in result["candidates"] if r["eligible"]))

    def test_current_grade_goes_first_even_if_later_grade_scores_higher(self):
        result = decision()
        with patch.object(driver_model, "predict_driver", side_effect=[1, 2, 99]):
            self.assertEqual(rank(result)["score"], 2)
            self.assertEqual(result["candidates"][2]["driver_id"], "C")

    def test_incompatible_active_calls_do_not_mix_scores(self):
        def record(score):
            return {"source": "MODEL", "model_version": driver_model.MODEL_VERSION, "score": score}
        active = ["first", "second", "third"]
        rows = dict(first=record(50), second=record(50), third=record(95))
        self.assertEqual(order_active_offers(active, rows), ["third", "first", "second"])
        for invalid in [None, {}, record(-1), record(None), record(True), record(float("nan")), record(101),
                        dict(record(50), model_version="older"), dict(record(50), source="SCORE")]:
            self.assertEqual(order_active_offers(active, dict(rows, first=invalid)), active)
        self.assertEqual(order_active_offers([], {}), [])
