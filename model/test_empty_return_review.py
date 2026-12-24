from dataclasses import replace
from datetime import datetime
import unittest

from model.consolidation import evaluate_add_ons
from model.consolidation_examples import at, scenario_input
from model.empty_return_review import ReturnLeg, compare_empty_return


class EmptyReturnReviewTests(unittest.TestCase):
    def setUp(self):
        self.data = scenario_input()
        self.data["trip"]["orders"] = self.data["trip"]["orders"][1:2]  # 천안 → 대구만 적재.
        self.data["requests"] = self.data["requests"][:2]  # 대구 → 부산을 채우는 후보는 1062.
        self.original = evaluate_add_ons(self.data)
        self.base = self.leg(self.original["baseline"]["stops"])
        self.returns = {
            r["request_id"]: self.leg(r["proposed_stops"]) for r in self.original["candidates"] if r["eligible"]
        }

    def leg(self, stops):
        depart = datetime.fromisoformat(stops[-1]["planned_departure_at"])
        return ReturnLeg("부산", "복귀거점", depart, 20_000, 1_800, "DEMO_MANUAL")

    def review(self):
        return compare_empty_return(self.data, return_hub_id="복귀거점",
                                    baseline_return=self.base, candidate_returns=self.returns)

    def test_compare_on_same_feasible_set_without_changing_production(self):
        result = self.review()
        self.assertTrue(result["review_only"])
        self.assertEqual(result["baseline_empty_m"], 220_000)
        self.assertEqual(result["profit_first"], ["1061", "1062"])
        self.assertEqual(result["empty_first"], ["1062", "1061"])
        self.assertEqual([r["empty_saved_m"] for r in result["candidates"]], [0, 110_000])
        self.assertEqual(evaluate_add_ons(self.data), self.original)

    def test_finishing_return_at_shift_end_is_accepted_but_one_second_late_is_not(self):
        r = self.returns["1062"]
        end = datetime.fromisoformat(self.data["trip"]["available_to"])
        seconds = int((end - r.departure_at).total_seconds())
        self.returns["1062"] = replace(r, duration_s=seconds)
        self.assertIn("1062", self.review()["empty_first"])
        self.returns["1062"] = replace(r, duration_s=seconds + 1)
        self.assertEqual(self.review()["empty_first"], ["1061"])
        self.assertEqual(self.review()["candidates"][1]["return_reason"], "RETURN_AFTER_SHIFT")

    def test_new_freight_deadline_cannot_be_traded_for_empty_mileage(self):
        self.data["requests"][1]["delivery_deadline_at"] = at("14:59")
        result = self.review()
        self.assertNotIn("1062", result["empty_first"])
        self.assertIn("DELIVERY_DEADLINE", result["candidates"][1]["model_reason_codes"])

    def test_route_must_be_known_and_match_each_plan(self):
        self.returns["1062"] = self.base  # 상하차 시간이 달라 출발 시각이 맞지 않음.
        self.assertEqual(self.review()["candidates"][1]["return_reason"], "RETURN_ROUTE_UNVERIFIED")
        self.base = None
        self.assertEqual(self.review()["empty_first"], [])

    def test_does_not_assume_return_before_a_confirmed_pickup(self):
        self.data["trip"].update(next_pickup_at=at("17:40"), transfer_min=15)
        result = self.review()
        self.assertEqual(result["baseline_reason"], "NEXT_PICKUP_NOT_RETURN")
        self.assertEqual(result["empty_first"], [])

    def test_unknown_distance_is_not_zero(self):
        self.data["trip"]["segments"][0]["segment_km"] = None
        result = self.review()
        self.assertIsNone(result["baseline_empty_m"])
        self.assertEqual(result["baseline_reason"], "EMPTY_DISTANCE_UNVERIFIED")
        self.assertEqual(result["empty_first"], [])
