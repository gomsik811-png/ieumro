"""#32 등록 API에서 저장한 품목 코드 및 실제 DB의 규칙으로 추천 모델을 검증한다."""

from collections import Counter
from itertools import product

from django.db import connection

from dispatch.models import CargoCategory, CargoItem
from model.cargo_examples import pair_batch
from model.consolidation import CARGO_V1_CODES, evaluate_add_ons, recheck_add_on

from .test_dispatch import new_request


def rule_rows():
    with connection.cursor() as cur:
        cur.execute("""SELECT cargo_category_a, cargo_category_b, decision, rule_version
                       FROM freight.cargo_compatibility WHERE rule_version = %s""", ["CARGO-v1"])
        return [dict(zip([c.name for c in cur.description], row)) for row in cur.fetchall()]


def test_persisted_category_codes_for_all_pairs(login, demo):
    """실제 품목 코드만 시나리오 6에 대입한다. 운행·배차 확정은 변경하지 않는다."""
    shipper = login("shipper")
    codes = set(CargoCategory.objects.filter(active=True).values_list("code", flat=True))
    assert codes == CARGO_V1_CODES
    saved = {}
    for code in sorted(codes):
        res = new_request(shipper, demo, category_code=code, cargo_category="같은 품명",
                          required_type="COLD" if code == "CHILLED_FOOD" else "DRY")
        assert res.status_code == 201, res.data
        item = CargoItem.objects.get(request_id=res.data["request_id"], revision=1)
        assert item.cargo_category == "같은 품명" and item.category_id == code
        saved[code] = item.category_id
    rules = rule_rows()
    expected = {frozenset((r["cargo_category_a"], r["cargo_category_b"])): r["decision"] for r in rules}
    assert len(rules) == len(expected) == 105
    assert Counter(expected.values()) == {"ALLOW": 33, "REVIEW": 38, "DENY": 34}
    for a, b in product(sorted(codes), repeat=2):
        data = pair_batch(saved[a], saved[b], rules)
        row = evaluate_add_ons(data)["candidates"][0]
        decision = expected[frozenset((a, b))]
        assert row["eligible"] == (decision == "ALLOW"), (a, b, row["issues"])
        assert row["cargo_compatible"] is {"ALLOW": True, "REVIEW": None, "DENY": False}[decision]


def test_no_code_never_uses_a_display_name_that_looks_like_a_code(login, demo):
    res = new_request(login("shipper"), demo, cargo_category="AMBIENT_FOOD")
    assert res.status_code == 201
    item = CargoItem.objects.get(request_id=res.data["request_id"], revision=1)
    assert item.category_id is None
    data = pair_batch("GENERAL", item.category_id, rule_rows())
    data["requests"][0]["items"][0]["cargo_category"] = item.cargo_category
    row = recheck_add_on(data, trip_id="T6", base_route_revision=3, request_id="1061", revision=1)
    assert not row["eligible"] and row["reason_codes"] == ["REVIEW_REQUIRED"]
    assert row["cargo_compatible"] is None and row["rank"] is None
