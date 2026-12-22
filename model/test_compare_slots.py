"""시각 생성, 조건 검사, 일정 충돌과 화주 응답을 공유 자료 및 경계 입력으로 검증한다."""

from collections import Counter
from copy import deepcopy
from datetime import datetime
import unittest
from unittest.mock import Mock, patch

from model.demo_data import demo_inputs, expected_slots
from model.recommendation import ContractError, to_db_rows
from model.schedule import snapshot_lookup
from model.slot_examples import DEST, artifacts, build_reports, comparisons
from model.slots import compare_slots, shipper_preview


def at(hms):
    return f"2026-12-24T{hms}+09:00"


def reservation(start, end, driver="A", vehicle="other"):
    return dict(driver_id=driver, vehicle_id=vehicle, reserved_from=at(start), reserved_to=at(end))


class CompareTests(unittest.TestCase):
    def setUp(self):
        self.p, self.shifts = next((p, s) for p, s in demo_inputs() if p["request"]["request_id"] == "1042")
        self.r = self.p["request"]
        self.drivers = {s["driver_id"]: s for s in self.shifts}
        self.a = self.drivers["A"]

    def compare(self, *rows, trips=()):
        return compare_slots(self.p, snapshot_lookup(list(rows), [] if trips == () else trips))

    def test_generate_before_comparing_expected(self):
        # 원본 정답표를 읽기 전에 전체 시각과 후보를 먼저 계산한다.
        results = list(comparisons())
        expected = expected_slots()
        self.assertEqual(len(results), 3)
        self.assertEqual(len(expected), 7)
        counts, runs = Counter(), set()
        total, passes = 0, 0
        for request, comparison in results:
            for slot in comparison["slots"]:
                result = slot["result"]
                run, rows = to_db_rows(result)
                self.assertEqual(result["purpose"], "PREVIEW")
                self.assertEqual(run["revision"], request["revision"])
                self.assertNotIn(run["run_id"], runs)
                runs.add(run["run_id"])
                wanted = expected.pop((request["request_id"], run["pickup_at"]))
                self.assertEqual(len(rows), 8)
                self.assertEqual({r["driver_id"] for r in rows}, set(self.drivers))
                self.assertEqual(run["eligible_count"], len(wanted))
                self.assertCountEqual([r["driver_id"] for r in rows if r["eligible"]], wanted)
                for row in rows:
                    self.assertIs(row["eligible"], row["driver_id"] in wanted)
                    self.assertIs(row["model_score"] is None, not row["eligible"])
                total += len(rows)
                passes += len(wanted)
                counts.update(slot["excluded_counts"])
        self.assertEqual(expected, {})
        self.assertEqual((len(runs), total, passes), (7, 56, 4))
        self.assertEqual(counts, dict(ROUTE=39, TYPE=3, CAPACITY=4, TOO_EARLY=3, TOO_LATE=3))

    def test_preview_immutable_and_changes(self):
        copy = deepcopy((self.p, self.shifts))
        comparison = self.compare(*self.shifts)
        self.assertEqual((self.p, self.shifts), copy)
        self.assertEqual((comparison["selected_pickup_at"], comparison["revision"]), (at("10:00:00"), 1))
        start, middle, end = comparison["slots"]
        self.assertEqual([s["added_ids"] for s in comparison["slots"]], [[], ["A"], ["B"]])
        self.assertEqual(start["excluded_counts"], dict(ROUTE=3, TYPE=1, CAPACITY=1, TOO_EARLY=2, TOO_LATE=1))
        self.assertEqual(middle["result"]["candidates"][0]["remaining_min"], 40)
        self.assertEqual([(r["driver_id"], r["score"], r["remaining_min"])
                          for r in end["result"]["candidates"] if r["eligible"]],
                         [("B", 91.5, 150), ("A", 67.3, 10)])

    def test_shipper_fields_and_reason_scope(self):
        public = shipper_preview(self.compare(*self.shifts))
        self.assertEqual(set(public), {"request_id", "revision", "selected_pickup_at", "evaluated_at", "slots"})
        for row in public["slots"]:
            self.assertEqual(set(row), {"pickup_at", "expected_unload_at", "eligible_count", "reason_codes"})
        self.assertEqual([s["reason_codes"] for s in public["slots"]], [["TOO_EARLY"], [], []])
        self.assertEqual(shipper_preview(self.compare(self.drivers["F"]))["slots"][0]["reason_codes"], ["ROUTE"])
        self.assertEqual(shipper_preview(self.compare())["slots"][0]["reason_codes"], [])
        tied = shipper_preview(self.compare(self.drivers["C"], self.a))
        self.assertEqual(tied["slots"][0]["reason_codes"], ["TOO_EARLY"])
        internal = self.compare(self.drivers["C"], self.a)["slots"][0]
        self.assertEqual(internal["excluded_counts"], {"TOO_LATE": 1, "TOO_EARLY": 1})
        self.assertEqual(tied, shipper_preview(self.compare(self.a, self.drivers["C"])))

    def test_multiple_shifts_and_all_reasons(self):
        wrong = dict(self.a, availability_id="001", origin_hub_id="GN")
        small = dict(self.a, availability_id="002", vehicle_id="tiny", capacity_kg=200)
        parts = self.compare(wrong, small, self.a)["slots"]
        self.assertEqual(parts[0]["excluded_counts"], {"TOO_EARLY": 1})
        self.assertCountEqual(parts[0]["result"]["candidates"][0]["reason_codes"], ["ROUTE", "TOO_EARLY", "CAPACITY"])
        self.assertEqual(parts[1]["excluded_counts"], {})
        self.assertEqual(parts[1]["result"]["run"]["eligible_count"], 1)
        self.assertEqual(len(parts[1]["result"]["candidates"]), 1)
        self.assertEqual(parts, self.compare(self.a, small, wrong)["slots"])

    def test_replacement_without_count_change(self):
        self.a["available_to"] = at("14:30:00")
        slots = self.compare(self.a, self.drivers["B"])["slots"]
        self.assertEqual([s["result"]["run"]["eligible_count"] for s in slots], [0, 1, 1])
        self.assertEqual((slots[2]["added_ids"], slots[2]["lost_ids"]), (["B"], ["A"]))

    def test_grid_and_date_change(self):
        self.r["latest_at"] = at("10:50:00")
        self.assertEqual(len(self.compare()["slots"]), 2)
        self.r.update(preferred_at=at("23:45:00"), latest_at="2026-12-25T00:45:00+09:00",
                      selected_pickup_at="2026-12-24T15:15:00Z", revision=2)
        view = shipper_preview(self.compare())
        self.assertEqual([r["pickup_at"][11:16] for r in view["slots"]], ["23:45", "00:15", "00:45"])
        self.assertEqual(view["slots"][0]["expected_unload_at"], "2026-12-25T03:45:00+09:00")
        self.assertEqual(view["revision"], 2)
        self.assertEqual(datetime.fromisoformat(view["selected_pickup_at"]),
                         datetime.fromisoformat(view["slots"][1]["pickup_at"]))

    def test_reject_before_lookup(self):
        lookup = Mock()
        for values in [
            {"step_min": 0}, {"step_min": True}, {"latest_at": at("09:59:59")},
            {"preferred_at": "2026-12-24T10:00:00"}, {"selected_pickup_at": at("10:10:00")},
            {"drive_min": 2147483647},
        ]:
            with self.subTest(values=values), patch.dict(self.r, values), self.assertRaises(ContractError):
                compare_slots(self.p, lookup)
        with self.assertRaisesRegex(ContractError, "TOO_MANY_SLOTS"):
            compare_slots(self.p, lookup, max_slots=2)
        lookup.assert_not_called()

    def test_mixed_offsets_out_of_range(self):
        lookup = Mock()
        self.r.update(preferred_at="9999-12-31T23:00:00+09:00",
                      selected_pickup_at="9999-12-31T23:00:00+09:00",
                      latest_at="9999-12-31T16:00:00Z")
        with self.assertRaisesRegex(ContractError, "TIME_RANGE"):
            compare_slots(self.p, lookup)
        lookup.assert_not_called()

    def test_lookup_fresh_approach_and_overlap(self):
        calls = []

        def lookup(pickup, finish):
            calls.append((pickup.isoformat(), finish.isoformat()))
            return [dict(self.a, approach_min=11 if pickup.minute == 30 else 10,
                         has_overlap=pickup.hour == 11)]

        slots = compare_slots(self.p, lookup)["slots"]
        self.assertEqual(calls, [(at("10:00:00"), at("14:00:00")), (at("10:30:00"), at("14:30:00")),
                                 (at("11:00:00"), at("15:00:00"))])
        self.assertEqual([s["primary_by_driver"]["A"] for s in slots], ["TOO_EARLY", "TOO_EARLY", "OVERLAP"])

    def test_lookup_errors_are_not_empty(self):
        lookup = Mock(side_effect=[[], None, []])
        with self.assertRaisesRegex(ContractError, "LOOKUP_UNAVAILABLE"):
            compare_slots(self.p, lookup)
        self.assertEqual(lookup.call_count, 2)
        with self.assertRaises(TimeoutError):
            compare_slots(self.p, Mock(side_effect=TimeoutError))
        with self.assertRaises(ContractError):
            self.compare(dict(self.a, has_overlap=False))
        with self.assertRaises(ContractError):
            self.compare(self.a, trips=[reservation("11:00:00", "11:00:00")])

    def test_driver_or_vehicle_overlap_during_approach(self):
        for driver, vehicle in [("A", "other"), ("other", "v-A")]:
            with self.subTest(driver=driver):
                trip = reservation("09:00:00", "10:20:01", driver, vehicle)
                first, second, last = self.compare(self.a, trips=[trip])["slots"]
                self.assertEqual(second["excluded_counts"], {"OVERLAP": 1})
                self.assertEqual(last["added_ids"], ["A"])
                self.assertIn("TOO_EARLY", first["result"]["candidates"][0]["reason_codes"])

    def test_exact_boundaries_and_unrelated_trip(self):
        trips = [reservation("10:00:00", "10:20:00"), reservation("14:30:00", "16:00:00"),
                 reservation("09:00:00", "16:00:00", "other", "other")]
        slots = self.compare(self.a, trips=trips)["slots"]
        self.assertEqual(slots[1]["added_ids"], ["A"])
        self.assertEqual(slots[2]["lost_ids"], ["A"])
        trips[1]["reserved_from"] = at("14:29:59")
        self.assertEqual(self.compare(self.a, trips=trips)["slots"][1]["excluded_counts"], {"OVERLAP": 1})

    def test_unknown_and_gate_conditions(self):
        for edit, reason in [
            ({"approach_min": None}, "MISSING_DATA"), ({"accepting_calls": False}, "OFF_DUTY"),
            ({"deadhead_km": 30.001}, "DISTANCE_LIMIT"), ({"driver_state": "RESERVED"}, "MISSING_DATA"),
            ({"driver_state": "DRIVING", "current_unload_at": at("10:20:01")}, "TOO_EARLY"),
            ({"driver_state": "RESERVED", "next_pickup_at": at("14:49:59"), "transfer_min": 20}, "OVERLAP"),
        ]:
            with self.subTest(edit=edit):
                self.assertEqual(self.compare({**self.a, **edit})["slots"][1]["excluded_counts"], {reason: 1})
        self.assertEqual(self.compare(self.a, trips=None)["slots"][1]["excluded_counts"], {"MISSING_DATA": 1})
        self.a.update(driver_state="RESERVED", next_pickup_at=at("14:50:00"), transfer_min=20, deadhead_km=30)
        self.assertEqual(self.compare(self.a)["slots"][1]["added_ids"], ["A"])

    def test_current_time_and_delivery_deadline(self):
        self.p["evaluated_at"] = at("10:20:01")
        self.r["delivery_deadline_at"] = at("14:59:59")
        slots = self.compare(self.a)["slots"]
        self.assertEqual([s["primary_by_driver"]["A"] for s in slots], ["TOO_EARLY", "TOO_EARLY", "TOO_LATE"])
        self.r["delivery_deadline_at"] = at("15:00:00")
        self.assertEqual(self.compare(self.a)["slots"][2]["added_ids"], ["A"])

    def test_demo_files_reproducible(self):
        results = list(comparisons())
        for filename, data in artifacts(results, build_reports(results)).items():
            with self.subTest(filename=filename):
                self.assertEqual((DEST / filename).read_bytes(), data)
