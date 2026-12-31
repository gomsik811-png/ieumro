"""혼적 검색부터 수락까지 기사에게 보인 계산이 유지되는지 실제 DB로 확인한다."""

import pytest

from dispatch import add_ons
from dispatch.models import Assignment, Contract, MatchCandidate, Offer, Request

from .test_add_ons import g, offers_of, respond, scenario, search  # noqa: F401

LANE = ("CA", "DG")


def test_cost_breakdown_survives_replay_and_does_not_reduce_contract(g, scenario, scalar):
    for _ in range(2):
        assert search(g, scenario, submission_id="profit-review").data["offer_count"] == 2
    offers = offers_of(g, scenario)
    assert list(offers) == ["1061", "1062"]
    for key, total, profit in [("1061", 5000, 75000), ("1062", 3000, 57000)]:
        offer = offers[key]
        price = offer["add_on"]
        assert (price["additional_cost_krw"], price["additional_profit_krw"]) == (total, profit)
        assert price["cost_source"] == "DEMO" and price["cost_calculated_at"]
        assert sum(price["operating_costs"].values()) == total
        assert price["empty_delta_min"] == 0 and profit + total == offer["fare_krw"]
        saved = MatchCandidate.objects.get(run_id=offer["offer_id"], driver_id="G").feature_snapshot
        assert saved["operating_costs"] == price["operating_costs"]
    first = offers["1061"]["offer_id"]
    accepted = respond(g, first)
    assert accepted.status_code == 201
    assert respond(g, first).data["assignment_id"] == accepted.data["assignment_id"]
    assert Contract.objects.get(assignment_id=accepted.data["assignment_id"]).contract_fare_krw == 80000
    assert not offers_of(g, scenario)
    assert scalar("SELECT count(*) FROM offers WHERE request_id='1061' AND match_mode='ADD_ON'") == 1


@pytest.mark.parametrize("change", ["missing", "mismatch", "amount", "parts"])
def test_cost_change_closes_only_affected_offer(g, scenario, monkeypatch, change):
    search(g, scenario)
    original = offers_of(g, scenario)
    first = original["1061"]["offer_id"]
    if change == "missing":
        monkeypatch.delitem(add_ons.ADD_ON_COST_KRW, LANE)
    elif change == "mismatch":
        monkeypatch.setitem(add_ons.ADD_ON_COST_KRW, LANE, 5001)
    else:
        total = 5001 if change == "amount" else 5000
        monkeypatch.setitem(add_ons.ADD_ON_COST_KRW, LANE, total)
        monkeypatch.setitem(add_ons.ADD_ON_COST_PARTS, LANE, {
            "fuel_krw": 3000, "toll_krw": 1, "other_krw": total - 3001,
        })
    assert offers_of(g, scenario) == original
    result = respond(g, first)
    assert result.status_code == 409 and result.data["code"] == "INELIGIBLE"
    assert Offer.objects.get(pk=first).response == "CANCELLED"
    assert Request.objects.get(pk="1061").status == "OPEN"
    assert not Assignment.objects.filter(request_id="1061").exists()
    assert list(offers_of(g, scenario)) == ["1062"]
    search(g, scenario)
    revised = offers_of(g, scenario)
    if change in ("missing", "mismatch"):
        assert list(revised) == ["1062"]
    else:
        assert revised["1061"]["offer_id"] != first
        assert revised["1061"]["add_on"]["operating_costs"]["fuel_krw"] == 3000
        assert respond(g, revised["1061"]["offer_id"]).status_code == 201


def test_aggregate_only_and_loss_sort_after_positive_profit(g, scenario, monkeypatch):
    monkeypatch.delitem(add_ons.ADD_ON_COST_PARTS, LANE)
    for total in (80000, 80001):
        monkeypatch.setitem(add_ons.ADD_ON_COST_KRW, LANE, total)
        search(g, scenario)
        rows = offers_of(g, scenario)
        assert list(rows) == ["1062", "1061"]
        mixed = rows["1061"]["add_on"]
        assert mixed["operating_costs"] is None
        assert mixed["additional_profit_krw"] == 80000 - total


def test_demo_costs_are_unavailable_in_real_mode(g, scenario, settings):
    settings.DATA_MODE = "REAL"
    found = search(g, scenario)
    assert found.status_code == 200 and found.data["offer_count"] == 0
    assert not offers_of(g, scenario)


def test_profit_tie_uses_saved_empty_minutes_only_for_ordering(g, scenario, monkeypatch):
    """고정 시연 운행은 전 구간 적재 상태다. 모델 출력에 동률 두 건을 주입해 DB 조회 순서만 검사한다."""
    evaluate = add_ons.evaluate_add_ons

    def tie(batch):
        result = evaluate(batch)
        for row in result["candidates"]:
            if row["request_id"] == "1062":
                row["empty_delta_min"] = -90
        return result

    monkeypatch.setitem(add_ons.ADD_ON_COST_KRW, LANE, 23000)
    monkeypatch.delitem(add_ons.ADD_ON_COST_PARTS, LANE)
    monkeypatch.setattr(add_ons, "evaluate_add_ons", tie)
    search(g, scenario)
    rows = offers_of(g, scenario)
    assert [r["add_on"]["additional_profit_krw"] for r in rows.values()] == [57000, 57000]
    assert list(rows) == ["1062", "1061"]
    # 수락 직전에 재계산한 실제 시연 경로는 0분이다. 저장값과 달라지면 확정하지 않는다.
    rejected = respond(g, rows["1062"]["offer_id"])
    assert rejected.status_code == 409 and rejected.data["code"] == "INELIGIBLE"


def test_previously_saved_offer_with_no_breakdown(g, scenario, monkeypatch):
    """예전 제안에 없던 값은 표시하지 않고 기존 총액과 출처가 맞을 때만 수락한다."""
    insert = add_ons._insert

    def legacy_insert(table, row):
        if table == "match_candidates":
            row = dict(row, feature_snapshot='{"mode":"ADD_ON","issues":[]}')
        insert(table, row)

    monkeypatch.setattr(add_ons, "_insert", legacy_insert)
    search(g, scenario)
    first = offers_of(g, scenario)["1061"]
    assert first["add_on"]["operating_costs"] is None
    assert first["add_on"]["empty_delta_min"] is None
    assert first["add_on"]["additional_profit_krw"] == 75000
    assert respond(g, first["offer_id"]).status_code == 201
