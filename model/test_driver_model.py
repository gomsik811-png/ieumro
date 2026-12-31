"""python -m unittest model.test_driver_model -v"""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

if __package__:
    from . import driver_model as dm
else:
    import driver_model as dm

BASE = dict(distance_km=4, fee_per_km=1200, slack_min=10, load_ratio=.8, preference=False)


def predict(**changes):
    return dm.predict_driver(**{**BASE, **changes})


class DriverModelTests(unittest.TestCase):
    def invalid(self, code, **kwargs):
        with self.assertRaises(dm.DriverModelError) as error:
            predict(**kwargs)
        self.assertEqual(error.exception.code, code)

    def test_1042_same_inputs_after_reload(self):
        self.assertEqual(predict(), 16.7902)
        dm._load.cache_clear()
        self.assertEqual(predict(), 16.7902)
        self.assertEqual(predict(distance_km=9, slack_min=150, preference=True), 51.4619)

    def test_missing_any_input_abstains_instead_of_assuming_false(self):
        for name in BASE:
            with self.subTest(name=name):
                self.invalid("MISSING_FEATURE", **{name: None})

    def test_numbers_reject_wrong_types_and_non_finite_values(self):
        for name in BASE:
            for bad in ["1", [], float("nan"), float("-inf"), float("inf"), 10**500,
                        1 if name == "preference" else True]:
                with self.subTest(name=name, bad=bad):
                    self.invalid("OUT_OF_DOMAIN", **{name: bad})
        self.invalid("OUT_OF_DOMAIN", slack_min=1.5)

    def test_inclusive_training_envelope_and_just_outside(self):
        cases = (
            ("distance_km", 0.999, 1, 30, 30.001),
            ("fee_per_km", 899.999, 900, 2200, 2200.001),
            ("slack_min", -1, 0, 240, 241),
            ("load_ratio", .33333, 1 / 3, 1, 1.00001),
        )
        for name, below, lower, upper, above in cases:
            with self.subTest(name=name):
                for v in (lower, upper):
                    self.assertTrue(0 < predict(**{name: v}) < 100)
                for v in (below, above):
                    self.invalid("OUT_OF_DOMAIN", **{name: v})

    def test_slack_and_load_boundary_and_ties(self):
        self.assertEqual(predict(slack_min=0), predict(slack_min=44))
        self.assertLess(predict(slack_min=44), predict(slack_min=45))
        self.assertEqual(predict(slack_min=45), predict(slack_min=240))
        self.assertEqual(predict(load_ratio=.849999), predict(load_ratio=.85))
        self.assertGreater(predict(load_ratio=.85), predict(load_ratio=.850001))

    def test_distance_fare_preference_direction(self):
        self.assertGreater(predict(distance_km=1), predict(distance_km=30))
        self.assertLess(predict(fee_per_km=900), predict(fee_per_km=2200))
        self.assertGreater(predict(preference=True), predict(preference=False))

    def test_missing_broken_or_oversized_artifact(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(dm, "ARTIFACT", Path(tmp) / "bad"):
            self.invalid("MODEL_UNAVAILABLE")
            for data in (b"{", b"[]", b"\xff", b"null", b"x" * 4097,
                         b'{"model": {"weights": []}, "sha256": "wrong"}'):
                dm.ARTIFACT.write_bytes(data)
                self.invalid("MODEL_UNAVAILABLE")

    def test_artifact_checks_version_checksum_feature_order_and_monotonicity(self):
        original = json.loads(dm.ARTIFACT.read_bytes())
        with tempfile.TemporaryDirectory() as tmp, patch.object(dm, "ARTIFACT", Path(tmp) / "bad"):
            for change in (dict(version="other"), dict(features=list(reversed(dm.FEATURES))),
                           dict(synthetic=False), dict(weights=[0] * 5), dict(weights=[-1]),
                           dict(load_cut=2), dict(slack_cut=0), dict(intercept=False),
                           dict(weights=[1, .001, -1, -1, 1]), dict(weights=[-1, 1, -1, -1, 1])):
                model = {**original["model"], **change}
                dm.ARTIFACT.write_text(json.dumps(dict(model=model, sha256=dm._digest(model))))
                self.invalid("MODEL_UNAVAILABLE")
            original["model"]["intercept"] += 0.01
            dm.ARTIFACT.write_text(json.dumps(original))
            self.invalid("MODEL_UNAVAILABLE")
