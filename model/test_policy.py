import unittest
from unittest.mock import patch

from model import policy


class ReplayTests(unittest.TestCase):
    def replay(self, rows, speed=1):
        candidates = [dict(driver_id=i, grade=g, action=a, delay=d)
                      for i, (g, a, d) in enumerate(rows)]
        with patch.object(policy, 'behavior', lambda c: (c['action'], c['delay'])):
            t, n, winner = policy.replay(candidates, speed)
        return t, n, winner['driver_id'] if winner else None

    def test_1042(self):
        self.assertEqual(self.replay([('A', 'silent', 0), ('B', 'accept', 20),
                                      ('C', 'accept', 8)]), (80, 2, 1))

    def test_early_rejections(self):
        self.assertEqual(self.replay([('A', 'reject', 20), ('B', 'silent', 0),
                                      ('C', 'accept', 7)]), (147, 3, 2))

    def test_previous_grade_still_open(self):
        self.assertEqual(self.replay([('A', 'accept', 65), ('B', 'accept', 30)]),
                         (65, 2, 0))

    def test_empty_grade_and_immediate(self):
        rows = [('A', 'silent', 0), ('C', 'accept', 12)]
        self.assertEqual(self.replay(rows), (72, 2, 1))
        self.assertEqual(self.replay(rows, 0), (12, 2, 1))

    def test_no_accept(self):
        self.assertEqual(self.replay([('B', 'reject', 15), ('C', 'silent', 0)]),
                         (None, 2, None))

    def test_simultaneous_accept(self):
        self.assertEqual(self.replay([('B', 'accept', 25), ('B', 'accept', 25)]),
                         (25, 2, 0))
