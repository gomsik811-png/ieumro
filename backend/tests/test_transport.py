"""운송 단계의 시각, 배송 마감 검사, 함께 실은 화물의 운행 완료, 로그인 시각 오차."""

from datetime import timedelta

import pytest
from django.contrib.auth.models import User
from django.core.management import call_command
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
def shared_trip(login, demo):
    """시나리오 6의 실제 확정 경로에서 대구를 마치고 부산에서 두 건을 내릴 차례다."""
    call_command("seed_demo", reset=True, date=demo, add_ons=True, verbosity=0)
    driver, shipper = login("g"), login("shipper")
    trip = Trip.objects.get(driver_id="G")
    assignments = {a.request_id: a for a in Assignment.objects.filter(trip=trip)}
    bases = {}
    for rid in ("1051", "1052", "1053"):
        bases[rid] = sign(driver, shipper, assignments[rid].pk)
        move(driver, bases[rid], "LOADED", "IN_TRANSIT")
    move(driver, bases["1052"], "COMPLETED")
    return driver, trip.pk, (bases["1051"], bases["1053"])


def test_trip_ends_after_the_last_cargo(shared_trip):
    driver, trip_id, (first, second) = shared_trip
    assert Trip.objects.get(pk=trip_id).status == "IN_TRANSIT"
    move(driver, first, "COMPLETED")
    assert Trip.objects.get(pk=trip_id).status == "IN_TRANSIT"
    move(driver, second, "COMPLETED")
    assert Trip.objects.get(pk=trip_id).status == "COMPLETED"


@pytest.mark.parametrize("attempt", range(3))
def test_trip_ends_when_both_are_unloaded_at_once(shared_trip, attempt, settings):
    driver, trip_id, bases = shared_trip

    class Unload:
        def post(self, url):
            return driver.post(url, {"status": "COMPLETED"})

    # 두 화물에 이미 인수 확인을 남긴 구버전 운행이다. 자동 진행은 막고 복구 대상을 지정한다.
    for base in bases:
        confirm_receipt(base)
    urls = [f"{base}/status/" for base in bases]
    blocked = Unload().post(urls[0])
    assert (blocked.status_code, blocked.data["code"]) == (409, "ROUTE_REVIEW_REQUIRED")
    trip = Trip.objects.get(pk=trip_id)
    settings.TRIP_HISTORY_RECOVERY = [f"DEMO:{trip_id}:{trip.current_route_revision}"]
    first, second = race([(Unload(), url) for url in urls])
    assert first.status_code == 200
    if second.status_code == 409:
        # 두 번째 요청이 잠금을 먼저 잡았다면 첫 번째가 끝난 뒤에만 재시도할 수 있다.
        assert second.data["code"] == "ROUTE_REVIEW_REQUIRED"
        second = Unload().post(urls[1])
    assert second.status_code == 200
    assert Trip.objects.get(pk=trip_id).status == "COMPLETED"
    assert Assignment.objects.filter(trip_id=trip_id, completed_at__isnull=False).count() == 3


@pytest.mark.parametrize(("seconds", "status"), [(5, 200), (60, 401)])
def test_login_survives_a_small_clock_correction(demo, seconds, status):
    token = AccessToken.for_user(User.objects.get(username="shipper"))
    token["iat"] = int((timezone.now() + timedelta(seconds=seconds)).timestamp())
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
    assert client.get("/api/requests/").status_code == status
