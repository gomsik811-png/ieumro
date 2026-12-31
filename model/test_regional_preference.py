"""#43 선호 지역 두 곳의 명시적 입력만 score-v1.2로 검증한다."""
import json
import unittest
from copy import deepcopy
from unittest.mock import patch

from model import scoring
from model.io_examples import DEST, scenario_1042
from model.recommendation import ContractError, recommend, to_db_rows
from model.schedule import snapshot_lookup
from model.slots import compare_slots, shipper_preview


def regional_1042():
    payload = scenario_1042()
    for candidate in payload["candidates"]:
        candidate["prefers_origin"] = None if candidate["prefers_destination"] is None else False
    return payload


class RegionalScoringTests(unittest.TestCase):
    def test_preference_points_and_reasons(self):
        # 다른 항목 비율은 70% 미만으로 고정해 선호가 추천 이유에 나오는 조건을 확인한다.
        for origin, destination, points, reasons in (
            (True, True, 10, ["선호 상·하차지"]),
            (True, False, 7.5, ["선호 상차지"]),
            (False, True, 7.5, ["선호 하차지"]),
            (False, False, 0, []),
            (None, None, 5, []),
        ):
            with self.subTest(origin=origin, destination=destination):
                row = scoring.score_candidate("G", "DRIVING", 30, 0, 500, 1000,
                                              destination, prefers_origin=origin)
                self.assertEqual(row["model_version"], "score-v1.2")
                self.assertEqual(row["score_parts"]["preference"], points)
                self.assertEqual(row["score"], 12.5 + points)
                self.assertEqual(row["recommend_reasons"], reasons)

    def test_half_point_rounding_before_grading(self):
        for state, boundary, above, below in (("EMPTY", 70, "A", "B"), ("DRIVING", 40, "B", "C")):
            for distance, score, grade in ((15.06, boundary, above), (15.061, boundary - 0.1, below)):
                with self.subTest(state=state, distance=distance):
                    row = scoring.score_candidate("A", state, distance, 45, 500, 1000,
                                                  False, prefers_origin=True)
                    self.assertEqual((row["score"], row["grade"]), (score, grade))

    def test_low_level_scorer_never_coerces_invalid_pairs_or_ranks_mixed_versions(self):
        one = dict(driver_id="A", state="EMPTY", distance_km=0, slack_min=120,
                   weight_kg=500, capacity_kg=1000, preference=True)
        for wrong in (None, 0, 1, "false"):
            with self.subTest(wrong=wrong):
                row = scoring.score_candidate(**one, prefers_origin=wrong)
                self.assertEqual(row["reason_codes"], ["INVALID_INPUT"])
                self.assertIsNone(row["score"])
        with self.assertRaisesRegex(ValueError, "INVALID_INPUT"):
            scoring.rank_candidates([one, dict(one, driver_id="B", prefers_origin=True)])


class RegionalRecommendationTests(unittest.TestCase):
    def test_no_origin_keeps_original_input_and_output(self):
        payload = json.loads((DEST / "1042.input.json").read_text(encoding="utf-8"))
        old = json.loads((DEST / "1042.output.json").read_text(encoding="utf-8"))
        actual = recommend(payload)
        self.assertEqual(actual, old)
        self.assertTrue(all("prefers_origin" not in row for row in to_db_rows(actual)[1]))
        for filename, definition in (("input", "Availability"), ("output", "Candidate")):
            schema = json.loads((DEST / f"{filename}.schema.json").read_text(encoding="utf-8"))
            candidate = schema["$defs"][definition]
            self.assertIn("prefers_origin", candidate["properties"])
            self.assertNotIn("prefers_origin", candidate["required"])
            self.assertIn("prefers_destination", candidate["required"])

    def test_regional_scores_keep_eligibility_and_retain_null_on_unconfigured_driver(self):
        payload = regional_1042()
        before = deepcopy(payload)
        result = recommend(payload)
        self.assertEqual(payload, before)
        run, rows = to_db_rows(result)
        self.assertEqual((run["model_version"], run["eligible_count"]), ("score-v1.2", 3))
        self.assertEqual([(r["driver_id"], r["model_score"], r["grade"]) for r in rows if r["eligible"]],
                         [("B", 89.0, "A"), ("A", 67.3, "B"), ("H", 29.8, "C")])
        self.assertEqual([(r["prefers_origin"], r["prefers_destination"]) for r in rows[:3]],
                         [(False, True), (False, False), (None, None)])
        self.assertTrue(all("prefers_origin" not in r["feature_snapshot"] for r in rows))
        self.assertTrue(all(len(r["recommend_reasons"]) <= 2 for r in rows))
        payload["candidates"].reverse()
        self.assertEqual(recommend(payload), result)

    def test_invalid_pairs_rejected_even_for_ineligible_candidates(self):
        payload = regional_1042()
        excluded = payload["candidates"][4]  # 적재 한도 초과
        for origin, destination in ((None, True), (False, None), (None, False), (True, None),
                                    ("false", True), (1, True), (True, 0), ([], False), ({}, False)):
            with self.subTest(origin=origin, destination=destination):
                excluded.update(prefers_origin=origin, prefers_destination=destination)
                with self.assertRaises(ContractError) as exc:
                    recommend(payload)
                self.assertEqual(exc.exception.code, "INVALID_INPUT")

    def test_mixed_versions_and_conflicting_shifts_rejected_before_scoring(self):
        for i in (0, 4, 5):
            payload = regional_1042()
            del payload["candidates"][i]["prefers_origin"]
            with self.subTest(i=i), self.assertRaises(ContractError) as exc:
                recommend(payload)
            self.assertEqual(exc.exception.code, "INVALID_INPUT")
        payload = regional_1042()
        a = payload["candidates"][0]
        payload["candidates"].append(dict(a, availability_id="a2", prefers_origin=True))
        with self.assertRaises(ContractError) as exc:
            recommend(payload)
        self.assertEqual(exc.exception.code, "INVALID_INPUT")

    def test_highest_preference_never_overrides_mandatory_filters(self):
        payload = regional_1042()
        b = payload["candidates"][1]
        b.update(prefers_origin=True, prefers_destination=True)
        for change, reason in (
            ({"deadhead_km": 30.001}, "DISTANCE_LIMIT"),
            ({"origin_hub_id": "OTHER"}, "ROUTE"),
            ({"approach_min": 21}, "TOO_EARLY"),
            ({"capacity_kg": 799}, "CAPACITY"),
            ({"vehicle_type": "DRY"}, "TYPE"),
            ({"available_to": "2026-12-24T14:59:59+09:00"}, "TOO_LATE"),
            ({"accepting_calls": False}, "OFF_DUTY"),
            ({"has_overlap": True}, "OVERLAP"),
        ):
            with self.subTest(reason=reason):
                payload["candidates"] = [{**b, **change}]
                result = recommend(payload)
                self.assertEqual(result["run"]["model_version"], "score-v1.2")
                self.assertEqual(result["run"]["eligible_count"], 0)
                row = result["candidates"][0]
                self.assertEqual(row["reason_codes"], [reason])
                self.assertIsNone(row["score"])
                self.assertIsNone(row["rank"])
                self.assertEqual(row["recommend_reasons"], [])

    def test_arithmetic_failure_does_not_leave_partial_scores(self):
        with patch.object(scoring, "score_candidate", side_effect=ArithmeticError):
            result = recommend(regional_1042())
        self.assertEqual(result["run"]["policy"], "DISTANCE")
        self.assertIsNone(result["run"]["model_version"])
        self.assertEqual([r["driver_id"] for r in result["candidates"] if r["eligible"]], ["A", "B", "H"])
        self.assertTrue(all("prefers_origin" in r and r["score"] is None for r in result["candidates"]))

    def test_schedule_and_preview_preserve_omission_and_explicit_null(self):
        def preview(payload):
            shifts = payload.pop("candidates")
            for shift in shifts:
                del shift["has_overlap"]
            payload["preview_id"] = payload.pop("run_id")
            del payload["pickup_at"], payload["purpose"]
            return compare_slots(payload, snapshot_lookup(shifts, []))

        old = preview(scenario_1042())
        new = preview(regional_1042())
        self.assertEqual(shipper_preview(old), shipper_preview(new))
        for result, version in ((old, "score-v1.1"), (new, "score-v1.2")):
            for slot in result["slots"]:
                self.assertEqual(slot["result"]["run"]["model_version"], version)
                h = next(r for r in slot["result"]["candidates"] if r["driver_id"] == "H")
                self.assertEqual("prefers_origin" in h, version == "score-v1.2")
                self.assertIsNone(h.get("prefers_origin"))

    def test_declared_policy_handles_no_candidates_and_rejects_conflict(self):
        payload = regional_1042()
        payload["score_version"] = "score-v1.2"
        payload["candidates"] = []
        self.assertEqual(recommend(payload)["run"]["model_version"], "score-v1.2")
        payload["candidates"] = scenario_1042()["candidates"]
        with self.assertRaises(ContractError):
            recommend(payload)

    def test_unchosen_and_missing_region_are_distinct_in_snapshot(self):
        payload = regional_1042()
        for source in ("UNREGISTERED", "MISSING_REGION"):
            copy = deepcopy(payload)
            h = copy["candidates"][-1]
            h.update(preference_source=source)
            actual = next(c for c in recommend(copy)["candidates"] if c["driver_id"] == "H")
            self.assertEqual(actual["score_parts"]["preference"], 5)
            self.assertEqual(actual["feature_snapshot"]["preference_source"], source)
        for bad in ("REGISTERED_REGIONS", "UNKNOWN"):
            with self.subTest(bad=bad), self.assertRaises(ContractError):
                copy = deepcopy(payload)
                copy["candidates"][-1].update(preference_source=bad)
                recommend(copy)
