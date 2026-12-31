"""화물 크기로 부피를 계산하고, 기사가 차량의 적재 부피를 등록한다."""

from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from threading import Barrier

import pytest
from django.db import connection

from dispatch.models import Availability, Vehicle

from .test_dispatch import at, codes, new_request

SIZE = {"length_cm": "120", "width_cm": "100", "height_cm": "150"}
ITEM = "FROM cargo_items WHERE request_id=%s ORDER BY revision DESC LIMIT 1"


def register(client, day, **vehicle):
    return client.post(
        "/api/driver/availability/",
        {
            "vehicle": {"plate_no": "80바1234", "vehicle_type": "DRY", "capacity_kg": 3000, **vehicle},
            "origin_hub_id": "YI",
            "destination_hub_id": "HS",
            "available_from": at(day, 8).isoformat(),
            "available_to": at(day, 12).isoformat(),
            "deadhead_km": 6,
            "approach_min": 15,
        },
    )


def test_volume_is_calculated_and_size_is_saved(login, demo, scalar):
    response = new_request(login("shipper"), demo, **SIZE, quantity=4)
    assert response.status_code == 201, response.data
    rid = response.data["request_id"]
    assert response.data["volume_m3"] == "7.2000"
    saved = [scalar(f"SELECT {column} {ITEM}", rid) for column in ("length_m", "width_m", "height_m", "quantity")]
    assert saved == [Decimal("1.2"), 1, Decimal("1.5"), 4]
    assert scalar(f"SELECT volume_m3 {ITEM}", rid) == Decimal("7.2")
    # 무게는 품목 전체의 값이라 수량을 곱하지 않는다.
    assert scalar(f"SELECT weight_kg {ITEM}", rid) == 500


@pytest.mark.parametrize(
    ("size", "volume"),
    [
        ({"length_cm": "0.1", "width_cm": "0.1", "height_cm": "0.1"}, "0.0001"),
        ({"length_cm": "33.3", "width_cm": "33.3", "height_cm": "33.3"}, "0.0370"),
    ],
)
def test_small_volume_is_rounded_up(login, demo, size, volume):
    assert new_request(login("shipper"), demo, **size).data["volume_m3"] == volume


def test_volume_only_and_neither_still_work(login, demo, scalar):
    shipper = login("shipper")
    direct = new_request(shipper, demo, volume_m3="3.5").data
    assert direct["volume_m3"] == "3.5000"
    assert scalar(f"SELECT length_m {ITEM}", direct["request_id"]) is None
    assert new_request(shipper, demo).data["volume_m3"] is None


@pytest.mark.parametrize(
    ("extra", "fields"),
    [
        ({"length_cm": "120"}, {"width_cm", "height_cm"}),
        ({**SIZE, "volume_m3": "1"}, {"volume_m3"}),
        ({**SIZE, "height_cm": "0"}, {"height_cm"}),
        ({**SIZE, "quantity": 0}, {"quantity"}),
        ({"length_cm": "99999", "width_cm": "99999", "height_cm": "99999", "quantity": 10_000}, {"quantity"}),
    ],
)
def test_wrong_size_is_refused(login, demo, scalar, extra, fields):
    before = scalar("SELECT count(*) FROM requests")
    response = new_request(login("shipper"), demo, **extra)
    assert (response.status_code, response.data["code"]) == (400, "INVALID_INPUT")
    assert set(response.data["fields"]) == fields
    assert scalar("SELECT count(*) FROM requests") == before


def test_preview_and_rematch_use_the_size(login, demo, scalar):
    # 두 차량의 바닥 치수는 4개를 나란히 놓을 수 있도록 맞춰 부피 차이만 비교한다.
    Vehicle.objects.filter(pk="V-A").update(capacity_volume_m3=9, cargo_bay_length_m=4.8)
    Vehicle.objects.filter(pk="V-B").update(capacity_volume_m3=7, cargo_bay_length_m=4.8)
    shipper = login("shipper")
    cold = {
        "origin_hub_id": "DJ", "destination_hub_id": "BS", "required_type": "COLD", "weight_kg": 800,
        "preferred_at": at(demo, 10).isoformat(), "latest_at": at(demo, 11).isoformat(),
        "dispatch_mode": "AUTO", **SIZE, "quantity": 4,
    }  # fmt: skip
    body = {"cargo_category": "식품", "fare_krw": 312000, **cold}
    preview = shipper.post("/api/requests/slots/preview/", body)
    assert preview.status_code == 200, preview.data
    # 7.2m³는 A(9m³의 80%)에만 실린다. B는 5.6m³까지 허용된다.
    assert [slot["eligible_count"] for slot in preview.data["slots"]] == [0, 1, 1]
    rid = new_request(shipper, demo, **cold).data["request_id"]
    moved = shipper.post(
        f"/api/requests/{rid}/matchings/",
        {"expected_revision": 1, "pickup_at": at(demo, 10, 30).isoformat(), "submission_id": "size"},
    )
    assert (moved.data["status"], moved.data["revision"], moved.data["volume_m3"]) == ("OFFERING", 2, "7.2000")
    assert scalar(f"SELECT quantity {ITEM}", rid) == 4
    assert scalar(f"SELECT length_m {ITEM}", rid) == Decimal("1.2")


@pytest.mark.parametrize(("capacity", "status"), [(None, 422), ("8.9999", 422), ("9", 201)])
def test_driver_registers_vehicle_volume(login, demo, capacity, status):
    """화물 7.2m³는 적재 부피의 80%가 7.2m³인 9m³ 차량부터 실을 수 있다."""
    d3 = login("d3")
    vehicle = BAY if capacity is None else {**BAY, "capacity_volume_m3": capacity}
    # 시연 자료의 근무와 섞이지 않게 D3의 원래 근무를 지운다.
    Availability.objects.filter(driver_id="D3").delete()
    created = register(d3, demo, **vehicle)
    assert created.status_code == 201, created.data
    rid = new_request(login("shipper"), demo, **SIZE, quantity=4).data["request_id"]
    response = d3.post(f"/api/calls/{rid}/accept/")
    assert response.status_code == status, response.data
    if status == 422:
        assert codes(response) == (["MISSING_DATA"] if capacity is None else ["CAPACITY"])


def test_volume_of_a_known_vehicle_can_be_filled_once(login, demo):
    d3 = login("d3")
    assert register(d3, demo).data["vehicle"]["capacity_volume_m3"] is None
    assert register(d3, demo, capacity_volume_m3="16").data["vehicle"]["capacity_volume_m3"] == "16.0000"
    assert register(d3, demo).data["vehicle"]["capacity_volume_m3"] == "16.0000"
    assert register(d3, demo, capacity_volume_m3="20").data["code"] == "VEHICLE_MISMATCH"
    assert register(login("d1"), demo, capacity_volume_m3="16").data["code"] == "VEHICLE_MISMATCH"


BAY = {"cargo_bay_length_m": "4.2", "cargo_bay_width_m": "1.8", "cargo_bay_height_m": "1.805"}


def test_driver_registers_cargo_bay_size(login, demo, scalar):
    d3 = login("d3")
    created = register(d3, demo, **BAY)
    assert created.status_code == 201, created.data
    saved = {"cargo_bay_length_m": "4.200", "cargo_bay_width_m": "1.800", "cargo_bay_height_m": "1.805"}
    assert saved.items() <= created.data["vehicle"].items()
    # 시연 일정도 같은 시각에 시작할 수 있으므로 방금 저장한 일정 번호로 대조한다.
    schedule = next(row for row in d3.get("/api/driver/availability/").data
                    if row["availability_id"] == created.data["availability_id"])
    assert saved.items() <= schedule["vehicle"].items()
    for name, value in saved.items():
        assert scalar(f"SELECT {name} FROM vehicles WHERE plate_no=%s", "80바1234") == Decimal(value)


@pytest.mark.parametrize(
    ("size", "reasons"),
    [
        ((420, 180, 180.5), []),  # 적재함과 같은 크기
        ((180, 420, 180.5), []),  # 바닥에서 돌리면 들어간다
        ((420.1, 100, 100), ["CARGO_DIMENSIONS"]),
        ((200, 180.1, 100), ["CARGO_DIMENSIONS"]),
        ((100, 100, 180.6), ["CARGO_DIMENSIONS"]),  # 눕히지 않는다
    ],
)
def test_cargo_must_fit_the_bay(login, demo, scalar, size, reasons):
    Availability.objects.filter(driver_id="D3").delete()
    d3 = login("d3")
    assert register(d3, demo, **BAY, capacity_volume_m3="100").status_code == 201
    cargo = dict(zip(SIZE, map(str, size), strict=True))
    rid = new_request(login("shipper"), demo, **cargo).data["request_id"]
    call = next(c for c in d3.get("/api/calls/").data if c["request_id"] == rid)
    assert ([r["code"] for r in call["reasons"]], call["can_accept"]) == (reasons, not reasons)
    response = d3.post(f"/api/calls/{rid}/accept/")
    assert response.status_code == (422 if reasons else 201), response.data
    if reasons:
        assert codes(response) == reasons
        assert scalar("SELECT reason_codes FROM match_candidates WHERE driver_id='D3'") == reasons


def test_bay_size_is_needed_only_when_cargo_has_a_size(login, demo):
    Availability.objects.filter(driver_id="D3").delete()
    d3, shipper = login("d3"), login("shipper")
    assert register(d3, demo, capacity_volume_m3="100").status_code == 201
    sized = new_request(shipper, demo, **SIZE).data["request_id"]
    refused = d3.post(f"/api/calls/{sized}/accept/")
    assert (refused.status_code, codes(refused)) == (422, ["MISSING_DATA"])
    volume_only = new_request(shipper, demo, volume_m3="1.8").data["request_id"]
    assert d3.post(f"/api/calls/{volume_only}/accept/").status_code == 201


def test_bay_size_of_a_known_vehicle_can_be_filled_once(login, demo):
    d3 = login("d3")
    assert register(d3, demo, capacity_volume_m3="13").data["vehicle"]["cargo_bay_length_m"] is None
    filled = register(d3, demo, **BAY).data["vehicle"]
    assert (filled["cargo_bay_length_m"], filled["capacity_volume_m3"]) == ("4.200", "13.0000")
    assert register(d3, demo).data["vehicle"]["cargo_bay_length_m"] == "4.200"
    changed = register(d3, demo, **{**BAY, "cargo_bay_width_m": "2"})
    assert (changed.status_code, changed.data["code"]) == (409, "VEHICLE_MISMATCH")
    assert register(login("d1"), demo, **BAY).data["code"] == "VEHICLE_MISMATCH"


@pytest.mark.parametrize(
    ("bay", "fields"),
    [
        ({"cargo_bay_length_m": "4.2"}, {"cargo_bay_width_m", "cargo_bay_height_m"}),
        ({**BAY, "cargo_bay_height_m": None}, {"cargo_bay_height_m"}),
        ({**BAY, "cargo_bay_width_m": "0"}, {"cargo_bay_width_m"}),
        ({**BAY, "cargo_bay_length_m": "420"}, {"cargo_bay_length_m"}),
    ],
)
def test_wrong_bay_size_is_refused(login, demo, bay, fields):
    before = Vehicle.objects.count()
    response = register(login("d3"), demo, **bay)
    assert (response.status_code, response.data["code"]) == (400, "INVALID_INPUT")
    errors = response.data["fields"]
    assert set(errors.get("vehicle", errors)) == fields
    assert Vehicle.objects.count() == before


@pytest.mark.parametrize("attempt", range(5))
def test_two_registrations_at_once_do_not_overwrite_the_size(login, demo, scalar, attempt):
    d3 = login("d3")
    register(d3, demo)
    barrier = Barrier(2)

    def run(length):
        try:
            barrier.wait(timeout=10)
            return register(d3, demo, **{**BAY, "cargo_bay_length_m": length})
        finally:
            connection.close()

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(run, ["4.2", "6"]))
    assert sorted(r.status_code for r in results) == [201, 409]
    kept = next(r for r in results if r.status_code == 201).data["vehicle"]["cargo_bay_length_m"]
    assert scalar("SELECT cargo_bay_length_m FROM vehicles WHERE plate_no=%s", "80바1234") == Decimal(kept)
