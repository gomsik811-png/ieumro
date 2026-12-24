"""운행 하나에 요청 하나를 넣은 결과. 고정 정답, 경계값, 조합 비교를 별도로 확인한다."""

from copy import deepcopy
from itertools import combinations, product
import json
import unittest

from model.consolidation import evaluate_add_ons, evaluate_add_ons_loading_preview, recheck_add_on
from model.consolidation_examples import OUT, at, scenario, scenario_after, scenario_input
from model.recommendation import ContractError


def resize(r, **changes):
    r.update(changes)
    r["items"][0].update(changes)


def row(data):
    return evaluate_add_ons(data)["candidates"][0]


def weights(d):
    return [s["loaded_weight_kg"] for s in d]


class ConsolidationTests(unittest.TestCase):
    def setUp(self):
        self.data = scenario_input()
        self.trip = self.data["trip"]
        self.r = self.data["requests"][0]
        self.data["requests"] = [self.r]

    def assert_excluded(self, reason):
        result = row(self.data)
        self.assertFalse(result["eligible"])
        self.assertIsNone(result["rank"])
        self.assertIn(reason, result["reason_codes"], result["issues"])
        return result

    def test_scenario6_expected_results(self):
        output = evaluate_add_ons(scenario_input())
        self.assertEqual(output["ranked_request_ids"], ["1061", "1062"])
        self.assertEqual(output["policy"], "ADDITIONAL_PROFIT")
        self.assertEqual(output["match_mode"], "ADD_ON")
        self.assertEqual(weights(output["baseline"]["segments"]), [2000, 3000, 4500, 3500])
        self.assertEqual(output["baseline"]["stops"][-1]["planned_departure_at"], at("15:20"))
        rows = output["candidates"]
        self.assertEqual([(r["request_id"], r["rank"], r["additional_profit_krw"], r["reason_codes"])
                          for r in rows], [
            ("1061", 1, 75000, []), ("1062", 2, 57000, []), ("1063", None, 77000, ["SEGMENT_CAPACITY"]),
            ("1064", None, 45000, ["REVERSE_DIRECTION"]), ("1065", None, 37000, ["CARGO_INCOMPATIBLE"])])
        self.assertEqual(weights(rows[0]["proposed_segments"]), [2000, 3500, 5000, 3500])
        self.assertEqual(weights(rows[1]["proposed_segments"]), [2000, 3000, 4500, 4500])
        self.assertEqual(weights(rows[2]["proposed_segments"]), [2000, 3501, 5001, 3500])
        self.assertEqual(rows[2]["issues"][0]["excess_kg"], 1)
        self.assertEqual(rows[2]["issues"][0]["segment_seq"], 3)
        self.assertEqual(rows[3]["proposed_stops"], [])
        self.assertIsNone(rows[3]["detour_min"])
        self.assertIs(rows[4]["cargo_compatible"], False)
        self.assertEqual([r["delivery_slack_min"] for r in rows[:2]], [10, 25])
        self.assertEqual([r["detour_min"] for r in rows[:2]], [30, 30])
        self.assertEqual(rows[0]["remaining_capacity_kg"], 500)
        self.assertEqual(rows[0]["remaining_volume_m3"], 7.5)
        self.assertEqual(rows[1]["remaining_capacity_kg"], 1500)
        self.assertAlmostEqual(rows[0]["load_factor_gain"], (75 + 150) * 500 / (425 * 5000), places=6)
        self.assertIsNone(rows[0]["route_overlap_ratio"])

    def test_recompute_same_trip_without_double_count(self):
        p = scenario_input()
        first = row(p)
        updated = scenario_after(p)
        after = evaluate_add_ons(updated)
        self.assertEqual(after["baseline"]["segments"], first["proposed_segments"])
        self.assertEqual(after["baseline"]["stops"], first["proposed_stops"])
        self.assertEqual(after["baseline"]["stops"][-1]["planned_departure_at"], at("15:50"))
        self.assertEqual(after["base_route_revision"], 4)
        self.assertEqual(after["ranked_request_ids"], [])
        self.assertEqual([c["request_id"] for c in after["candidates"]], ["1062", "1063", "1064", "1065"])
        second = after["candidates"][0]
        self.assertEqual(second["delivery_slack_min"], -5)
        self.assertEqual([(a["request_id"], a["finished_at"]) for a in second["proposed_stops"][-1]["actions"]],
                         [("1051", at("15:50")), ("1053", at("16:05")), ("1062", at("16:20"))])
        self.assertEqual([(i["request_id"], i["slack_min"]) for i in second["issues"]
                          if i["code"] == "DELIVERY_DEADLINE"], [("1053", -5)])
        self.assertEqual(p, scenario_input())

    def test_recheck_requires_latest_state(self):
        key = dict(trip_id="T6", base_route_revision=3, request_id="1061", revision=1)
        for field, value, code in [("trip_id", "T7", "STALE_ROUTE"), ("base_route_revision", 2, "STALE_ROUTE"),
                                   ("request_id", "1060", "STALE_REQUEST"), ("revision", True, "STALE_REQUEST")]:
            with self.subTest(field=field), self.assertRaises(ContractError) as error:
                recheck_add_on(self.data, **{**key, field: value})
            self.assertEqual(error.exception.code, code)
        self.trip["capacity_kg"] -= 1
        self.assertFalse(recheck_add_on(self.data, **key)["eligible"])

    def test_order_independent_and_empty(self):
        data = scenario_input()
        original = deepcopy(data)
        a = evaluate_add_ons(data)
        self.assertEqual(data, original)
        data["requests"].reverse()
        b = evaluate_add_ons(data)
        self.assertEqual(a["ranked_request_ids"], b["ranked_request_ids"])
        self.assertEqual(a["candidates"], b["candidates"][::-1])
        data["requests"].clear()
        self.assertEqual(evaluate_add_ons(data)["candidates"], [])

    def test_profit_then_time_then_request_id(self):
        a = self.r
        b = dict(deepcopy(a), request_id="1062", fare_krw=120000, additional_cost_krw=55000)
        self.data["requests"] = [b, a]
        self.assertEqual(evaluate_add_ons(self.data)["ranked_request_ids"], ["1061", "1062"])
        b.update(additional_cost_krw=45000, unload_min=14)
        self.assertEqual(evaluate_add_ons(self.data)["ranked_request_ids"], ["1062", "1061"])
        b["unload_min"] = 15
        self.assertEqual(evaluate_add_ons(self.data)["ranked_request_ids"], ["1061", "1062"])
        a.update(fare_krw=0, additional_cost_krw=0)
        b.update(fare_krw=0, additional_cost_krw=10)
        self.assertEqual(evaluate_add_ons(self.data)["ranked_request_ids"], ["1061", "1062"])

    def test_unverified_cost_is_not_free(self):
        for key, value in [("cost_source", None), ("additional_cost_krw", None),
                           ("cost_calculated_at", None), ("cost_calculated_at", at("07:01")), ("fare_krw", None)]:
            with self.subTest(key=key, value=value):
                previous = self.r[key]
                self.r[key] = value
                self.assertIsNone(self.assert_excluded("REVIEW_REQUIRED")["additional_profit_krw"])
                self.r[key] = previous

    def test_route_variants_and_every_capacity_boundary(self):
        # 계산기와 독립인 폐구간/개구간 수식. 5개 방문지의 모든 정방향 조합 × 한도 전·정확·초과.
        names = ["서울", "천안", "대전", "대구", "부산"]
        base = [2000, 3000, 4500, 3500]
        self.r.update(preferred_at=at("08:00"), selected_pickup_at=at("08:00"), latest_at=at("16:00"))
        for a, b in combinations(range(len(names)), 2):
            free = 5000 - max(base[a:b])
            kind = {(True, True): "SAME_ROUTE", (True, False): "SAME_ORIGIN",
                    (False, True): "SAME_DESTINATION", (False, False): "ON_ROUTE"}[a == 0, b == 4]
            self.r.update(origin_hub_id=names[a], destination_hub_id=names[b])
            for kg in (free - 1, free, free + 1):
                with self.subTest(origin=a, destination=b, kg=kg):
                    resize(self.r, weight_kg=kg)
                    c = row(self.data)
                    self.assertEqual(c["match_type"], kind)
                    self.assertEqual(c["remaining_capacity_kg"], free)
                    self.assertEqual(weights(c["proposed_segments"]),
                                     [w + (kg if a <= n < b else 0) for n, w in enumerate(base)])
                    self.assertIs(c["eligible"], kg <= free, c["issues"])

    def test_time_grid_against_40_minute_budget(self):
        # 부산 마감 16:00 - 기본 완료 15:20 = 40분. 추가 작업 0~45분의 2,116쌍을 전수 대조.
        for load, unload in product(range(46), repeat=2):
            self.r.update(load_min=load, unload_min=unload)
            c = row(self.data)
            self.assertIs(c["eligible"], load + unload <= 40, (load, unload, c["issues"]))
            self.assertEqual(c["detour_min"], load + unload)

    def test_wait_until_selected_time_and_preserve_break(self):
        self.r["selected_pickup_at"] = at("09:55")
        c = row(self.data)
        self.assertEqual(c["detour_min"], 35)
        self.assertEqual(c["proposed_stops"][1]["actions"][1]["started_at"], at("09:55"))
        self.trip["stops"][1]["planned_departure_at"] = at("10:10")
        self.assertEqual(row(self.data)["detour_min"], 15)

    def test_unload_before_load_on_shared_stop(self):
        self.r.update(origin_hub_id="대구", destination_hub_id="부산", latest_at=at("13:20"))
        resize(self.r, weight_kg=1500)
        c = row(self.data)
        self.assertTrue(c["eligible"])
        self.assertEqual([a["action_type"] for a in c["proposed_stops"][3]["actions"]], ["DROPOFF", "PICKUP"])
        self.assertEqual(weights(c["proposed_segments"]), [2000, 3000, 4500, 5000])

    def test_unavailable_or_ambiguous_route(self):
        for origin in ("대구", "청주"):
            self.r["origin_hub_id"] = origin
            c = self.assert_excluded("ROUTE_UNAVAILABLE")
            self.assertIsNone(c["match_type"])
            self.assertEqual(c["proposed_segments"], [])
        self.r["origin_hub_id"] = "천안"
        self.trip["stops"].append({"hub_id": "천안"})
        self.trip["segments"].append({"segment_min": 10, "segment_km": 5})
        self.trip["orders"][1]["pickup_stop_seq"] = 2
        self.assert_excluded("ROUTE_UNAVAILABLE")
        self.r["pickup_stop_seq"] = 2
        self.assertTrue(row(self.data)["eligible"])
        self.r["pickup_stop_seq"] = 6
        self.assert_excluded("REVERSE_DIRECTION")

    def test_missing_segment_data(self):
        self.trip["segments"][1]["segment_km"] = None
        self.assertIsNone(self.assert_excluded("REVIEW_REQUIRED")["load_factor_gain"])
        self.trip["segments"][1]["segment_min"] = None
        self.assertEqual(self.assert_excluded("ROUTE_UNAVAILABLE")["proposed_stops"], [])

    def test_time_windows_for_both_new_and_existing_orders(self):
        self.r["latest_at"] = at("09:50")
        self.assertTrue(row(self.data)["eligible"])
        self.r["latest_at"] = at("09:49").replace(":00+", ":59+")
        self.assert_excluded("TIME_WINDOW")
        self.r["latest_at"] = at("10:00")
        self.trip["orders"][2]["latest_at"] = at("11:04")
        issue = self.assert_excluded("TIME_WINDOW")["issues"][0]
        self.assertEqual(issue["request_id"], "1053")

    def test_delivery_deadline_includes_service_and_seconds(self):
        self.r["delivery_deadline_at"] = at("13:50")
        self.assertTrue(row(self.data)["eligible"])
        self.r["delivery_deadline_at"] = at("13:49").replace(":00+", ":59+")
        issue = self.assert_excluded("DELIVERY_DEADLINE")["issues"][0]
        self.assertEqual((issue["request_id"], issue["slack_min"]), ("1061", -1))
        self.assertEqual(row(self.data)["delivery_slack_min"], 10)

    def test_database_departure_guard(self):
        self.trip["orders"][0]["delivery_deadline_at"] = at("15:35")
        c = self.assert_excluded("REVIEW_REQUIRED")
        self.assertEqual(c["delivery_slack_min"], 0)
        self.assertEqual(c["issues"][0]["field"], "planned_departure_at")
        self.assertNotIn("DELIVERY_DEADLINE", c["reason_codes"])

    def test_shift_and_next_trip_boundary(self):
        self.trip.update(available_to=at("15:50"), next_pickup_at=at("16:00"), transfer_min=10)
        self.assertTrue(row(self.data)["eligible"])
        self.trip["transfer_min"] = None
        self.assert_excluded("REVIEW_REQUIRED")
        self.trip["transfer_min"] = 11
        self.assert_excluded("OVERLAP")
        self.trip.update(available_to=at("15:49"), transfer_min=10)
        self.assert_excluded("TIME_WINDOW")

    def test_volume_down_to_one_tenth_litre(self):
        self.trip["capacity_volume_m3"] = 25
        for value in [2.4999, 2.5, 2.5001]:
            with self.subTest(volume=value):
                resize(self.r, volume_m3=value)
                c = row(self.data)
                self.assertIs(c["eligible"], value <= 2.5)
                self.assertEqual(c["remaining_volume_m3"], 2.5)
                if value > 2.5:
                    self.assertEqual(c["reason_codes"], ["SEGMENT_VOLUME"])
                    self.assertEqual(c["issues"][0]["excess_m3"], 0.0001)

    def test_overlap_of_cargo_categories_excludes_shared_endpoint(self):
        self.r.update(origin_hub_id="대구", destination_hub_id="부산", latest_at=at("14:00"))
        self.trip["orders"][1]["items"][0]["cargo_category"] = "X"
        self.r["items"][0]["cargo_category"] = "Y"
        for a, b, decision in [("X", "식품", "ALLOW"), ("식품", "Y", "ALLOW"), ("X", "Y", "DENY")]:
            self.data["rules"].append(dict(cargo_category_a=a, cargo_category_b=b, decision=decision))
        self.assertTrue(row(self.data)["eligible"])
        self.r["origin_hub_id"] = "대전"
        c = self.assert_excluded("CARGO_INCOMPATIBLE")
        self.assertEqual(c["issues"][0]["request_ids"], ["1052", "1061"])

    def test_every_item_and_unknown_rule(self):
        self.r["items"] = [dict(self.r["items"][0], weight_kg=250, volume_m3=1.25, cargo_category=cat)
                           for cat in ["식품", "화학제품"]]
        self.assert_excluded("CARGO_INCOMPATIBLE")
        self.data["rules"][1]["decision"] = "REVIEW"
        self.assertIsNone(self.assert_excluded("REVIEW_REQUIRED")["cargo_compatible"])
        self.data["rules"].pop()
        self.assertIsNone(self.assert_excluded("REVIEW_REQUIRED")["cargo_compatible"])
        self.r["items"][1]["cargo_category"] = None
        self.assert_excluded("REVIEW_REQUIRED")
        self.r["items"].clear()
        self.assert_excluded("REVIEW_REQUIRED")

    def test_missing_input_stays_unknown(self):
        for obj, key in [
            (self.data, "rule_version"), (self.trip, "capacity_volume_m3"), (self.trip, "door_width_m"),
            (self.trip, "cargo_bay_length_m"), (self.trip, "has_overlap"), (self.r, "volume_m3"),
            (self.r, "delivery_deadline_at"), (self.trip["orders"][0], "delivery_deadline_at"),
            (self.trip["orders"][0], "volume_m3"), (self.r["items"][0], "length_m"),
            (self.r["items"][0], "volume_m3"), (self.r["items"][0], "cargo_category"),
        ]:
            with self.subTest(key=key):
                old = obj[key]
                obj[key] = None
                c = self.assert_excluded("REVIEW_REQUIRED")
                if obj is self.trip["orders"][0] and key == "volume_m3":
                    self.assertIsNone(c["remaining_volume_m3"])
                    self.assertIsNone(c["proposed_segments"][2]["loaded_volume_m3"])
                obj[key] = old

    def test_missing_optional_fields_do_not_hide_other_candidates(self):
        data = scenario_input()
        del data["requests"][0]["delivery_deadline_at"]
        del data["requests"][0]["cost_source"]
        del data["requests"][0]["items"][0]["height_m"]
        c = evaluate_add_ons(data)
        self.assertEqual(c["ranked_request_ids"], ["1062"])
        self.assertEqual(c["candidates"][0]["reason_codes"], ["REVIEW_REQUIRED"])
        self.assertIsNone(c["candidates"][0]["additional_profit_krw"])
        del data["trip"]["door_height_m"]
        self.assertEqual(evaluate_add_ons(data)["ranked_request_ids"], [])

    def test_overnight_and_timezone_equivalence(self):
        from datetime import datetime, timedelta, timezone

        def shift(values):
            for field, value in values.items():
                if (field.endswith("_at") or field in {"available_from", "available_to"}) and value is not None:
                    instant = datetime.fromisoformat(value) + timedelta(hours=12)
                    if field == "delivery_deadline_at":
                        instant = instant.astimezone(timezone.utc)
                    values[field] = instant.isoformat()

        for values in [self.data, self.trip, self.r] + self.trip["orders"]:
            shift(values)
        c = row(self.data)
        self.assertTrue(c["eligible"])
        self.assertEqual(c["proposed_stops"][-1]["planned_departure_at"], "2026-12-30T03:50:00+09:00")
        self.assertEqual(c["delivery_slack_min"], 10)

    def test_vehicle_dimensions_door_and_cold(self):
        item = self.r["items"][0]
        item.update(length_m=7, width_m=2.2, height_m=2.1)
        self.assertTrue(row(self.data)["eligible"])
        for dimension in ("length_m", "width_m", "height_m"):
            old = item[dimension]
            item[dimension] = round(old + .001, 3)
            self.assert_excluded("CARGO_DIMENSIONS")
            item[dimension] = old
        self.r["required_type"] = "COLD"
        self.assert_excluded("VEHICLE_TYPE")
        self.trip["vehicle_type"] = "COLD"
        for order in self.trip["orders"]:
            order["required_type"] = "COLD"
        item.update(min_temp_c=0, max_temp_c=5)
        self.assertIsNone(self.assert_excluded("REVIEW_REQUIRED")["cargo_compatible"])
        self.trip["temperature_c"] = 5
        self.assertTrue(row(self.data)["eligible"])
        self.trip["temperature_c"] = 5.01
        self.assert_excluded("CARGO_INCOMPATIBLE")
        self.trip["temperature_c"] = 0
        item["mixing_restriction"] = "별도 확인"
        self.assertIsNone(self.assert_excluded("REVIEW_REQUIRED")["cargo_compatible"])

    def test_review_rotation_does_not_change_current_consolidation_policy(self):
        self.r["items"][0].update(length_m=1.2, width_m=4, height_m=1.2)
        self.assert_excluded("CARGO_DIMENSIONS")
        review = evaluate_add_ons_loading_preview(self.data, rotate_floor=True)
        self.assertTrue(review["review_only"])
        self.assertTrue(review["candidates"][0]["eligible"])
        self.trip["door_width_m"] = 1.199
        review = evaluate_add_ons_loading_preview(self.data, rotate_floor=True)
        self.assertIn("CARGO_DIMENSIONS", review["candidates"][0]["reason_codes"])
        self.assert_excluded("CARGO_DIMENSIONS")

    def test_consent_and_multiple_reasons(self):
        del self.r["allow_consolidation"]
        self.assert_excluded("CONSOLIDATION_NOT_ALLOWED")
        self.r["allow_consolidation"] = True
        self.trip["orders"][0]["allow_consolidation"] = False
        self.r.update(additional_cost_krw=None, required_type="COLD")
        resize(self.r, weight_kg=501)
        c = self.assert_excluded("CONSOLIDATION_NOT_ALLOWED")
        self.assertCountEqual(c["reason_codes"], ["CONSOLIDATION_NOT_ALLOWED", "VEHICLE_TYPE",
                                                  "SEGMENT_CAPACITY", "REVIEW_REQUIRED"])

    def test_only_open_unstarted_current_approved(self):
        conditions = [
            (self.trip, "status", "IN_TRANSIT", "TRIP_STARTED"),
            (self.trip, "status", "COMPLETED", "TRIP_STARTED"),
            (self.trip, "has_loaded_event", True, "TRIP_STARTED"),
            (self.trip, "accepting_calls", False, "OFF_DUTY"),
            (self.trip, "approval_status", "SUSPENDED", "OFF_DUTY"),
            (self.trip, "has_overlap", True, "OVERLAP"),
            (self.data, "evaluated_at", at("08:01"), "TRIP_STARTED"),
            (self.trip["orders"][0], "current_revision", 2, "STALE_ROUTE"),
            (self.trip["orders"][0], "status", "LOADED", "STALE_ROUTE"),
            (self.r, "current_revision", 2, "STALE_REQUEST"),
            (self.r, "status", "OFFERING", "ALREADY_OFFERING"),
        ]
        for status in ["ASSIGNED", "IN_TRANSIT", "LOADED", "CANCELLED", "ON_HOLD", "COMPLETED"]:
            conditions.append((self.r, "status", status, "STALE_REQUEST"))
        for obj, key, value, reason in conditions:
            with self.subTest(key=key, value=value):
                previous = obj[key]
                obj[key] = value
                self.assert_excluded(reason)
                obj[key] = previous

    def test_demonstration_data_never_mixed_with_live(self):
        self.r["data_mode"] = "REAL"
        with self.assertRaises(ContractError):
            evaluate_add_ons(self.data)
        self.trip.update(data_mode="REAL", route_source="Demo_Fixed")
        for order in self.trip["orders"]:
            order["data_mode"] = "REAL"
        with self.assertRaises(ContractError):
            evaluate_add_ons(self.data)
        self.trip["route_source"] = "ROAD"
        with self.assertRaises(ContractError):
            evaluate_add_ons(self.data)
        self.data["rule_version"] = "confirmed-v1"
        self.r["cost_source"] = " Demo_Fixed"
        self.assertIsNone(self.assert_excluded("REVIEW_REQUIRED")["additional_profit_krw"])
        self.r["cost_source"] = "ESTIMATE"
        self.assertTrue(row(self.data)["eligible"])

    def test_bad_structural_data_stops_batch_without_echo(self):
        invalid = [
            (self.r, "request_id", "1051"), (self.r, "weight_kg", True), (self.r, "volume_m3", 1.12345),
            (self.r, "weight_kg", 501), (self.r, "volume_m3", 2.3), (self.r, "fare_krw", -1),
            (self.r, "required_type", "private-value"), (self.r, "additional_cost_krw", -1),
            (self.r, "load_min", -1), (self.r, "revision", 0), (self.r, "selected_pickup_at", at("13:00")),
            (self.data, "evaluated_at", "2026-12-29T07:00:00"), (self.data, "rules", self.data["rules"] * 2),
            (self.trip, "segments", []), (self.trip, "capacity_kg", 0), (self.trip, "orders", []),
            (self.r["items"][0], "quantity", 0), (self.trip["segments"][0], "segment_min", -1),
        ]
        for obj, key, value in invalid:
            with self.subTest(key=key):
                old = obj[key]
                obj[key] = value
                with self.assertRaises(ContractError) as errors:
                    evaluate_add_ons(self.data)
                self.assertEqual(errors.exception.code, "INVALID_INPUT")
                self.assertNotIn("private-value", json.dumps(errors.exception.as_dict()))
                obj[key] = old

    def test_bad_base_route_and_extreme_numeric_values(self):
        self.trip["orders"][1]["destination_hub_id"] = "천안"
        with self.assertRaisesRegex(ContractError, "INVALID_BASE_ROUTE"):
            evaluate_add_ons(self.data)
        self.trip["orders"][1]["destination_hub_id"] = "대구"
        self.trip.update(capacity_kg=4000, capacity_volume_m3=22)
        c = self.assert_excluded("SEGMENT_CAPACITY")
        self.assertIsNone(c["remaining_capacity_kg"])
        self.assertIsNone(c["remaining_volume_m3"])
        self.assertLess(c["proposed_segments"][2]["remaining_capacity_kg"], 0)
        resize(self.r, weight_kg=1_000_000)
        self.assertIsNone(self.assert_excluded("SEGMENT_CAPACITY")["load_factor_gain"])
        for order in self.trip["orders"]:
            order["delivery_deadline_at"] = "9999-01-01T00:00:00+00:00"
        with self.assertRaisesRegex(ContractError, "TIME_RANGE"):
            evaluate_add_ons(self.data)

    def test_fixture_matches_fresh_calculation(self):
        from model.consolidation_view import render

        current = scenario()
        self.assertEqual(json.loads((OUT / "scenario6.json").read_text(encoding="utf-8")), current)
        self.assertEqual((OUT / "혼적검사.html").read_text(encoding="utf-8"), render(current))
