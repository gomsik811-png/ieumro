"""Check committed aggregate evidence without NumPy/pandas or private raw data."""
import csv
from pathlib import Path
import unittest
import xml.etree.ElementTree as ET

ROOT = Path(__file__).parent / "reports" / "fare-audit"


def rows(name):
    with (ROOT / (name + ".csv")).open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


class FareAuditTests(unittest.TestCase):
    def test_total_accounting_and_segment_metrics(self):
        total, = rows("overall")
        self.assertEqual(int(total["rows"]), 164989)
        self.assertEqual(int(total["supported"]), 77180)
        self.assertEqual(int(total["heldout_served"]), 77124)
        self.assertEqual(int(total["unsupported_vehicle"]), 87809)
        self.assertEqual(int(total["heldout_out_of_range"]), 56)
        self.assertEqual(int(total["full_model_served"]), 77180)
        self.assertAlmostEqual(float(total["mae_krw"]), 25354.8013, places=4)
        self.assertEqual(float(total["round_max_delta_krw"]), 50)
        self.assertLess(abs(float(total["rounded_mae_krw"])-float(total["mae_krw"])), 1)
        for scope in ("vehicle", "distance", "origin_province", "dest_province",
                      "route_provinces", "origin_district", "destination_district",
                      "vehicle_distance", "held_out_fold"):
            with self.subTest(scope=scope):
                segment = rows(scope)
                for field in ("rows", "supported", "heldout_served", "unsupported_vehicle",
                              "heldout_out_of_range", "full_model_out_of_range", "full_model_served"):
                    self.assertEqual(sum(int(s[field]) for s in segment), int(total[field]))
                for s in segment:
                    self.assertEqual(int(s["supported"])+int(s["unsupported_vehicle"]), int(s["rows"]))
                    self.assertEqual(int(s["heldout_served"])+int(s["heldout_out_of_range"]), int(s["supported"]))
                    if int(s["heldout_served"]):
                        self.assertGreaterEqual(float(s["mae_krw"]), 0)
                        self.assertTrue(0 <= float(s["within10_pct"]) <= 100)
                    else:
                        self.assertEqual(s["mae_krw"], "")

    def test_fold_isolation_and_direction_evidence(self):
        folds = rows("fold_isolation")
        self.assertEqual(len(folds), 15)
        self.assertEqual(sum(int(f["test_rows"]) for f in folds), 164989)
        for f in folds:
            for field in ("regions_overlap", "round_trip_groups_overlap", "directed_routes_overlap"):
                self.assertEqual(int(f[field]), 0)
        direction, = rows("direction")
        self.assertEqual(int(direction["pair_groups"]), 38534)
        self.assertEqual(int(direction["direction_fare_different_pairs"]), 34573)
        self.assertLessEqual(int(direction["same_distance_changed_price_pairs"]),
                             int(direction["same_distance_pairs"]))
        self.assertEqual(ET.parse(ROOT/"segments.svg").getroot().tag, "{http://www.w3.org/2000/svg}svg")
