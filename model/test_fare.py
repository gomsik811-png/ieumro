"""Runtime checks require only Python and the committed aggregate artifacts."""
import csv
from decimal import Decimal
import json
import math
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from model import fare


def quote(distance=220.3, vehicle="DRY", body="CARGO", ton="T1"):
    return fare.quote_fare(road_km=distance, vehicle_type=vehicle, body_type=body, tonnage_class=ton)


def sealed(record):
    payload = dict(record)
    payload.pop("sha256", None)
    payload["sha256"] = fare._digest(payload)
    return json.dumps(payload).encode()


class FareTests(unittest.TestCase):
    def assert_blocked(self, result, reason):
        self.assertEqual(result["status"], reason)
        self.assertIsNone(result["estimate_krw"])
        self.assertIsNone(result["mae_krw"])
        self.assertEqual(result["sample_count"], 0)
        self.assertTrue(result["message"])
        json.dumps(result, allow_nan=False)

    def test_market_reference_not_contract(self):
        result = quote()
        self.assertEqual((result["status"], result["vehicle_label"]), ("OK", "1톤 카고"))
        self.assertEqual((result["estimate_krw"], result["mae_krw"], result["sample_count"]),
                         (192486, 16603, 5520))
        self.assertEqual(result["price_month"], "2026-11")
        self.assertEqual(result["model_version"], "fare-v1")
        self.assertIn("시장 예상 운임", result["message"])
        self.assertEqual(result, quote(Decimal("220.300")))

    def test_cold_not_frozen(self):
        result = quote(260, "COLD", "BOX")
        self.assertEqual((result["vehicle_label"], result["estimate_krw"]), ("1톤 냉장탑", 324518))
        self.assertNotEqual(result["estimate_krw"], quote(260, "DRY", "BOX")["estimate_krw"])

    def test_every_app_pair(self):
        supported = fare.supported_vehicles()
        self.assertEqual(len(supported), 14)
        for kind in ("DRY", "COLD"):
            for body in ("CARGO", "TARP", "BOX", "WING", "TRAILER"):
                for ton in ("T0_5", "T1", "T1_4", "T2_5", "T3_5", "T5", "T11"):
                    with self.subTest(kind=kind, body=body, ton=ton):
                        result = quote(220, kind, body, ton)
                        if ((kind == "DRY" and body in {"CARGO", "WING"} and ton != "T0_5")
                                or (body == "BOX" and ton == "T1")):
                            self.assertEqual(result["status"], "OK")
                            self.assertIn(dict(vehicle_type=kind, body_type=body, tonnage_class=ton,
                                               vehicle_label=result["vehicle_label"]), supported)
                        else:
                            self.assert_blocked(result, "UNSUPPORTED_VEHICLE")

    def test_unsupported_never_falls_back_to_a_larger_truck(self):
        for body, ton in [(None, "T1"), ("WING", None), ("CARGO", "T14"),
                          ("CARGO", "T5_PLUS"), ("CARGO", "1톤"), ("", "")]:
            with self.subTest(body=body, ton=ton):
                self.assert_blocked(quote(body=body, ton=ton), "UNSUPPORTED_VEHICLE")
        self.assert_blocked(quote(body=[]), "INVALID_INPUT")

    def test_route_failure_has_priority(self):
        self.assert_blocked(quote(None, body=None, ton=None), "ROUTE_PENDING")

    def test_bad_distances(self):
        for distance in [True, False, -1, 0, "220", [], {}, math.inf, -math.inf, math.nan,
                         Decimal("sNaN"), Decimal("Infinity"), 10**400]:
            with self.subTest(distance=distance):
                self.assert_blocked(quote(distance), "INVALID_INPUT")

    def test_vehicle_specific_domain_boundaries(self):
        for distance in [7.749, 507.467, Decimal("7.749"), Decimal("507.467")]:
            self.assertEqual(quote(distance)["status"], "OK")
        for distance in [7.748, 507.468, Decimal("7.748999999999999999"), Decimal("507.46700000000001")]:
            self.assert_blocked(quote(distance), "OUT_OF_RANGE")
        self.assertEqual(quote(502.248, ton="T11")["status"], "OK")
        self.assert_blocked(quote(502.249, ton="T11"), "OUT_OF_RANGE")

    def test_monotone_and_positive(self):
        for row in fare.supported_vehicles():
            values = [quote(km, row["vehicle_type"], row["body_type"], row["tonnage_class"])["estimate_krw"]
                      for km in [8, 20, 55, 120, 260, 420, 500]]
            self.assertTrue(all(type(x) is int and x > 0 for x in values))
            self.assertEqual(values, sorted(values))

    def test_failure_and_recovery_without_stale_quote(self):
        raw = fare.ARTIFACT.read_bytes()
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "fare.json"
            with patch.object(fare, "ARTIFACT", path):
                self.assert_blocked(quote(), "MODEL_UNAVAILABLE")
                path.write_bytes(raw)
                self.assertEqual(quote()["status"], "OK")
                for invalid in (b"", b"\xff", b"[]", b"{", b'{"x":1,"x":1}', b" " * 65537,
                                raw.replace(b"16603", b"16604")):
                    path.write_bytes(invalid)
                    self.assert_blocked(quote(), "MODEL_UNAVAILABLE")
                path.write_bytes(raw)
                self.assertEqual(quote()["status"], "OK")

    def test_schema_and_value_validation(self):
        raw = fare.ARTIFACT.read_bytes()
        for key, value in [("km", [2, 2]), ("km", [2, 999]), ("km", [True, 7]),
                           ("krw", [100, 0]), ("krw", [200, 150]), ("mae", -1),
                           ("count", True), ("krw", [1]), ("unknown", "bad")]:
            with self.subTest(key=key, value=value):
                data = json.loads(raw)
                data["vehicles"]["1톤 카고"][key] = value
                with self.assertRaises(ValueError):
                    fare._parse(sealed(data))
        for key, value in [("version", "v0"), ("month", "2027-01"), ("vehicles", {})]:
            data = json.loads(raw)
            data[key] = value
            with self.assertRaises(ValueError):
                fare._parse(sealed(data))

    def test_report_matches_deployed_errors(self):
        report = Path(__file__).parent / "reports" / "fare-validation.csv"
        with report.open(encoding="utf8", newline="") as stream:
            rows = {row["scope"]: row for row in csv.DictReader(stream) if row["method"] == "road"}
        self.assertEqual(int(rows["all"]["rows"]), 164989)
        self.assertEqual(int(rows["supported"]["rows"]), 77180)
        self.assertEqual(int(rows["served"]["rows"]), 77124)
        counts = 0
        for v in fare.supported_vehicles():
            row = rows[v["vehicle_label"]]
            result = quote(200, v["vehicle_type"], v["body_type"], v["tonnage_class"])
            counts += result["sample_count"]
            self.assertEqual(round(float(row["mae_krw"])), result["mae_krw"])
            self.assertEqual(int(row["rows"]), result["sample_count"])
        self.assertEqual(counts, int(rows["served"]["rows"]))
