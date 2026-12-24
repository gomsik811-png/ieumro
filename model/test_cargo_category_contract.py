"""Apply the merged CARGO-v1 seed rules to the model without connecting a database."""

from collections import Counter
from itertools import combinations_with_replacement, product
from pathlib import Path
import re
import unittest

from model.consolidation import evaluate_add_ons
from model.consolidation_examples import scenario_input


SEED = Path(__file__).resolve().parents[1] / "backend/dispatch/sql/0011_cargo_mixing_rules.sql"


class CargoCategoryContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        sql = SEED.read_text(encoding="utf-8")
        categories, rules = sql.split("INSERT INTO freight.cargo_compatibility", maxsplit=1)
        cls.codes = set(re.findall(r"^\s*\('([A-Z_]+)','[^']+','[^']+','(?:REVIEW|DENY)',\d+\)", categories, re.M))
        cls.seed_rows = re.findall(r"\('([A-Z_]+)','([A-Z_]+)','CARGO-v1','(ALLOW|REVIEW|DENY)'\)", rules)
        cls.decisions = {tuple(sorted((a, b))): decision for a, b, decision in cls.seed_rows}

    def candidate(self, existing, added):
        data = scenario_input()
        data["requests"] = data["requests"][:1]
        data["trip"]["orders"] = data["trip"]["orders"][:1]
        data["rule_version"] = "CARGO-v1"
        data["rules"] = [
            dict(cargo_category_a=a, cargo_category_b=b, decision=decision)
            for a, b, decision in self.seed_rows
        ]
        for order in data["trip"]["orders"]:
            for item in order["items"]:
                item["cargo_category"] = existing
        data["requests"][0]["items"][0]["cargo_category"] = added
        return evaluate_add_ons(data)["candidates"][0]

    def test_seed_has_one_rule_for_each_unordered_pair(self):
        self.assertEqual(len(self.codes), 14)
        self.assertEqual(len(self.seed_rows), len(self.decisions))
        self.assertEqual(set(self.decisions), set(combinations_with_replacement(sorted(self.codes), 2)))
        self.assertEqual(Counter(self.decisions.values()), {"ALLOW": 33, "REVIEW": 38, "DENY": 34})

    def test_existing_and_added_category_order_does_not_change_the_result(self):
        expected = {"ALLOW": (True, []), "REVIEW": (False, ["REVIEW_REQUIRED"]),
                    "DENY": (False, ["CARGO_INCOMPATIBLE"])}
        for existing, added in product(sorted(self.codes), repeat=2):
            with self.subTest(existing=existing, added=added):
                result = self.candidate(existing, added)
                outcome = self.decisions[tuple(sorted((existing, added)))]
                self.assertEqual((result["eligible"], result["reason_codes"]), expected[outcome])

    def test_missing_or_unmapped_code_does_not_become_a_match(self):
        for existing, added in [(None, "AMBIENT_FOOD"), ("AMBIENT_FOOD", None),
                                ("AMBIENT_FOOD", "사과")]:
            with self.subTest(existing=existing, added=added):
                result = self.candidate(existing, added)
                self.assertFalse(result["eligible"])
                self.assertIn("REVIEW_REQUIRED", result["reason_codes"])
