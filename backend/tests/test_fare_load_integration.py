"""#70 × #79. 운임 비교에 사용한 적재 조건이 등록·재조회·제안까지 유지되는지 검사한다."""

from decimal import Decimal

import pytest

from dispatch.models import Driver, Vehicle

from .test_dispatch import at
from .test_fare_compare import SLOTS, URL, body
from .test_initial_load_fit import NO_BAY, box, register
from .test_slots import counts


def draft(day, **cargo):
    # 두 차량의 적재함은 모두 6m³, 250 × 150 × 160cm다.
    Driver.objects.exclude(pk__in=["A", "B"]).update(approval_status="SUSPENDED")
    return body(day, preferred_at=at(day, 11).isoformat(), **cargo)


def snapshot(scalar):
    # 기존 1042의 운임까지 대조한다. 미리보기 때문에 시연 주문이나 품목이 생겨도 안 된다.
    return scalar("""
        SELECT json_build_array(
            (SELECT fare_krw FROM request_revisions WHERE request_id='1042' AND revision=1),
            (SELECT count(*) FROM requests), (SELECT count(*) FROM request_revisions),
            (SELECT count(*) FROM cargo_items), (SELECT count(*) FROM match_runs),
            (SELECT count(*) FROM offers)
        )
    """)


@pytest.mark.parametrize(
    ("cargo", "volume", "reason"),
    [
        ({"volume_m3": "4.8000"}, "4.8000", None),
        ({"volume_m3": "4.8001"}, "4.8001", "CAPACITY"),
        (box(250, 100, 50, 2), "2.5000", "CARGO_PLACEMENT_REVIEW"),
        (box(250, 75, 50, 2), "1.8750", None),
        (box(160, 90, 100, 2), "2.8800", "CARGO_DIMENSIONS"),
        (box(250.1, 100, 50, 2), "2.5010", "CARGO_DIMENSIONS"),
        (box(100, 250, 50, 2), "2.5000", "CARGO_PLACEMENT_REVIEW"),
        (box(75, 250, 50, 2), "1.8750", None),
        (box(100, 150, 160, 2), "4.8000", None),
        (box(100, 150, 160, 3), "7.2000", "CAPACITY"),
    ],
)
def test_three_fares_keep_the_same_load_through_registration(login, demo, scalar, cargo, volume, reason):
    shipper, data = login("shipper"), draft(demo, **cargo)
    before = snapshot(scalar)
    response = shipper.post(URL, data)
    assert response.status_code == 200, response.data
    rows = response.data["scenarios"]
    assert [(r["source"], r["fare_krw"]) for r in rows] == [
        ("CURRENT", 312000), ("MODEL", response.data["fare_preview"]["estimate_krw"]), ("CUSTOM", 364000),
    ]
    expected = (0, [reason]) if reason else (2, [])
    for row in rows:
        [slot] = row["slots"]
        assert (slot["eligible_count"], slot["reason_codes"]) == expected
        assert ("ranking" in slot) == (reason is None)
        preview = shipper.post(SLOTS, data["request"] | {"fare_krw": row["fare_krw"]})
        assert preview.status_code == 200, preview.data
        assert preview.data["slots"] == [slot]
    assert snapshot(scalar) == before

    # 비교 중 마지막으로 조회한 추가 운임이 아니라 화주가 선택한 참고 운임만 저장한다.
    selected = rows[1]["fare_krw"]
    created = register(shipper, data["request"] | {"fare_krw": selected})
    rid = created["request_id"]
    assert created["fare_krw"] == selected
    assert Decimal(created["volume_m3"]) == Decimal(volume)
    assert created["cargo_input"]["quantity"] == cargo.get("quantity", 1)
    assert counts(shipper, rid) == [expected]
    assert scalar("SELECT count(*) FROM offers WHERE request_id=%s", rid) == expected[0]
    if reason:
        assert created["status"] == "ON_HOLD"
        assert created["hold"]["reason_codes"] == [reason]
    else:
        assert created["status"] == "OFFERING"
        assert scalar("SELECT count(*) FROM offers WHERE request_id=%s AND offered_krw=%s", rid, selected) == 2


def test_same_count_but_different_eligible_driver_when_vehicle_changes(login, demo, scalar):
    shipper, data = login("shipper"), draft(demo, **box(250, 75, 50, 2))
    Vehicle.objects.filter(pk="V-B").update(cargo_bay_length_m="2.499")
    response = shipper.post(URL, data)
    assert response.status_code == 200, response.data
    rows = response.data["scenarios"]
    assert [r["slots"][0]["eligible_count"] for r in rows] == [1, 1, 1]

    # 비교 당시에는 A만 가능했다. 등록 전 A의 치수가 사라지고 B가 1mm 길어졌다.
    Vehicle.objects.filter(pk="V-A").update(**NO_BAY)
    Vehicle.objects.filter(pk="V-B").update(cargo_bay_length_m="2.500")
    created = register(shipper, data["request"] | {"fare_krw": rows[2]["fare_krw"]})
    rid = created["request_id"]
    assert counts(shipper, rid) == [(1, [])]
    assert scalar("SELECT array_agg(driver_id) FROM offers WHERE request_id=%s", rid) == ["B"]
    assert scalar(
        "SELECT c.reason_codes FROM match_candidates c JOIN match_runs r USING(run_id)"
        " WHERE r.request_id=%s AND c.driver_id='A'", rid,
    ) == ["MISSING_DATA"]


def test_invalid_load_is_not_silently_dropped_from_comparison(login, demo, scalar):
    shipper, data = login("shipper"), draft(demo)
    before = snapshot(scalar)
    for invalid in (
        {"length_cm": "251", "height_cm": "50"},
        box(251, 100, 50, 2) | {"volume_m3": "2.51"},
        box(251, 100, 50, 0),
        box(250.01, 100, 50),
    ):
        payload = data["request"] | invalid
        assert shipper.post(URL, data | {"request": payload}).status_code == 400, invalid
        assert shipper.post(SLOTS, payload).status_code == 400, invalid
        assert shipper.post("/api/requests/", payload).status_code == 400, invalid
    assert snapshot(scalar) == before
