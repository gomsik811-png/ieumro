"""최초 배차에서 직접·추천이 공유하는 적재 검사와 외부 입력의 경계."""

from copy import deepcopy
from decimal import Decimal
from itertools import product
import unittest
from unittest.mock import patch

from model.initial_load import load_reasons
from model.io_examples import scenario_1042
from model.recommendation import ContractError, recommend
from model.slots import primary_reason


class InitialLoadTests(unittest.TestCase):
    def setUp(self):
        self.batch = scenario_1042()
        self.request = self.batch["request"]
        self.request.update(volume_m3=4.8, cargo_sizes_m=[[1, 2.5, 1]])
        self.a = self.batch["candidates"][0]
        self.a.update(capacity_volume_m3=6, cargo_bay_m=[2.5, 1.5, 1.6])
        self.batch["candidates"] = [self.a]

    def result(self):
        return recommend(self.batch)["candidates"][0]

    def test_rotation_matches_long_short_side_oracle(self):
        # 직접 비교하는 구현과 달리, 가로·세로를 정렬한 결과를 정답으로 사용한다.
        for x, y, h in product([1.499, 1.5, 1.501, 2.499, 2.5, 2.501], repeat=3):
            self.request["cargo_sizes_m"] = [[x, y, h]]
            with self.subTest(x=x, y=y, height=h):
                fits = min(x, y) <= 1.5 and max(x, y) <= 2.5 and h <= 1.6
                self.assertEqual(self.result()["reason_codes"], [] if fits else ["CARGO_DIMENSIONS"])

    def test_each_item_and_bay_orientation(self):
        self.a["cargo_bay_m"] = [1.5, 2.5, 1.6]
        self.request["cargo_sizes_m"] = [[2.5, 1, 0.5], [1, 2.5, 0.5], [1, 1, 1.6]]
        saved = deepcopy(self.batch)
        self.assertTrue(self.result()["eligible"])
        self.assertEqual(self.batch, saved)
        self.request["cargo_sizes_m"][1][1] = 2.501
        self.assertEqual(self.result()["reason_codes"], ["CARGO_DIMENSIONS"])
        self.request["cargo_sizes_m"].reverse()
        self.assertEqual(self.result()["reason_codes"], ["CARGO_DIMENSIONS"])

    def test_decimal_comparison_does_not_round_available_space_up(self):
        # 6.0001 × 0.8 = 4.80008. 올림한 4.8001을 적재하면 안 된다.
        self.a["capacity_volume_m3"] = 6.0001
        for v, allowed in [(4.7999, True), (4.8, True), (4.8001, False)]:
            self.request["volume_m3"] = v
            self.assertEqual(self.result()["eligible"], allowed)
        # 0.7 × 0.8은 이진 부동소수점으로 0.56보다 작아진다.
        self.request.update(volume_m3=0.56, cargo_sizes_m=[])
        self.a["capacity_volume_m3"] = 0.7
        self.assertTrue(self.result()["eligible"])
        self.a["volume_fill_rate"] = 0.75
        self.assertEqual(self.result()["reason_codes"], ["CAPACITY"])

    def test_legacy_and_missing_inputs(self):
        self.a.update(cargo_bay_m=None, capacity_volume_m3=None, has_overlap=None)
        self.assertEqual(self.result()["reason_codes"], ["MISSING_DATA"])
        self.a.update(has_overlap=False, capacity_volume_m3=6)
        self.request["volume_m3"] = None
        self.assertEqual(self.result()["reason_codes"], ["MISSING_DATA"])
        del self.request["cargo_sizes_m"], self.a["cargo_bay_m"]
        self.assertTrue(self.result()["eligible"])
        self.request["volume_m3"] = 4.8
        self.assertTrue(self.result()["eligible"])

    def test_combined_failure_no_rank_even_when_scorer_unavailable(self):
        self.request.update(weight_kg=1001, volume_m3=4.8001, cargo_sizes_m=[[1, 1, 1.601]])
        self.a.update(has_overlap=True, deadhead_km=30.001)
        with patch("model.scoring.score_candidate", side_effect=RuntimeError) as scorer:
            row = self.result()
            scorer.assert_not_called()
        self.assertEqual(row["reason_codes"], ["CAPACITY", "CARGO_DIMENSIONS", "DISTANCE_LIMIT", "OVERLAP"])
        self.assertEqual(primary_reason(row), "CAPACITY")
        self.assertIsNone(row["rank"])
        self.assertIsNone(row["grade"])

    def test_one_driver_two_vehicles_only_matching_shift_survives(self):
        second = dict(self.a, availability_id="av-second", vehicle_id="v-second", approach_min=11)
        self.batch["candidates"].append(second)
        self.a["cargo_bay_m"] = [2.499, 1.5, 1.6]
        result = self.result()
        self.assertEqual(result["vehicle_id"], "v-second")
        self.assertEqual(result["feature_snapshot"]["by_availability"]["av-A"], ["CARGO_DIMENSIONS"])
        second["vehicle_id"] = self.a["vehicle_id"]
        with self.assertRaises(ContractError):
            self.result()

    def test_invalid_sizes_never_reach_ranking(self):
        for value in ([], [1, 1], [1, 1, 1, 1], [1, 1, None], [1, "1", 1], [True, 1, 1],
                      [0, 1, 1], [1, 1, -1], [1, 1, 0.0001], [float("inf"), 1, 1],
                      [1, 1, float("nan")], [1, 1, 100000]):
            for target, key, raw in ((self.a, "cargo_bay_m", value), (self.request, "cargo_sizes_m", [value])):
                original = target[key]
                with self.subTest(field=key, size=value), self.assertRaises(ContractError):
                    target[key] = raw
                    self.result()
                target[key] = original

    def test_server_rate_validation_and_overweight_without_volume(self):
        for rate in (0, -1, 1.01, True, "0.8", float("nan")):
            with self.subTest(rate=rate), self.assertRaises(ContractError):
                self.a["volume_fill_rate"] = rate
                self.result()
        args = dict(weight_kg=1001, capacity_kg=1000, volume_m3=None, capacity_volume_m3=None,
                    cargo_sizes_m=[], cargo_bay_m=None)
        self.assertEqual(load_reasons(**args, fill_rate=Decimal("0.8")), ["CAPACITY"])
        with self.assertRaises(ValueError):
            load_reasons(**args, fill_rate=Decimal("1.0001"))
