"""고정 방문 순서에서 추가 운행비와 공차 주행 시간을 독립적으로 대조한다."""

from copy import deepcopy
from datetime import datetime, timedelta
from itertools import combinations
import unittest

from model.consolidation import evaluate_add_ons, recheck_add_on
from model.consolidation_examples import at, scenario_after, scenario_input
from model.recommendation import ContractError


def costs(fuel=3000, toll=1500, other=500):
    return dict(fuel_krw=fuel, toll_krw=toll, other_krw=other)


class OperatingCostTests(unittest.TestCase):
    def setUp(self):
        self.data = scenario_input()
        self.data["requests"] = self.data["requests"][:2]
        self.r, self.other = self.data["requests"]

    def first(self):
        return evaluate_add_ons(self.data)["candidates"][0]

    def assert_pending(self):
        result = evaluate_add_ons(self.data)
        self.assertEqual(result["ranked_request_ids"], ["1062"])
        row = result["candidates"][0]
        self.assertEqual(row["reason_codes"], ["REVIEW_REQUIRED"])
        self.assertFalse(row["eligible"])
        for name in ("rank", "additional_cost_krw", "additional_profit_krw", "operating_costs"):
            self.assertIsNone(row[name], name)

    def test_total_and_parts_explain_the_same_cost(self):
        for total, parts in [(5000, None), (None, costs()), (5000, costs())]:
            with self.subTest(total=total, parts=parts):
                self.r.update(additional_cost_krw=total, operating_costs=parts)
                before = deepcopy(self.data)
                row = self.first()
                self.assertEqual(row["additional_cost_krw"], 5000)
                self.assertEqual(row["additional_profit_krw"], 75_000)
                self.assertEqual(row["operating_costs"], parts)
                self.assertEqual(row["rank"], 1)
                self.assertEqual(self.data, before)

    def test_missing_item_never_falls_back_to_total_or_zero(self):
        for name in costs():
            for omit in (True, False):
                with self.subTest(name=name, omit=omit):
                    parts = costs()
                    if omit:
                        del parts[name]
                    else:
                        parts[name] = None
                    self.r["operating_costs"] = parts
                    self.assert_pending()

    def test_discrepancy_rejects_only_affected_candidate(self):
        self.r["operating_costs"] = costs()
        for total in [0, 4999, 5001]:
            with self.subTest(total=total):
                self.r["additional_cost_krw"] = total
                self.assert_pending()

    def test_integer_limits_zeros_and_loss(self):
        maximum = 2**63 - 1
        self.r.update(fare_krw=0, additional_cost_krw=None, operating_costs=costs(0, 0, 0))
        self.assertEqual(self.first()["additional_profit_krw"], 0)
        self.r["operating_costs"] = costs(maximum - 1, 1, 0)
        candidate = self.first()
        self.assertEqual(candidate["additional_profit_krw"], -maximum)
        self.assertEqual(candidate["rank"], 2)
        self.r["operating_costs"] = costs(maximum, 1, 0)
        self.assert_pending()

    def test_malformed_costs_never_become_numbers_or_extra_charges(self):
        for parts in [costs(-1), costs(toll=1.0), costs(other=True), costs("3000"), costs(2**63),
                      dict(costs(), shipper_fee_krw=0), dict(costs(), fare_item_krw=100)]:
            with self.subTest(parts=parts), self.assertRaisesRegex(ContractError, "INVALID_INPUT"):
                self.r["operating_costs"] = parts
                evaluate_add_ons(self.data)

    def test_details_also_require_source_and_a_non_future_timestamp(self):
        self.r.update(additional_cost_krw=None, operating_costs=costs())
        for key, value in [("cost_source", None), ("cost_calculated_at", None),
                           ("cost_calculated_at", "2026-12-28T22:00:00.000001Z")]:
            with self.subTest(key=key):
                old = self.r[key]
                self.r[key] = value
                self.assert_pending()
                self.r[key] = old
        self.r["cost_calculated_at"] = "2026-12-28T22:00:00Z"  # 평가 시각 07:00 KST
        self.assertEqual(self.first()["rank"], 1)

    def test_real_trip_does_not_use_demo_costs(self):
        trip = self.data["trip"]
        trip.update(data_mode="REAL", route_source="ROAD")
        self.data["rule_version"] = "confirmed-v1"
        for order in trip["orders"] + self.data["requests"]:
            order["data_mode"] = "REAL"
        self.other["cost_source"] = "ESTIMATE"
        self.r.update(additional_cost_krw=None, operating_costs=costs(), cost_source="  Demo_FIXED")
        self.assert_pending()
        self.r["cost_source"] = "ESTIMATE"
        self.assertEqual(self.first()["rank"], 1)

    def test_recheck_uses_current_costs_and_confirmed_order_drops_them(self):
        del self.r["additional_cost_krw"]
        self.r["operating_costs"] = costs()
        checked = self.first()
        self.r["operating_costs"]["toll_krw"] += 1
        latest = recheck_add_on(self.data, trip_id="T6", base_route_revision=3, request_id="1061", revision=1)
        self.assertEqual(checked["additional_profit_krw"], 75_000)
        self.assertEqual(latest["additional_profit_krw"], 74_999)
        self.assertEqual(latest["operating_costs"]["toll_krw"], 1501)
        updated = scenario_after(self.data)
        self.assertNotIn("operating_costs", updated["trip"]["orders"][-1])
        self.assertEqual(evaluate_add_ons(updated)["candidates"][0]["additional_profit_krw"], 57_000)


class ProfitRankingTests(unittest.TestCase):
    def setUp(self):
        self.data = scenario_input()
        self.trip = self.data["trip"]
        # 천안 → 대구만 적재. 서울 → 천안 80분과 대구 → 부산 90분은 빈 차다.
        self.trip["orders"] = self.trip["orders"][1:2]
        self.data["requests"] = self.data["requests"][:2]
        self.a, self.b = self.data["requests"]

    def test_profit_before_empty_travel_then_delay(self):
        self.a["unload_min"] -= 1
        for fare, first in [(77_999, "1061"), (78_000, "1062"), (78_001, "1062")]:
            with self.subTest(fare=fare):
                self.b["fare_krw"] = fare
                result = evaluate_add_ons(self.data)
                self.assertEqual(result["ranked_request_ids"][0], first)
                self.assertEqual([(r["empty_delta_min"], r["detour_min"]) for r in result["candidates"]],
                                 [(0, 29), (-90, 30)])
                self.data["requests"].reverse()
                self.assertEqual(evaluate_add_ons(self.data)["ranked_request_ids"], result["ranked_request_ids"])
                self.data["requests"].reverse()

    def test_empty_time_across_all_ten_routes_counts_only_unloaded_segments(self):
        hubs = [s["hub_id"] for s in self.trip["stops"]]
        self.a.update(selected_pickup_at=at("08:00"), preferred_at=at("08:00"), latest_at=at("16:00"))
        for start, end in combinations(range(5), 2):
            with self.subTest(start=start, end=end):
                self.a.update(origin_hub_id=hubs[start], destination_hub_id=hubs[end])
                row = evaluate_add_ons(self.data)["candidates"][0]
                self.assertTrue(row["eligible"], row["issues"])
                expected = -(80 if start == 0 else 0) - (90 if end == 4 else 0)
                self.assertEqual(row["empty_delta_min"], expected)

    def test_missing_drive_time_means_unknown_empty_delta(self):
        self.trip["segments"][-1]["segment_min"] = None
        result = evaluate_add_ons(self.data)
        self.assertEqual(result["ranked_request_ids"], [])
        for row in result["candidates"]:
            self.assertIn("ROUTE_UNAVAILABLE", row["reason_codes"])
            self.assertIsNone(row["empty_delta_min"])

    def test_more_profit_and_less_empty_travel_cannot_override_time_limits(self):
        self.b["fare_krw"] = 100_000
        # 1062는 15시 하차 완료, 다음 상차지에는 15시 15분에 도착한다.
        for target, field, reason in [(self.b, "delivery_deadline_at", "DELIVERY_DEADLINE"),
                                      (self.trip, "available_to", "TIME_WINDOW"),
                                      (self.trip, "next_pickup_at", "OVERLAP")]:
            before = target[field]
            if field == "next_pickup_at":
                self.trip["transfer_min"] = 15
            finish = datetime.fromisoformat(at("15:15" if field == "next_pickup_at" else "15:00"))
            for seconds in (-1, 0, 1):
                with self.subTest(field=field, seconds=seconds):
                    target[field] = (finish + timedelta(seconds=seconds)).isoformat()
                    row = evaluate_add_ons(self.data)["candidates"][1]
                    self.assertEqual(row["additional_profit_krw"], 97_000)
                    self.assertEqual(row["empty_delta_min"], -90)
                    self.assertEqual(row["rank"], None if seconds < 0 else 1)
                    self.assertEqual(row["reason_codes"], [reason] if seconds < 0 else [])
            target[field] = before
            self.trip["transfer_min"] = None
