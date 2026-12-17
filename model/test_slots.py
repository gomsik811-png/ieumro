"""단건 추천 함수의 7개 시각 회귀 시험."""

import unittest

from model.demo_data import make_cases


class SlotTests(unittest.TestCase):
    def test_shared_slots(self):
        from model.recommendation import recommend

        cases = list(make_cases())
        self.assertEqual(len(cases), 7)
        seen = set()
        for payload, expected in cases:
            key = payload["request"]["request_id"], payload["pickup_at"]
            with self.subTest(request_id=key[0], pickup_at=key[1]):
                self.assertNotIn(key, seen)
                seen.add(key)
                ids = [c["driver_id"] for c in payload["candidates"]]
                self.assertEqual(len(set(ids)), 8)
                result = recommend(payload)
                rows = result["candidates"]
                self.assertCountEqual([c["driver_id"] for c in rows], ids)
                self.assertEqual(result["run"]["eligible_count"], len(expected))
                self.assertEqual(sorted(c["driver_id"] for c in rows if c["eligible"]), expected)
                for row in rows:
                    passed = row["driver_id"] in expected
                    self.assertIs(row["eligible"], passed)
                    self.assertEqual(row["score"] is not None, passed)
