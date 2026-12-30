"""이슈 #31: 화물 치수와 부피의 저장 규칙, 시연 차량의 적재 부피."""

from datetime import datetime, time
from decimal import Decimal

import pytest
from django.db import IntegrityError, ProgrammingError, connection, transaction
from django.utils import timezone

ITEM = "FROM cargo_items WHERE request_id=%s AND revision=%s"


def execute(sql, *params):
    with connection.cursor() as cursor:
        cursor.execute(sql, params)


def row(sql, *params):
    with connection.cursor() as cursor:
        cursor.execute(sql, params)
        return cursor.fetchone()


def register(login, day, **extra):
    def at(hour):
        return timezone.make_aware(datetime.combine(day, time(hour))).isoformat()

    response = login("shipper").post("/api/requests/", {
        "origin_hub_id": "YI", "destination_hub_id": "HS", "required_type": "DRY", "cargo_category": "식품",
        "weight_kg": 500, "preferred_at": at(9), "latest_at": at(10), "fare_krw": 110000,
        "dispatch_mode": "DIRECT", **extra,
    })
    assert response.status_code == 201, response.data
    return response.data["request_id"]


def store_box(request_id, length, width, height, quantity, volume, total=None):
    """치수(m)와 부피를 항목에, 합계를 요청 차수에 한 트랜잭션으로 저장한다."""
    with transaction.atomic():
        execute("UPDATE cargo_items SET length_m=%s,width_m=%s,height_m=%s,quantity=%s,volume_m3=%s"
                " WHERE request_id=%s", length, width, height, quantity, volume, request_id)
        execute("UPDATE request_revisions SET volume_m3=%s WHERE request_id=%s", total or volume, request_id)


def test_box_size_and_total_volume_are_stored(login, demo):
    # 120 × 80 × 100cm 상자 3개 = 2.88m³
    request_id = register(login, demo)
    store_box(request_id, "1.2", "0.8", "1.0", 3, "2.88")
    assert row(f"SELECT length_m,width_m,height_m,quantity,volume_m3 {ITEM}", request_id, 1) == (
        Decimal("1.200"), Decimal("0.800"), Decimal("1.000"), 3, Decimal("2.8800"))


def test_total_volume_must_equal_sum_of_items(login, demo):
    request_id = register(login, demo)
    with pytest.raises(ProgrammingError, match="CARGO_TOTAL_MISMATCH"):
        store_box(request_id, "1.2", "0.8", "1.0", 3, "2.88", total="2.8801")


@pytest.mark.parametrize("size", [("0", "0.8", "1"), ("1.2", "-0.8", "1"), ("1.2", "0.8", "0.0004")])
def test_size_must_be_positive_after_rounding_to_mm(login, demo, size):
    request_id = register(login, demo)
    with pytest.raises(IntegrityError):
        store_box(request_id, *size, 1, "1")


def test_volume_below_four_decimals_is_refused(login, demo):
    # 3 × 3 × 3cm = 0.000027m³. 소수 넷째 자리에서 0이 되므로 서버가 올림하거나 입력 오류로 돌려줘야 한다.
    request_id = register(login, demo)
    with pytest.raises(IntegrityError):
        store_box(request_id, "0.03", "0.03", "0.03", 1, "0.000027", total="0.0001")


def test_size_is_kept_when_pickup_time_changes(login, demo):
    # AUTO로 등록하면 바로 기사를 조회해 화물을 고칠 수 없다. 저장을 마친 뒤 AUTO로 바꾼다.
    request_id = register(login, demo)
    store_box(request_id, "1.2", "0.8", "1.0", 3, "2.88")
    execute("UPDATE request_revisions SET dispatch_mode='AUTO' WHERE request_id=%s", request_id)
    execute("SELECT freight.begin_pickup_change(%s,'S1',1,"
            "(SELECT selected_pickup_at + interval '30 minutes' FROM request_revisions WHERE request_id=%s),'volume-1')",
            request_id, request_id)
    columns = "SELECT length_m,width_m,height_m,quantity,volume_m3"
    assert row(f"{columns} {ITEM}", request_id, 2) == row(f"{columns} {ITEM}", request_id, 1)


def test_volume_blocks_drivers_until_vehicle_volume_is_filled(login, demo):
    """적재 부피를 모르는 차량은 부피가 있는 화물을 받을 수 없다. 3.6m³ 차량에는 80%인 2.88m³까지 싣는다."""
    execute("UPDATE vehicles SET capacity_volume_m3=NULL WHERE vehicle_id='V-D3'")
    request_id = register(login, demo, volume_m3="2.88")
    d3 = login("d3")
    denied = d3.post(f"/api/calls/{request_id}/accept/")
    assert (denied.status_code, [r["code"] for r in denied.data["reasons"]]) == (422, ["MISSING_DATA"])
    execute("UPDATE vehicles SET capacity_volume_m3=3.6 WHERE vehicle_id='V-D3'")
    assert d3.post(f"/api/calls/{request_id}/accept/").status_code == 201


def test_auto_request_cannot_be_filled_after_registration(login, demo):
    """등록 직후 후보를 조회하므로 치수와 부피는 등록할 때 함께 저장해야 한다."""
    request_id = register(login, demo, dispatch_mode="AUTO")
    with pytest.raises(ProgrammingError, match="REVISION_IN_USE"):
        store_box(request_id, "1.2", "0.8", "1.0", 3, "2.88")


@pytest.mark.parametrize(
    ("box", "constraint"),
    [
        (("1.2", "0.8", "1.0", 3, "2.8801"), "cargo_volume_matches_size"),
        (("1.2", "0.8", "1.0", 3, None), "cargo_volume_matches_size"),
        (("1.2", None, None, 1, "1"), "cargo_size_complete"),
    ],
)
def test_size_and_volume_must_agree(login, demo, box, constraint):
    request_id = register(login, demo)
    with pytest.raises(IntegrityError, match=constraint):
        store_box(request_id, *box)


def test_demo_drivers_can_take_cargo_with_volume(login, demo, scalar):
    assert scalar("SELECT count(*) FROM vehicles WHERE capacity_volume_m3 IS NULL") == 0
    request_id = register(login, demo, volume_m3="2.88")
    assert login("d3").post(f"/api/calls/{request_id}/accept/").status_code == 201


def test_demo_vehicles_have_bay_size_close_to_their_volume(demo):
    """적재함 크기는 세 변이 모두 있고, 곱하면 등록한 적재 부피와 5% 안에서 맞는다."""
    with connection.cursor() as cursor:
        cursor.execute("SELECT vehicle_id,capacity_volume_m3,cargo_bay_length_m,cargo_bay_width_m,cargo_bay_height_m"
                       " FROM vehicles")
        vehicles = {key: (volume, size) for key, volume, *size in cursor.fetchall()}
    assert len(vehicles) == 8
    assert vehicles["V-D3"][1] == [Decimal("4.600"), Decimal("2.100"), Decimal("2.100")]
    for key, (volume, size) in vehicles.items():
        assert None not in size, key
        assert abs(size[0] * size[1] * size[2] / volume - 1) < Decimal("0.05"), key
