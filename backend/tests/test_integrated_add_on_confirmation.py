"""시나리오 6에서 비용·혼적 규칙이 함께 바뀔 때 제안과 계약의 경계를 확인한다."""

from datetime import timedelta

import pytest

from dispatch import add_ons
from dispatch.models import Assignment, CargoItem, Contract, Offer

from .test_add_ons import g, offers_of, respond, scenario, search  # noqa: F401
from .test_cargo_confirmation import assert_rejected, isolate_catalog, snapshot  # noqa: F401
from .test_slots import sql

LANE = ("CA", "DG")


def change_cost_split(monkeypatch):
    # 총비용 5,000원과 순수익 75,000원이 같아도 기사에게 보였던 세부 금액은 달라진다.
    monkeypatch.setitem(add_ons.ADD_ON_COST_PARTS, LANE, {
        "fuel_krw": 3499, "toll_krw": 1, "other_krw": 1500,
    })


@pytest.mark.parametrize("change", ["parts", "rule", "rule_and_parts", "version_and_parts"])
def test_rejected_offer_does_not_prevent_accepting_unchanged_sibling(g, scenario, scalar, monkeypatch, change):
    # 1061만 농산물로 구분한다. 1062의 상온 식품끼리 적용되는 규칙·운행비는 그대로다.
    CargoItem.objects.filter(request_id="1061").update(category_id="PRODUCE")
    assert search(g, scenario, submission_id="first").data["offer_count"] == 2
    offers = offers_of(g, scenario)
    assert list(offers) == ["1061", "1062"]
    first = offers["1061"]["offer_id"]
    other = offers["1062"]["offer_id"]
    if change in ("rule", "rule_and_parts"):
        sql("UPDATE cargo_compatibility SET decision='DENY' WHERE rule_version='CARGO-v1' "
            "AND cargo_category_a='AMBIENT_FOOD' AND cargo_category_b='PRODUCE'")
    if change == "version_and_parts":
        sql("UPDATE route_candidates SET rule_version='CARGO-v0' WHERE run_id=%s", first)
    if change != "rule":
        change_cost_split(monkeypatch)

    assert_rejected(g, scenario, first, scalar)
    assert search(g, scenario, submission_id="first").data["offer_count"] == 1
    assert offers_of(g, scenario) == {"1062": offers["1062"]}
    accepted = respond(g, other)
    assert accepted.status_code == 201, accepted.data
    again = respond(g, other)
    assert (again.status_code, again.data["assignment_id"]) == (200, accepted.data["assignment_id"])
    assignment = Assignment.objects.get(request_id="1062")
    assert assignment.offer_id == other
    assert Contract.objects.get(assignment=assignment).contract_fare_krw == 60000
    assert Assignment.objects.filter(trip=scenario).count() == 4
    assert not Assignment.objects.filter(request_id="1061").exists()


def test_fresh_quote_after_stale_version_and_cost_uses_new_values_once(g, scenario, scalar, monkeypatch):
    assert search(g, scenario, submission_id="old").data["offer_count"] == 2
    old = offers_of(g, scenario)["1061"]["offer_id"]
    sql("UPDATE route_candidates SET rule_version='CARGO-v0' WHERE run_id=%s", old)
    monkeypatch.setitem(add_ons.ADD_ON_COST_KRW, LANE, 5001)
    monkeypatch.setitem(add_ons.ADD_ON_COST_PARTS, LANE, {
        "fuel_krw": 3500, "toll_krw": 1, "other_krw": 1500,
    })
    assert_rejected(g, scenario, old, scalar)

    assert search(g, scenario, submission_id="fresh").data["offer_count"] == 2
    new = offers_of(g, scenario)["1061"]
    assert new["offer_id"] != old
    assert scalar("SELECT rule_version FROM route_candidates WHERE run_id=%s", new["offer_id"]) == "CARGO-v1"
    assert new["add_on"]["additional_cost_krw"] == 5001
    assert new["add_on"]["additional_profit_krw"] == 74999
    assert new["add_on"]["operating_costs"]["toll_krw"] == 1
    # 이전 콜의 뒤늦은 응답이 방금 발행한 콜을 취소하거나 확정해서는 안 된다.
    assert respond(g, old).data["code"] == "INELIGIBLE"
    accepted = respond(g, new["offer_id"])
    assert accepted.status_code == 201, accepted.data
    assignment = Assignment.objects.get(request_id="1061")
    assert assignment.offer_id == new["offer_id"]
    assert Contract.objects.get(assignment=assignment).contract_fare_krw == 80000


@pytest.mark.parametrize("seconds, code", [(-1, "INELIGIBLE"), (0, "EXPIRED"), (1, "EXPIRED")])
def test_cost_changed_while_recheck_crosses_expiry(g, scenario, monkeypatch, seconds, code):
    assert search(g, scenario).data["offer_count"] == 2
    offer = Offer.objects.get(pk=offers_of(g, scenario)["1061"]["offer_id"])
    change_cost_split(monkeypatch)
    before = snapshot(scenario)
    original = add_ons._recheck

    def delayed(*args):
        row = original(*args)
        monkeypatch.setattr(add_ons, "now", lambda: offer.expires_at + timedelta(seconds=seconds))
        return row

    monkeypatch.setattr(add_ons, "_recheck", delayed)
    for _ in range(2):
        result = respond(g, offer.pk)
        assert (result.status_code, result.data["code"]) == (409, code)
    offer.refresh_from_db()
    assert offer.response == ("EXPIRED" if code == "EXPIRED" else "CANCELLED")
    assert snapshot(scenario) == before
