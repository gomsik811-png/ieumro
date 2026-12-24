"""#31 합의안의 경계와 기존 추천/혼적 계약 보존 검증."""
from copy import deepcopy
from decimal import Decimal
import unittest

from model.io_examples import scenario_1042
from model.loading_fit import dimension_limits, fit_reasons
from model.recommendation import ContractError, recommend, recommend_loading_preview, to_db_rows


class LoadingFitTests(unittest.TestCase):
    def test_decimal_boundary_and_manual_volume(self):
        for value, expected in [("7.9999", []), ("8.0000", []), ("8.0001", ["CAPACITY"])]:
            with self.subTest(value=value):
                self.assertEqual(fit_reasons(value, 10, [(None, None, None)],
                                             utilization=Decimal("0.8"), rotate_floor=True), expected)

    def test_dimension_missing_and_exceeds_separate_from_volume(self):
        self.assertEqual(fit_reasons(2, 10, [(4, 1, 1)], (5, 2, None),
                                     utilization=.8, rotate_floor=True), ["MISSING_DATA"])
        self.assertEqual(fit_reasons(2, 10, [(4, 3, 1)], (5, 2, 2),
                                     utilization=.8, rotate_floor=True), ["CARGO_DIMENSIONS"])
        self.assertEqual(fit_reasons(2, None, [(None, None, None)],
                                     utilization=.8, rotate_floor=True), ["MISSING_DATA"])

    def test_axis_rotation_and_matching_door_orientation(self):
        self.assertEqual(dimension_limits((1, 4, 1), (4, 2, 2)), (False, True))
        self.assertEqual(dimension_limits((1, 4, 1), (4, 2, 2), rotate_floor=True), (False, False))
        self.assertEqual(dimension_limits((1, 4, 1), (4, 2, 2),
                                          door=(.9, 2), rotate_floor=True), (False, True))
        self.assertEqual(dimension_limits((1, 1, 3), (4, 2, 2),
                                          rotate_floor=True), (False, True))

    def test_first_dispatch_entry_point_is_preview_only(self):
        payload = scenario_1042()
        payload["purpose"] = "PREVIEW"
        payload["request"]["volume_m3"] = 8.0001
        bays = {}
        for candidate in payload["candidates"]:
            candidate["capacity_volume_m3"] = 10
            bays[candidate["vehicle_id"]] = (5, 2, 2)
        bays["v-B"] = (5, 1, 2)
        old = deepcopy(payload)
        self.assertTrue(next(row for row in recommend(payload)["candidates"]
                             if row["driver_id"] == "B")["eligible"])
        result = recommend_loading_preview(payload, items_m=[(3, 1.2, 1)], bays_m=bays,
                                           utilization=.8, rotate_floor=True)
        self.assertEqual(payload, old)
        self.assertEqual(result["run"]["eligible_count"], 0)
        b = next(row for row in result["candidates"] if row["driver_id"] == "B")
        self.assertEqual(b["reason_codes"], ["CAPACITY", "CARGO_DIMENSIONS"])
        self.assertEqual(b["feature_snapshot"]["by_availability"]["av-B"], b["reason_codes"])
        with self.assertRaisesRegex(ContractError, "LOADING_REVIEW_ONLY"):
            to_db_rows(result)
        payload["purpose"] = "SELECTED"
        with self.assertRaisesRegex(ContractError, "LOADING_REVIEW_ONLY"):
            recommend_loading_preview(payload, items_m=[], bays_m=bays, utilization=.8, rotate_floor=True)

    def test_invalid_bounds(self):
        for invalid in [0, -1, 1.001, "NaN", "Infinity", None]:
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                fit_reasons(1, 10, [], utilization=invalid, rotate_floor=True)
