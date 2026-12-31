import unittest

from model.publication_evidence import Outcome, Response, ordering, replay, with_regional_grades


class PublicationTests(unittest.TestCase):
    def run_rows(self, rows, speed=1, ttl=600):
        data = [{"driver_id": str(i), "grade": grade} for i, (grade, _, _) in enumerate(rows)]
        replies = {str(i): Response(action, delay) for i, (_, action, delay) in enumerate(rows)}
        expected = replay(data, replies, speed, ttl)
        self.assertEqual(expected, replay(data[::-1], replies, speed, ttl))
        return expected

    def test_same_grade_simultaneous(self):
        self.assertEqual(self.run_rows([("A", "accept", 20), ("A", "accept", 5), ("B", "accept", 1)]),
                         Outcome("1", 5, frozenset({"0", "1"})))

    def test_tie_is_not_rank_based(self):
        self.assertEqual(self.run_rows([("A", "accept", 15), ("A", "accept", 15)]),
                         Outcome("0", 15, frozenset({"0", "1"})))

    def test_all_reject_advance(self):
        self.assertEqual(self.run_rows([("A", "reject", 20), ("B", "silent", 0), ("C", "accept", 7)]),
                         Outcome("2", 147, frozenset({"0", "1", "2"})))

    def test_earlier_grade_still_pending(self):
        self.assertEqual(self.run_rows([("A", "accept", 65), ("B", "accept", 30)]),
                         Outcome("0", 65, frozenset({"0", "1"})))

    def test_empty_grade_and_immediate(self):
        rows = [("A", "silent", 0), ("C", "accept", 12)]
        self.assertEqual(self.run_rows(rows), Outcome("1", 72, frozenset({"0", "1"})))
        self.assertEqual(self.run_rows(rows, speed=0), Outcome("1", 12, frozenset({"0", "1"})))

    def test_expiry_is_exclusive_and_future_grade_unseen(self):
        self.assertEqual(self.run_rows([("A", "silent", 0), ("B", "accept", 30), ("C", "accept", 5)], ttl=90),
                         Outcome(None, None, frozenset({"0", "1"})))
        self.assertEqual(self.run_rows([("A", "silent", 0), ("B", "accept", 5)], ttl=60),
                         Outcome(None, None, frozenset({"0"})))

    def test_release_same_second_as_response(self):
        self.assertEqual(self.run_rows([("A", "accept", 60), ("B", "accept", 20)]),
                         Outcome("0", 60, frozenset({"0", "1"})))

    def test_no_candidate_and_only_silent(self):
        self.assertEqual(self.run_rows([]), Outcome(None, None, frozenset()))
        self.assertEqual(self.run_rows([("B", "silent", 10)]), Outcome(None, None, frozenset({"0"})))

    def test_invalid_inputs(self):
        with self.assertRaises(ValueError):
            replay([{"driver_id": "1", "grade": "A"}], {})
        with self.assertRaises(ValueError):
            replay([], {}, ttl=0)
        with self.assertRaises(ValueError):
            replay([{"driver_id": "1", "grade": "A"}] * 2, {"1": Response("accept", 5)})

    def test_all_candidate_orderings_keep_set_and_grade(self):
        original = [
            dict(seed="20261214", request_id="2000", driver_id=str(i), state="EMPTY",
                 distance_km=str(km), fee_per_km="1200", slack_min="120",
                 weight_kg="800", capacity_kg="1000", preference=pref, accepted="1",
                 score=str(score), grade=grade, p_logistic=".55", p_random_forest=".5", p_lightgbm=".4")
            for i, km, pref, score, grade in ((1, 12, "True", 91, "A"), (2, 4, "False", 90, "A"),
                                             (3, 1, "True", 65, "B"))
        ]
        for regional in (False, True):
            rows = with_regional_grades(original) if regional else original
            for method in ("score", "distance", "logistic", "random_forest", "lightgbm", "service_model"):
                ordered = ordering(rows, method, regional=regional)
                self.assertEqual({(r["driver_id"], r["grade"]) for r in ordered},
                                 {(r["driver_id"], r["grade"]) for r in rows})
                self.assertEqual([r["grade"] for r in ordered], sorted(r["grade"] for r in rows))
