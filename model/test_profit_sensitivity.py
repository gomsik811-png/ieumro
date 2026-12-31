"""Regression tests for the reproducible sensitivity evidence (no real service data)."""
from collections import Counter
from xml.etree import ElementTree

from model.profit_sensitivity import cases, find, draw


def test_baseline_and_recheck():
    rows = cases()
    assert find(rows, "baseline", "r3", "1061")["profit_krw"] == 75000
    assert find(rows, "baseline", "r3", "1062")["rank"] == 2
    assert find(rows, "baseline", "r3", "1063")["reason_codes"] == "SEGMENT_CAPACITY"
    assert not find(rows, "baseline", "r4_after_1061", "1062")["eligible"]
    reverse = find(rows, "baseline", "r4_after_1062", "1061")
    assert not reverse["eligible"] and reverse["existing_slack_min"] == -5


def test_fare_cost_boundaries_and_grid():
    rows = cases()
    assert [(find(rows, "fare_1062", fare, "1062")["rank"]) for fare in (77999, 78000, 78001)] == [2, 2, 1]
    assert [(find(rows, "cost_1061_boundary", n, "1061")["rank"]) for n in (17999, 18000, 18001)] == [1, 1, 2]
    tops = Counter(row["request_id"] for row in rows if row["group"] == "cost_1061_grid" and row["rank"] == 1)
    assert tops == {"1061": 17, "1062": 10}


def test_empty_tie_and_deadlines():
    rows = cases()
    a, b = [find(rows, "empty_tie", 78000, rid) for rid in ("1061", "1062")]
    assert a["profit_krw"] == b["profit_krw"] == 75000
    assert (a["empty_delta_min"], b["empty_delta_min"]) == (0, -90)
    assert (a["rank"], b["rank"]) == (2, 1)
    a, b = [find(rows, "handling_1061_each_min", t, "1061") for t in (5, 6)]
    assert a["eligible"] and a["existing_slack_min"] == 0
    assert not b["eligible"] and b["existing_slack_min"] == -2
    assert "DELIVERY_DEADLINE" in b["reason_codes"]
    assert not find(rows, "road_leg_2_extra_min", 11, "1062")["eligible"]


def test_missing_cost_and_explicit_zero_are_distinct():
    rows = cases()
    for variant in ("missing_toll", "mismatch"):
        row = find(rows, "cost_quality", variant, "1061")
        assert not row["eligible"] and row["profit_krw"] is None
        assert row["reason_codes"] == "REVIEW_REQUIRED"
    row = find(rows, "cost_quality", "explicit_zero", "1061")
    assert row["eligible"] and row["profit_krw"] == 80000
    assert all(not row["eligible"] and row["rank"] is None
               for row in rows if row["group"] == "real_cost_unavailable")


def test_financial_ranking_does_not_invent_a_loss_floor_or_time_price():
    rows = cases()
    row = find(rows, "break_even_1061", 4999, "1061")
    assert row["eligible"] and row["profit_krw"] == -1
    row = find(rows, "illustrative_time_value", 2500, "1061")
    assert row["rank"] == 1 and row["profit_krw"] == 75000
    assert row["illustrative_profit_after_time_krw"] == 0


def test_evidence_shape_and_svg_are_repeatable():
    rows = cases()
    assert cases() == rows
    assert len(rows) == 339
    assert len({(x["group"], x["case"]) for x in rows}) == 70
    assert ElementTree.fromstring(draw(rows)).tag.endswith("svg")
