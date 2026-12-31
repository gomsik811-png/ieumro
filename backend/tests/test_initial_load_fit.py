"""#31. 같은 화물을 직접 배차와 자동 추천으로 각각 조회하고 실제 발송·수락까지 비교한다."""

import pytest

from dispatch.models import Availability, Driver, Vehicle

from .test_dispatch import at, codes
from .test_matching import answer, cards, find
from .test_slots import counts


def order(day, **cargo):
    """1042와 같은 냉장 800kg. 11시에는 기사 A, B 모두 상차 가능하다."""
    return {
        "origin_hub_id": "DJ",
        "destination_hub_id": "BS",
        "required_type": "COLD",
        "cargo_category": "냉장 식품",
        "weight_kg": 800,
        "preferred_at": at(day, 11).isoformat(),
        "latest_at": at(day, 11).isoformat(),
        "fare_krw": 312000,
        "dispatch_mode": "AUTO",
        **cargo,
    }


def register(shipper, body):
    response = shipper.post("/api/requests/", body)
    assert response.status_code == 201, response.data
    return response.data


def box(length, width, height, quantity=1):
    return {"length_cm": str(length), "width_cm": str(width), "height_cm": str(height), "quantity": quantity}


NO_BAY = dict.fromkeys(("cargo_bay_length_m", "cargo_bay_width_m", "cargo_bay_height_m"))


@pytest.mark.parametrize(
    ("cargo", "vehicle", "distance", "reasons"),
    [
        ({"volume_m3": "4.7999"}, {}, 4, []),
        ({"volume_m3": "4.8000"}, {}, 4, []),
        ({"volume_m3": "4.8001"}, {}, 4, ["CAPACITY"]),
        ({"volume_m3": "5.0000"}, {}, 4, ["CAPACITY"]),
        ({"volume_m3": "6.0000"}, {}, 4, ["CAPACITY"]),
        ({"volume_m3": "6.0001"}, {}, 4, ["CAPACITY"]),
        (box(100, 250, 100), {}, 4, []),
        (box(100, 251, 100), {}, 4, ["CARGO_DIMENSIONS"]),
        (box(100, 100, 161), {}, 4, ["CARGO_DIMENSIONS"]),
        (box(100, 100, 100), NO_BAY, 4, ["MISSING_DATA"]),
        ({"volume_m3": "2"}, {}, 30, []),
        ({"volume_m3": "2"}, {}, "30.001", ["DISTANCE_LIMIT"]),
        ({"volume_m3": "2"}, NO_BAY, 4, []),
        ({"volume_m3": "2"}, {"capacity_volume_m3": None}, 4, ["MISSING_DATA"]),
        (box(100, 150, 160, 2), {}, 4, []),
        (box(160, 90, 100, 2), {}, 4, ["CARGO_DIMENSIONS"]),
        (box(160, 90, 100, 1), {}, 4, []),
        (box(250, 100, 50, 2), {}, 4, ["CARGO_PLACEMENT_REVIEW"]),
        (box(250, 75, 50, 2), {}, 4, []),
        (box(100, 150, 160, 3), {}, 4, ["CAPACITY"]),
        (box(100, 150, 160.1, 2), {}, 4, ["CAPACITY", "CARGO_DIMENSIONS"]),
    ],
)
def test_same_load_in_preview_publication_and_direct_accept(login, demo, scalar, cargo, vehicle, distance, reasons):
    # 다른 차량의 사유가 대표값을 바꾸지 않도록 기사 A(6㎥, 250×150×160cm)만 남긴다.
    Driver.objects.exclude(pk="A").update(approval_status="SUSPENDED")
    if vehicle:
        Vehicle.objects.filter(pk="V-A").update(**vehicle)
    Availability.objects.filter(driver_id="A").update(deadhead_km=distance)
    shipper, driver = login("shipper"), login("a")
    body = order(demo, **cargo)
    expected = [(int(not reasons), reasons[:1])]

    preview = shipper.post("/api/requests/slots/preview/", body)
    assert preview.status_code == 200, preview.data
    assert [(s["eligible_count"], s["reason_codes"]) for s in preview.data["slots"]] == expected
    auto = register(shipper, body)
    rid = auto["request_id"]
    assert counts(shipper, rid) == expected
    assert auto["status"] == ("ON_HOLD" if reasons else "OFFERING")
    if reasons:
        assert auto["hold"]["reason_codes"] == reasons[:1]
    assert scalar(
        "SELECT c.reason_codes FROM match_candidates c JOIN match_runs m USING(run_id)"
        " WHERE m.request_id=%s AND c.driver_id='A'", rid
    ) == reasons
    assert scalar("SELECT count(*) FROM offers WHERE request_id=%s", rid) == int(not reasons)

    direct = register(shipper, {**body, "dispatch_mode": "DIRECT"})["request_id"]
    call = next(c for c in driver.get("/api/calls/").data if c["request_id"] == direct)
    assert (call["can_accept"], [r["code"] for r in call["reasons"]]) == (not reasons, reasons)
    result = driver.post(f"/api/calls/{direct}/accept/")
    assert result.status_code == (422 if reasons else 201), result.data
    if reasons:
        assert codes(result) == reasons
        assert scalar("SELECT count(*) FROM assignments") == scalar("SELECT count(*) FROM contracts") == 0


def test_rematch_keeps_dimensions_and_checks_each_vehicle(login, demo, scalar):
    # 10:30에 도착할 수 있는 A는 적재함이 1mm 짧다. 11:00으로 변경해도 B에게만 발송해야 한다.
    Vehicle.objects.filter(pk="V-A").update(cargo_bay_length_m="2.499")
    shipper = login("shipper")
    body = order(demo, preferred_at=at(demo, 10).isoformat(), **box(100, 250, 100))
    rid = register(shipper, body)["request_id"]
    assert [n for n, _ in counts(shipper, rid)] == [0, 0, 1]
    for _ in range(2):
        moved = find(shipper, rid, pickup_at=at(demo, 11).isoformat(), submission="load-retry")
        assert moved.status_code == 200, moved.data
        assert (moved.data["revision"], moved.data["status"]) == (2, "OFFERING")
    assert scalar("SELECT array_agg(driver_id) FROM offers WHERE request_id=%s", rid) == ["B"]
    assert scalar(
        "SELECT c.reason_codes FROM match_candidates c JOIN match_runs m USING(run_id)"
        " WHERE m.request_id=%s AND m.revision=2 AND c.driver_id='A'", rid
    ) == ["CARGO_DIMENSIONS"]


@pytest.mark.parametrize("change", [{"capacity_volume_m3": "5.9999"}, {"cargo_bay_height_m": "1.599"},
                                    {"cargo_bay_length_m": "1.999"}, NO_BAY])
def test_accept_rechecks_changed_vehicle_and_preserves_other_offer(login, demo, scalar, change):
    shipper, a, b = login("shipper"), login("a"), login("b")
    rid = register(shipper, order(demo, **box(100, 150, 160, 2)))["request_id"]
    first = cards(b)[0]
    assert first["request_id"] == rid
    # 차량 편집 API의 즉시 갱신을 거치지 않고, 이미 열린 제안을 수락하는 순간 재검사하는지 확인한다.
    Vehicle.objects.filter(pk="V-B").update(**change)
    for _ in range(2):
        refused = answer(b, first)
        assert refused.status_code == 409, refused.data
        assert refused.data["code"] == "INELIGIBLE"
    assert scalar("SELECT count(*) FROM assignments") == scalar("SELECT count(*) FROM contracts") == 0
    second = cards(a)[0]
    assert second["request_id"] == rid
    accepted, retry = answer(a, second), answer(a, second)
    assert (accepted.status_code, retry.status_code) == (201, 200)
    assert accepted.data["assignment_id"] == retry.data["assignment_id"]
    assert scalar("SELECT count(*) FROM assignments") == scalar("SELECT count(*) FROM contracts") == 1
