"""저장소 루트에서 python -m unittest model.test_scoring -v 로 실행한다."""

import json
import unittest
from pathlib import Path

if __package__:
    from . import scoring
else:
    import scoring


BASE = dict(driver_id="B", state="EMPTY", distance_km=9, slack_min=150,
            weight_kg=800, capacity_kg=1000, preference=True)


class ScoringTests(unittest.TestCase):
    def test_reference_cases(self):
        # 설계 9장. 번호, 상태, 거리, 여유, 중량, 한도, 선호, 기대 점수와 등급
        cases = [
            ("T1", "EMPTY", 9, 150, 800, 1000, True, 91.5, "A"),
            ("T2", "EMPTY", 4, 10, 800, 1000, False, 67.3, "B"),
            ("T3", "DRIVING", 26, 45, 800, 1000, None, 29.8, "C"),
            ("T4", "EMPTY", 4, 40, 800, 1000, False, 72.3, "A"),
            ("T5", "EMPTY", 6, 60, 2000, 3000, True, 83.3, "A"),
            ("T6", "EMPTY", 12, 45, 500, 1000, None, 70.0, "A"),
            ("T7", "EMPTY", 12.06, 45, 500, 1000, None, 70.0, "A"),
            ("T8", "EMPTY", 12.12, 45, 500, 1000, None, 69.9, "B"),
            ("T9", "DRIVING", 12, 45, 500, 1000, None, 40.0, "B"),
            ("T10", "DRIVING", 12.12, 45, 500, 1000, None, 39.9, "C"),
            ("T11", "EMPTY", 30, 0, 1000, 1000, False, 45.0, "B"),
            ("T12", "CONSOLIDATION", 45, 60, 1000, 1000, None, 40.0, "B"),
            ("T13", "RESERVED", 9, 150, 800, 1000, True, 76.5, "A"),
        ]
        for case, state, km, slack, kg, cap, preference, score, grade in cases:
            with self.subTest(case=case):
                row = scoring.score_candidate(case, state, km, slack, kg, cap, preference)
                self.assertTrue(row["eligible"])
                self.assertEqual((row["score"], row["grade"]), (score, grade))

    def test_round_before_grading(self):
        # 39.95는 올리고 그보다 조금 작은 값은 C로 둔다.
        for distance, expected in [("12.06", (40.0, "B")), ("12.06001", (39.9, "C"))]:
            row = scoring.score_candidate("D", "DRIVING", distance, 45, 500, 1000, None)
            self.assertEqual((row["score"], row["grade"]), expected)

    def test_missing_and_invalid_fields(self):
        for key in BASE.keys() - {"preference"}:
            with self.subTest(missing=key):
                data = BASE.copy()
                del data[key]
                row = scoring.score_candidate(**data)
                self.assertFalse(row["eligible"])
                self.assertEqual(row["reason_codes"], ["MISSING_DATA"])
                self.assertIsNone(row["score"])
                self.assertIsNone(row["grade"])
        for change in [dict(distance_km=None), dict(distance_km=-1), dict(slack_min="NaN"),
                       dict(weight_kg=0), dict(capacity_kg=0), dict(state="UNKNOWN"),
                       dict(preference="false")]:
            with self.subTest(change=change):
                row = scoring.score_candidate(**{**BASE, **change})
                self.assertEqual(row["reason_codes"], ["MISSING_DATA"])

    def test_limits(self):
        for state in ("EMPTY", "RESERVED", "DRIVING"):
            row = scoring.score_candidate(**dict(BASE, state=state, distance_km=30.1))
            self.assertEqual(row["reason_codes"], ["DISTANCE_LIMIT"])
        row = scoring.score_candidate(**dict(BASE, slack_min=-1))
        self.assertEqual(row["reason_codes"], ["TOO_LATE"])
        row = scoring.score_candidate(**dict(BASE, weight_kg=1001))
        self.assertEqual(row["reason_codes"], ["CAPACITY"])
        row = scoring.score_candidate(**dict(BASE, state="CONSOLIDATION", weight_kg=1001))
        self.assertEqual(row["reason_codes"], ["SEGMENT_CAPACITY"])

    def test_reasons_use_ratio_threshold_and_tie_order(self):
        row = scoring.score_candidate("D", "DRIVING", 9, 84, 700, 1000, False)
        self.assertEqual(row["recommend_reasons"], ["상차지 9km", "운송 후 여유 84분"])
        row = scoring.score_candidate("D", "DRIVING", 9.01, 83, 699, 1000, False)
        self.assertEqual(row["recommend_reasons"], [])

    def test_ties_use_distance_then_driver_id(self):
        # 세 명 모두 81.5점. 거리가 짧은 B, C 중 ID가 앞선 B가 1위다.
        rows = scoring.rank_candidates([
            dict(BASE, driver_id="A", distance_km=21),
            dict(BASE, driver_id="C", preference=False),
            dict(BASE, driver_id="B", preference=False),
            dict(BASE, driver_id="D", slack_min=-1),
        ])
        self.assertEqual([(r["driver_id"], r["rank"]) for r in rows],
                         [("B", 1), ("C", 2), ("A", 3), ("D", None)])

    def test_select_one_route_per_driver(self):
        reserved = dict(BASE, state="RESERVED")
        for km, expected in [(3, "RESERVED"), (2, "CONSOLIDATION"), (4, "RESERVED")]:
            with self.subTest(distance=km):
                combined = dict(BASE, state="CONSOLIDATION", distance_km=km)
                rows = scoring.rank_candidates([combined, reserved])
                self.assertEqual([r["driver_state"] for r in rows], [expected])

    def test_fixture_1042(self):
        path = Path(__file__).parent / "fixtures" / "1042.json"
        example = json.loads(path.read_text(encoding="utf-8"))
        results = scoring.rank_candidates(example["candidates"])
        self.assertEqual(results, example["expected"])
        schedule = scoring.opening_offsets(r["grade"] for r in results)
        self.assertEqual(schedule, example["opening_offsets"])
        event = example["first_acceptance"]
        visible = [r["driver_id"] for r in results
                   if not scoring.offer_block_reason(event["elapsed_sec"], schedule[r["grade"]])]
        self.assertEqual(visible, event["visible_driver_ids"])
        self.assertIn(event["driver_id"], visible)


class OpeningTests(unittest.TestCase):
    def test_empty_grades_take_no_time(self):
        for grades, expected in [
            ("AABC", {"A": 0, "B": 60, "C": 180}),
            ("AC", {"A": 0, "C": 60}),
            ("BC", {"B": 0, "C": 120}),
            ("C", {"C": 0}),
            ("", {}),
        ]:
            with self.subTest(grades=grades):
                self.assertEqual(scoring.opening_offsets(grades), expected)

    def test_all_visible_drivers_rejected(self):
        schedule = scoring.opening_offsets("ABC")
        advanced = scoring.advance_after_rejections(schedule, 20)
        self.assertEqual(advanced, {"A": 0, "B": 20, "C": 140})
        self.assertEqual(scoring.advance_after_rejections(advanced, 40),
                         {"A": 0, "B": 20, "C": 40})
        self.assertEqual(schedule, {"A": 0, "B": 60, "C": 180})

    def test_open_and_expiry_boundaries(self):
        self.assertEqual(scoring.offer_block_reason(59, 60), "NOT_OPEN")
        self.assertIsNone(scoring.offer_block_reason(60, 60))
        self.assertIsNone(scoring.offer_block_reason(180, 0))
        self.assertIsNone(scoring.offer_block_reason(599, 180))
        self.assertEqual(scoring.offer_block_reason(600, 180), "EXPIRED")


if __name__ == "__main__":
    unittest.main()
