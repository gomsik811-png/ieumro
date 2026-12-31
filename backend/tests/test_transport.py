"""운송 단계의 시각, 배송 마감 검사, 함께 실은 화물의 운행 완료, 로그인 시각 오차."""

from datetime import timedelta

import pytest
from django.contrib.auth.models import User
from django.db import connection, transaction
from django.utils import timezone
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import AccessToken

from dispatch import services
from dispatch.models import Assignment, Request, Trip

from .test_dispatch import ACCEPT, at, confirm_receipt, new_request, race


def sign(driver, shipper, assignment_id):
    base = f"/api/assignments/{assignment_id}"
    sha = {"content_sha256": driver.get(f"{base}/contract/").data["content_sha256"]}
    for client in (driver, shipper):
        assert client.post(f"{base}/contract/sign/", sha).status_code == 200
    return base


def move(driver, base, *statuses):
    for status in statuses:
        if status == "COMPLETED":
            confirm_receipt(base)
        response = driver.post(f"{base}/status/", {"status": status})
        assert response.status_code == 200, response.data
    return response.data


def test_each_step_keeps_its_time(login):
    d3, shipper = login("d3"), login("shipper")
    created = d3.post(ACCEPT).data
    names = ("loaded_at", "in_transit_at", "completed_at")
    assert [created[n] for n in names] == [None, None, None]
    base = sign(d3, shipper, created["assignment_id"])
    loaded = move(d3, base, "LOADED")
    assert loaded["loaded_at"] and loaded["in_transit_at"] is None
    assert move(d3, base, "LOADED")["loaded_at"] == loaded["loaded_at"]  # 다시 눌러도 처음 시각
    done = move(d3, base, "IN_TRANSIT", "COMPLETED")
    assert done["loaded_at"] == loaded["loaded_at"]
    assert done["loaded_at"] <= done["in_transit_at"] <= done["completed_at"]
    assert [shipper.get(f"{base}/").data[n] for n in names] == [done[n] for n in names]


def test_clock_correction_does_not_reverse_the_steps(login, monkeypatch):
    d3, shipper = login("d3"), login("shipper")
    base = sign(d3, shipper, d3.post(ACCEPT).data["assignment_id"])
    loaded = move(d3, base, "LOADED")["loaded_at"]
    monkeypatch.setattr(services, "db_now", lambda: timezone.now() - timedelta(minutes=1))
    done = move(d3, base, "IN_TRANSIT", "COMPLETED")
    assert loaded == done["in_transit_at"] == done["completed_at"]


def test_deadline_before_expected_unload_is_refused(login, demo):
    shipper = login("shipper")
    count = Request.objects.count()
    # 09:00 상차, 상차 15 + 주행 80 + 하차 15분이면 10:50에 하차한다.
    early = new_request(shipper, demo, delivery_deadline_at=at(demo, 10, 49).isoformat())
    assert (early.status_code, early.data["code"]) == (400, "INVALID_INPUT")
    assert set(early.data["fields"]) == {"delivery_deadline_at"}
    assert Request.objects.count() == count
    assert new_request(shipper, demo, delivery_deadline_at=at(demo, 10, 50).isoformat()).status_code == 201
    longer = new_request(shipper, demo, delivery_deadline_at=at(demo, 10, 50).isoformat(), unload_min=16)
    assert longer.status_code == 400


@pytest.fixture
def shared_trip(login, demo, monkeypatch):
    """한 운행에 실은 화물 두 건. 별개 수락을 한 운행으로 옮겨 인수 상태를 시험한다."""
    from dispatch.initial_schedule import LANES
    # 두 번째 화물은 첫 하차지에서 출발하도록 구성한다. 55km 공차 복귀로는 30km 제한을 넘는다.
    # 이 시험에서만 귀환 운송 구간의 시연 거리·시간을 명시한다. 실제 도로 API의 응답은 아니다.
    monkeypatch.setitem(LANES, ("HS", "YI"), (55, 80))
    d3, shipper = login("d3"), login("shipper")
    first = d3.post(ACCEPT).data
    with connection.cursor() as cursor:
        cursor.execute("UPDATE driver_availability SET origin_hub_id='HS', destination_hub_id='YI', "
                       "available_to=available_to+interval '6 hours' WHERE driver_id='D3'")
    second = new_request(shipper, demo, origin_hub_id="HS", destination_hub_id="YI",
                         preferred_at=at(demo, 13).isoformat(), latest_at=at(demo, 13).isoformat())
    second = d3.post(f"/api/calls/{second.data['request_id']}/accept/")
    assert second.status_code == 201, second.data
    trip_id, moved = first["trip_id"], second.data["assignment_id"]
    guarded = ("route_revisions", "trips", "trip_stop_actions")  # 확정된 경로를 고치지 못하게 막는 트리거
    with transaction.atomic(), connection.cursor() as cursor:
        for table in guarded:
            cursor.execute(f"ALTER TABLE {table} DISABLE TRIGGER USER")
        cursor.execute(
            "INSERT INTO route_revisions(trip_id,route_revision,route_source,confirmed) VALUES (%s,2,'DEMO',true)",
            [trip_id],
        )
        cursor.execute("UPDATE trips SET current_route_revision=2 WHERE trip_id=%s", [trip_id])
        cursor.execute(
            "DELETE FROM trip_stop_actions WHERE request_id=(SELECT request_id FROM assignments WHERE assignment_id=%s)",
            [moved],
        )
        cursor.execute("DELETE FROM trip_orders WHERE assignment_id=%s", [moved])
        cursor.execute("UPDATE assignments SET trip_id=%s,joined_revision=2 WHERE assignment_id=%s", [trip_id, moved])
        cursor.execute(
            "INSERT INTO trip_orders(trip_id,request_id,request_revision,assignment_id)"
            " SELECT trip_id,request_id,request_revision,assignment_id FROM assignments WHERE assignment_id=%s",
            [moved],
        )
        cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
        for table in guarded:
            cursor.execute(f"ALTER TABLE {table} ENABLE TRIGGER USER")
    assert Assignment.objects.filter(trip=trip_id).count() == 2
    bases = [sign(d3, shipper, x) for x in (first["assignment_id"], moved)]
    return d3, trip_id, bases


def test_trip_ends_after_the_last_cargo(shared_trip):
    d3, trip_id, (first, second) = shared_trip
    status = lambda: Trip.objects.get(pk=trip_id).status  # noqa: E731
    move(d3, first, "LOADED", "IN_TRANSIT", "COMPLETED")
    assert status() == "IN_TRANSIT"
    move(d3, second, "LOADED", "IN_TRANSIT")
    assert status() == "IN_TRANSIT"
    move(d3, second, "COMPLETED")
    assert status() == "COMPLETED"


@pytest.mark.parametrize("attempt", range(3))
def test_trip_ends_when_both_are_unloaded_at_once(shared_trip, attempt):
    d3, trip_id, bases = shared_trip

    class Unload:
        """race()는 주소만 보내므로 본문을 묶는다."""

        def post(self, url):
            return d3.post(url, {"status": "COMPLETED"})

    for base in bases:
        move(d3, base, "LOADED", "IN_TRANSIT")
        confirm_receipt(base)
    results = race([(Unload(), f"{base}/status/") for base in bases])
    assert [r.status_code for r in results] == [200, 200]
    assert Trip.objects.get(pk=trip_id).status == "COMPLETED"


@pytest.mark.parametrize(("seconds", "status"), [(5, 200), (60, 401)])
def test_login_survives_a_small_clock_correction(demo, seconds, status):
    token = AccessToken.for_user(User.objects.get(username="shipper"))
    token["iat"] = int((timezone.now() + timedelta(seconds=seconds)).timestamp())
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
    assert client.get("/api/requests/").status_code == status
