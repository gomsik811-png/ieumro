"""#32 혼적 추천의 종류 코드·구간·재검사 회귀 시험. DB 연결은 backend/tests/test_model_cargo_codes.py."""

from collections import Counter
from copy import deepcopy
from itertools import combinations_with_replacement, product
import unittest

from model.cargo_examples import coded_scenario, load_seed, pair_batch
from model.consolidation import CARGO_V1_CODES, evaluate_add_ons, recheck_add_on
from model.consolidation_examples import scenario_after
from model.recommendation import ContractError


def candidate(batch):
    return evaluate_add_ons(batch)["candidates"][0]


def current(batch):
    return recheck_add_on(batch, trip_id="T6", base_route_revision=3, request_id="1061", revision=1)


def split_items(order, *codes):
    weight = order["weight_kg"] // len(codes)
    volume = order["volume_m3"] / len(codes)
    order["items"] = [
        dict(order["items"][0], weight_kg=weight, quantity=1, volume_m3=volume, category_code=c)
        for c in codes
    ]


class CargoCodeTests(unittest.TestCase):
    def setUp(self):
        self.labels, self.rules = load_seed()
        self.data = pair_batch("AMBIENT_FOOD", "PRODUCE", self.rules)
        self.existing = self.data["trip"]["orders"][0]
        self.added = self.data["requests"][0]

    def assert_review(self, data):
        row = candidate(data)
        self.assertEqual(row["reason_codes"], ["REVIEW_REQUIRED"])
        self.assertFalse(row["eligible"])
        self.assertIsNone(row["rank"])
        self.assertIsNone(row["cargo_compatible"])

    def test_versioned_seed_is_complete(self):
        self.assertEqual(set(self.labels), CARGO_V1_CODES)
        self.assertEqual(len(self.labels), 14)
        pairs = [tuple(sorted((r["cargo_category_a"], r["cargo_category_b"]))) for r in self.rules]
        self.assertCountEqual(pairs, combinations_with_replacement(sorted(self.labels), 2))
        self.assertEqual(Counter(r["decision"] for r in self.rules), {"ALLOW": 33, "REVIEW": 38, "DENY": 34})

    def test_both_directions_and_self_pairs(self):
        codes = {"ALLOW": [], "REVIEW": ["REVIEW_REQUIRED"], "DENY": ["CARGO_INCOMPATIBLE"]}
        counts = Counter()
        for rule in self.rules:
            x, y = rule["cargo_category_a"], rule["cargo_category_b"]
            decision = rule["decision"]
            for a, b in sorted({(x, y), (y, x)}):
                with self.subTest(existing=a, added=b):
                    row = candidate(pair_batch(a, b, self.rules))
                    self.assertEqual(row["reason_codes"], codes[decision])
                    self.assertEqual(row["rank"], 1 if decision == "ALLOW" else None)
                    self.assertEqual(row["eligible"], decision == "ALLOW")
                    self.assertIs(row["cargo_compatible"], {"ALLOW": True, "REVIEW": None, "DENY": False}[decision])
                    counts[decision] += 1
        self.assertEqual(counts, {"ALLOW": 54, "REVIEW": 75, "DENY": 67})

    def test_model_does_not_infer_a_category_from_the_name(self):
        self.added["items"][0].update(cargo_category="식품", category_code="CHEMICAL")
        self.assertEqual(candidate(self.data)["reason_codes"], ["CARGO_INCOMPATIBLE"])
        self.added["items"][0].update(cargo_category="CHEMICAL", category_code="PRODUCE")
        self.assertTrue(candidate(self.data)["eligible"])
        del self.existing["items"][0]["cargo_category"]
        self.assertTrue(candidate(self.data)["eligible"])

    def test_missing_unknown_blank_retired_and_noncanonical_codes(self):
        for side, code in product(("old", "new"), (
            None, "", " ", " AMBIENT_FOOD", "produce", "PRODUCE ", "미등록", "UNKNOWN", "FRESH_PRODUCE",
            "PROCESSED_FOOD", "HOUSEHOLD", "LIQUID", "OTHER",
        )):
            with self.subTest(side=side, code=code):
                batch = deepcopy(self.data)
                order = (batch["trip"]["orders"] if side == "old" else batch["requests"])[0]
                order["items"][0].update(category_code=code, cargo_category="AMBIENT_FOOD")
                self.assert_review(batch)

    def test_missing_key_in_explicit_batch_cannot_revive_by_name(self):
        item = self.added["items"][0]
        item["cargo_category"] = "PRODUCE"
        del item["category_code"]
        self.assert_review(self.data)
        self.added["items"] = []
        self.assert_review(self.data)

    def test_api_53_codes_only_contract(self):
        # 0ca89fc의 기존 서버는 category_id 값을 cargo_category 키로만 넘긴다.
        for a, b in product(self.labels, repeat=2):
            with self.subTest(a=a, b=b):
                batch = pair_batch(a, b, self.rules)
                expected = candidate(batch)
                for order in batch["trip"]["orders"] + batch["requests"]:
                    item = order["items"][0]
                    item["cargo_category"] = item.pop("category_code")
                self.assertEqual(candidate(batch), expected)
        batch["requests"][0]["items"][0]["cargo_category"] = "사과"
        self.assert_review(batch)

    def test_deny_and_review_on_later_items_in_both_orders(self):
        split_items(self.existing, "GENERAL", "AMBIENT_FOOD")
        split_items(self.added, "CHEMICAL", "OTHER")
        for order in [self.existing, self.added]:
            order["items"].reverse()
            row = candidate(self.data)
            self.assertEqual(row["reason_codes"], ["CARGO_INCOMPATIBLE", "REVIEW_REQUIRED"])
            self.assertIs(row["cargo_compatible"], False)
            self.assertIsNone(row["rank"])
            self.assertEqual(row["issues"][0]["request_ids"], ["1051", "1061"])
            self.assertEqual(row["issues"][0]["segment_seq"], 2)

    def test_repeated_allowed_items_do_not_duplicate_the_offer(self):
        split_items(self.existing, "GENERAL", "GENERAL")
        split_items(self.added, "PRODUCE", "PRODUCE")
        self.assertEqual(evaluate_add_ons(self.data)["ranked_request_ids"], ["1061"])

    def test_adjacent_legs_exempt_but_one_shared_leg_is_checked(self):
        self.existing["destination_hub_id"] = "천안"
        self.added["items"][0]["category_code"] = "CHEMICAL"
        self.assertTrue(candidate(self.data)["eligible"])
        self.existing["destination_hub_id"] = "대전"
        self.assertEqual(candidate(self.data)["reason_codes"], ["CARGO_INCOMPATIBLE"])

    def test_exclusive_hazard_cannot_use_an_adjacent_leg(self):
        self.existing["destination_hub_id"] = "천안"
        self.added["items"][0]["category_code"] = "HAZARDOUS"
        self.assertIn("CARGO_INCOMPATIBLE", candidate(self.data)["reason_codes"])

    def test_missing_allow_rule_does_not_use_a_default(self):
        self.data["rules"] = [r for r in self.rules if {r["cargo_category_a"], r["cargo_category_b"]}
                              != {"AMBIENT_FOOD", "PRODUCE"}]
        self.assert_review(self.data)
        self.data["rules"] = []
        self.assert_review(self.data)

    def test_version_must_match_and_rules_must_be_unique(self):
        for version in (None, "demo6-v1", "CARGO-v2"):
            self.assert_review(dict(self.data, rule_version=version))
        valid = dict(cargo_category_a="AMBIENT_FOOD", cargo_category_b="PRODUCE",
                     rule_version="CARGO-v1", decision="ALLOW")
        self.assertTrue(candidate(dict(self.data, rules=[valid]))["eligible"])
        reversed_rule = dict(valid, cargo_category_a="PRODUCE", cargo_category_b="AMBIENT_FOOD")
        for rows in [[valid, reversed_rule], [valid, dict(reversed_rule, decision="DENY")],
                     [dict(valid, rule_version="CARGO-v2")], [dict(valid, decision="allow")]]:
            with self.subTest(rows=rows), self.assertRaises(ContractError):
                evaluate_add_ons(dict(self.data, rules=rows))

    def test_invalid_input_stops_the_batch_without_echoing_private_fields(self):
        for code in (42, False, ["PRODUCE"], {"text": "private_value"}):
            self.added["items"][0]["category_code"] = code
            with self.assertRaises(ContractError) as caught:
                evaluate_add_ons(self.data)
            self.assertNotIn("private_value", str(caught.exception.as_dict()))

    def test_original_grade_or_rank_never_overrides_a_new_decision(self):
        before = deepcopy(self.data)
        self.assertTrue(current(self.data)["eligible"])
        self.assertEqual(self.data, before)
        self.added["items"][0]["category_code"] = "CHEMICAL"
        self.assertEqual(current(self.data)["reason_codes"], ["CARGO_INCOMPATIBLE"])
        self.data["rules"] = []
        self.assertEqual(current(self.data)["reason_codes"], ["REVIEW_REQUIRED"])

    def test_rule_change_rechecks_the_same_code_pair(self):
        self.assertTrue(current(self.data)["eligible"])
        rule = next(r for r in self.rules if {r["cargo_category_a"], r["cargo_category_b"]}
                    == {"AMBIENT_FOOD", "PRODUCE"})
        for decision, code in [("DENY", "CARGO_INCOMPATIBLE"), ("REVIEW", "REVIEW_REQUIRED")]:
            rule["decision"] = decision
            checked = current(self.data)
            self.assertEqual(checked["reason_codes"], [code])
            self.assertFalse(checked["eligible"])
            self.assertIsNone(checked["rank"])

    def test_invalid_code_cannot_be_whitelisted_by_an_unregistered_rule(self):
        self.added["items"][0]["category_code"] = "APPLE"
        self.rules.append(dict(cargo_category_a="AMBIENT_FOOD", cargo_category_b="APPLE", decision="ALLOW"))
        self.assert_review(self.data)

    def test_each_request_is_still_evaluated_independently(self):
        batch = coded_scenario(self.rules)
        batch["requests"][0]["items"][0]["category_code"] = None
        batch["requests"].reverse()
        rows = evaluate_add_ons(batch)
        self.assertEqual(rows["ranked_request_ids"], ["1062"])
        self.assertEqual(rows["candidates"][-1]["reason_codes"], ["REVIEW_REQUIRED"])

    def test_scenario_six_with_codes_before_and_after_acceptance(self):
        batch = coded_scenario(self.rules)
        first = evaluate_add_ons(batch)
        self.assertEqual(first["ranked_request_ids"], ["1061", "1062"])
        self.assertEqual([r["reason_codes"] for r in first["candidates"]], [
            [], [], ["SEGMENT_CAPACITY"], ["REVERSE_DIRECTION"], ["CARGO_INCOMPATIBLE"]])
        next_run = evaluate_add_ons(scenario_after(batch))
        self.assertEqual(next_run["ranked_request_ids"], [])
        self.assertIn("DELIVERY_DEADLINE", next_run["candidates"][0]["reason_codes"])
        self.assertEqual(next_run["candidates"][0]["delivery_slack_min"], -5)
