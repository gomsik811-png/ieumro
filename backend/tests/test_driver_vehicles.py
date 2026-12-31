"""내 차량 등록·수정(이슈 #57). 내 차량인지는 일정이 아니라 driver_vehicles로 판단한다."""

import pytest
from rest_framework.test import APIClient

from dispatch.models import BodyType, DriverVehicle, TonnageClass, Vehicle

from .test_dispatch import ACCEPT, at, race
from .test_matching import answer, cards, clock, find  # noqa: F401
from .test_schedule_api import LIST as SCHEDULES
from .test_schedule_api import Send, body, finish

LIST = "/api/driver/vehicles/"
D3 = f"{LIST}V-D3/"
NEW = {"plate_no": "99가9999", "body_type": "CARGO", "tonnage_class": "T5", "vehicle_type": "DRY", "capacity_kg": 5000}
BAY = {"cargo_bay_length_m": "6.200", "cargo_bay_width_m": "2.300", "cargo_bay_height_m": "2.300"}
DOOR = {"door_width_m": "2.200", "door_height_m": "2.100"}


def codes(client):
    data = client.get("/api/vehicle-codes/").data
    return [[row["code"] for row in data[key]] for key in ("body_types", "tonnage_classes")]


def test_code_list_is_ordered_and_hides_unused(login, request):
    shipper = login("shipper")
    assert codes(shipper) == [
        ["CARGO", "TARP", "BOX", "WING", "TRAILER"],
        ["T0_5", "T1", "T1_4", "T2_5", "T3_5", "T5", "T11"],
    ]
    assert shipper.get("/api/vehicle-codes/").data["body_types"][0] == {"code": "CARGO", "name": "카고"}
    # seed_demo는 코드표를 보존하므로 다른 시험에서 같은 코드를 다시 쓸 수 있게 복원한다.
    request.addfinalizer(lambda: BodyType.objects.filter(pk__in=["TARP", "WING"]).update(active=True))
    request.addfinalizer(lambda: TonnageClass.objects.filter(pk="T11").update(active=True))
    BodyType.objects.filter(pk="TARP").update(active=False)
    TonnageClass.objects.filter(pk="T11").update(active=False)
    assert codes(login("d3")) == [["CARGO", "BOX", "WING", "TRAILER"], ["T0_5", "T1", "T1_4", "T2_5", "T3_5", "T5"]]
    d3 = login("d3")
    assert set(d3.post(LIST, {**NEW, "body_type": "TARP"}).data["fields"]) == {"body_type"}
    # 이미 쓰던 코드는 숨긴 뒤에도 그대로 보낼 수 있다.
    BodyType.objects.filter(pk="WING").update(active=False)
    assert d3.patch(D3, {"body_type": "WING", "capacity_kg": 2900}).status_code == 200


def test_two_vehicles_and_a_schedule_with_a_new_one(login, demo):
    d3 = login("d3")
    made = d3.post(LIST, {**NEW, **BAY, **DOOR, "plate_no": " 99가9999 "})
    assert made.status_code == 201, made.data
    vehicle_id = made.data["vehicle_id"]
    assert made.data == {"vehicle_id": vehicle_id, **NEW, "capacity_volume_m3": None, **BAY, **DOOR}
    rows = d3.get(LIST).data
    assert [row["vehicle_id"] for row in rows] == ["V-D3", vehicle_id]
    assert (rows[0]["body_type"], rows[0]["tonnage_class"], rows[1]) == ("WING", "T3_5", made.data)
    schedule = d3.post(SCHEDULES, body(demo, vehicle_id=vehicle_id))
    assert schedule.status_code == 201, schedule.data
    assert schedule.data["vehicle"]["vehicle_id"] == vehicle_id
    assert len(d3.get(LIST).data) == 2


def test_plate_belongs_to_the_first_driver(login, demo):
    d3, d1 = login("d3"), login("d1")
    vehicle_id = d3.post(LIST, NEW).data["vehicle_id"]  # 일정에는 아직 쓰지 않았다.
    whole = {k: v for k, v in NEW.items() if k not in ("body_type", "tonnage_class")}
    for response in (
        d1.post(LIST, NEW),
        d3.post(LIST, NEW),
        d1.post(SCHEDULES, body(demo, vehicle=whole)),
        d1.patch(f"{LIST}V-D1/", {"plate_no": NEW["plate_no"]}),
    ):
        assert (response.status_code, response.data["code"]) == (409, "VEHICLE_MISMATCH"), response.data
    assert d1.post(SCHEDULES, body(demo, vehicle_id=vehicle_id)).status_code == 400
    for path in (vehicle_id, "nothing"):
        missing = d1.patch(f"{LIST}{path}/", {"capacity_kg": 1})
        assert (missing.status_code, missing.data["code"]) == (404, "VEHICLE_NOT_FOUND")
    # 기사가 목록에서 뺀 차량은 내 차량으로 쓰지 않지만, 다른 기사가 가져갈 수도 없다.
    DriverVehicle.objects.filter(vehicle_id=vehicle_id).update(active=False)
    assert [row["vehicle_id"] for row in d3.get(LIST).data] == ["V-D3"]
    assert d3.patch(f"{LIST}{vehicle_id}/", {"capacity_kg": 1}).status_code == 404
    assert d3.post(SCHEDULES, body(demo, vehicle_id=vehicle_id)).status_code == 400
    assert d1.post(SCHEDULES, body(demo, vehicle=whole)).data["code"] == "VEHICLE_MISMATCH"


@pytest.mark.parametrize("attempt", range(3))
def test_same_plate_at_the_same_time(login, scalar, attempt):
    d3, d1 = login("d3"), login("d1")
    results = race([(Send(client.post, NEW), LIST) for client in (d3, d1, d3)])
    assert sorted(r.status_code for r in results) == [201, 409, 409], [r.data for r in results]
    assert scalar("SELECT count(*) FROM vehicles WHERE plate_no='99가9999'") == 1
    # 이미 있는 두 차량을 같은 번호로 동시에 고친다.
    results = race([(Send(c.patch, {"plate_no": "11나1111"}), f"{LIST}{v}/") for c, v in ((d3, "V-D3"), (d1, "V-D1"))])
    assert sorted(r.status_code for r in results) == [200, 409], [r.data for r in results]


@pytest.mark.parametrize(
    ("change", "fields"),
    [({"body_type": "UNKNOWN"}, {"body_type"}), ({"tonnage_class": None}, {"tonnage_class"}),
     ({"capacity_kg": 0}, {"capacity_kg"}), ({"vehicle_type": None}, {"vehicle_type"}), ({"plate_no": "  "}, {"plate_no"}),
     ({"cargo_bay_length_m": "6"}, {"cargo_bay_width_m", "cargo_bay_height_m"}),
     ({"door_width_m": "2"}, {"door_height_m"}), ({"cargo_bay_length_m": "31"}, {"cargo_bay_length_m"})],
)  # fmt: skip
def test_wrong_values_are_refused(login, change, fields):
    d3 = login("d3")
    Vehicle.objects.filter(pk="V-D3").update(**dict.fromkeys((*BAY, *DOOR)))
    before = d3.get(LIST).data
    for response in (d3.post(LIST, {**NEW, **change}), d3.patch(D3, change)):
        assert (response.status_code, response.data["code"]) == (400, "INVALID_INPUT")
        assert set(response.data["fields"]) == fields
    assert d3.get(LIST).data == before


def test_required_values_on_create(login):
    assert set(login("d3").post(LIST, {}).data["fields"]) == set(NEW)


def test_edit_changes_only_what_was_sent(login):
    d3 = login("d3")
    full = d3.patch(D3, {**BAY, "capacity_volume_m3": "20"})
    assert full.status_code == 200, full.data
    longer = d3.patch(D3, {"cargo_bay_length_m": "6.5", "body_type": "BOX"}).data
    assert {k: v for k, v in longer.items() if full.data[k] != v} == {"cargo_bay_length_m": "6.500", "body_type": "BOX"}
    half = d3.patch(D3, {"cargo_bay_length_m": None})
    assert (half.status_code, set(half.data["fields"])) == (400, {"cargo_bay_length_m"})
    cleared = d3.patch(D3, {**dict.fromkeys(BAY), "capacity_volume_m3": None}).data
    assert {cleared[k] for k in (*BAY, "capacity_volume_m3")} == {None}
    assert d3.patch(D3, {}).data == cleared == d3.get(LIST).data[0]
    # 화면은 번호를 뺀 모든 값을 그대로 다시 보낸다.
    assert d3.patch(D3, {k: v for k, v in cleared.items() if k != "vehicle_id"}).data == cleared


def test_vehicle_in_use_is_locked_until_the_trip_ends(login):
    d3, shipper = login("d3"), login("shipper")
    assignment_id = d3.post(ACCEPT).data["assignment_id"]
    contract = d3.get(f"/api/assignments/{assignment_id}/contract/").data
    blocked = d3.patch(D3, {"plate_no": "11나1111"})
    assert (blocked.status_code, blocked.data["code"]) == (409, "VEHICLE_IN_USE")
    finish(d3, shipper, assignment_id)
    assert d3.patch(D3, {"plate_no": "11나1111"}).status_code == 200
    after = d3.get(f"/api/assignments/{assignment_id}/contract/").data
    assert after["terms"] == contract["terms"]  # 계약서에는 그때의 차량번호가 남는다.


@pytest.mark.parametrize("attempt", range(3))
def test_accept_and_edit_at_the_same_time(login, attempt):
    """수정이 먼저면 작아진 차로 받을 수 없고, 수락이 먼저면 고칠 수 없다."""
    d3 = login("d3")
    accepted, edited = race([(d3, ACCEPT), (Send(d3.patch, {"capacity_kg": 1}), D3)])
    assert (accepted.status_code, edited.status_code) in {(201, 409), (422, 200)}, (accepted.data, edited.data)


def test_shared_vehicle_cannot_be_edited(login):
    DriverVehicle.objects.create(driver_id="D1", vehicle_id="V-D3")
    blocked = login("d3").patch(D3, {"capacity_kg": 1})
    assert (blocked.status_code, blocked.data["code"]) == (409, "VEHICLE_MISMATCH")


def test_edit_rechecks_received_offers(login, demo, clock, scalar):  # noqa: F811
    b = login("b")
    find(login("shipper"), pickup_at=at(demo, 11).isoformat())
    card = cards(b)[0]
    assert b.patch(f"{LIST}V-B/", {"plate_no": "11나1111"}).status_code == 200
    assert [c["offer_id"] for c in cards(b)] == [card["offer_id"]]  # 조건이 그대로면 콜도 그대로다.
    assert b.patch(f"{LIST}V-B/", {"capacity_kg": 1}).status_code == 200
    assert scalar("SELECT cancel_reason FROM offers WHERE offer_id=%s", card["offer_id"]) == "INELIGIBLE"
    assert cards(b) == [] and answer(b, card).data["code"] == "INELIGIBLE"


def test_vehicles_are_for_drivers(login):
    assert login("shipper").get(LIST).status_code == 403
    assert APIClient().get("/api/vehicle-codes/").status_code == 401
