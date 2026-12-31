"""냉장 식품 차종 조건은 가상 응답이나 점수와 무관한 필수 조건이다."""

from copy import deepcopy
from itertools import product

import pytest

from model.cargo_vehicle import vehicle_type_matches
from model.cargo_examples import load_seed, pair_batch
from model.consolidation import evaluate_add_ons
from model.io_examples import scenario_1042
from model.recommendation import recommend


@pytest.mark.parametrize("categories,required,vehicle,expected", [
    (["CHILLED_FOOD"], "DRY", "DRY", False),
    (["CHILLED_FOOD"], "DRY", "COLD", False),
    (["CHILLED_FOOD"], "COLD", "DRY", False),
    (["CHILLED_FOOD"], "COLD", "COLD", True),
    ([None, "GENERAL", "CHILLED_FOOD"], "DRY", "DRY", False),
    ([None, "GENERAL", "CHILLED_FOOD"], "COLD", "COLD", True),
    ([], "DRY", "DRY", True),
    ([None], "COLD", "COLD", True),
    (["AMBIENT_FOOD"], "DRY", "COLD", False),
    (["GENERAL"], "DRY", "DRY", True),
    (["FROZEN_FOOD"], "DRY", "DRY", True),  # 실제 지원 확정이 아니라 기존 조건 유지
    (["HAZARDOUS"], "DRY", "DRY", True),  # 실제 지원 확정이 아니라 기존 조건 유지
])
def test_shared_vehicle_rule(categories, required, vehicle, expected):
    assert vehicle_type_matches(required, categories, vehicle_type=vehicle) is expected


def test_registration_rule_never_accepts_inconsistent_cold_request():
    assert not vehicle_type_matches("DRY", ["CHILLED_FOOD"])
    assert vehicle_type_matches("COLD", ["CHILLED_FOOD"])


@pytest.mark.parametrize("required,vehicle", list(product(("DRY", "COLD"), repeat=2)))
def test_recommendation_checks_type_before_scoring(required, vehicle):
    payload = scenario_1042()
    payload["request"].update(required_type=required, cargo_category_codes=["GENERAL", None, "CHILLED_FOOD"])
    row = next(c for c in payload["candidates"] if c["driver_id"] == "B")
    row["vehicle_type"] = vehicle
    payload["candidates"] = [row]
    result = recommend(payload)
    candidate = result["candidates"][0]
    expected = required == vehicle == "COLD"
    assert candidate["eligible"] == expected
    assert result["run"]["eligible_count"] == int(expected)
    if not expected:
        assert candidate["reason_codes"] == ["TYPE"]
        assert candidate["rank"] is None and candidate["score"] is None


def test_legacy_mixed_pair_allowed_but_vehicle_is_not():
    _, rules = load_seed()
    batch = pair_batch("CHILLED_FOOD", "CHILLED_FOOD", rules)
    assert evaluate_add_ons(batch)["candidates"][0]["eligible"]
    invalid = deepcopy(batch)
    invalid["trip"]["vehicle_type"] = "DRY"
    for order in invalid["trip"]["orders"] + invalid["requests"]:
        order["required_type"] = "DRY"
    row = evaluate_add_ons(invalid)["candidates"][0]
    assert not row["eligible"] and row["rank"] is None
    assert "VEHICLE_TYPE" in row["reason_codes"]
    assert "CARGO_INCOMPATIBLE" not in row["reason_codes"]
