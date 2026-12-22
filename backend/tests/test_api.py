"""회원, 권한, 화물 등록, 운행 정보."""

from datetime import timedelta

import pytest
from django.core.cache import cache
from rest_framework.test import APIClient

from .conftest import PASSWORD
from .test_dispatch import at, new_request


def signup(role, username, **extra):
    data = {"username": username, "password": "ieumro-new-7788", "role": role, "display_name": username, **extra}
    return APIClient().post("/api/auth/signup/", data, format="json")


def login_as(username, password="ieumro-new-7788"):
    client = APIClient()
    client.default_format = "json"
    tokens = client.post("/api/auth/login/", {"username": username, "password": password}).data
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {tokens['access']}")
    return client


def test_new_driver_registers_and_accepts(demo):
    assert signup("DRIVER", "newdriver").status_code == 201
    client = login_as("newdriver")
    assert client.get("/api/me/").data["driver_status"] == "OFF"
    body = {
        "vehicle": {"plate_no": "80바1234", "vehicle_type": "DRY", "capacity_kg": 2500},
        "origin_hub_id": "YI",
        "destination_hub_id": "HS",
        "available_from": at(demo, 7).isoformat(),
        "available_to": at(demo, 13).isoformat(),
        "deadhead_km": 5,
        "approach_min": 10,
    }
    created = client.post("/api/driver/availability/", body)
    assert created.status_code == 201, created.data
    assert client.get("/api/calls/").data[0]["reasons"][0]["code"] == "OFF_DUTY"
    assert client.patch("/api/driver/me/", {"accepting_calls": True}).data["driver_status"] == "READY"
    assert client.post("/api/calls/1041/accept/").status_code == 201


def test_plate_number_of_another_driver_is_refused(login, demo):
    body = {
        "vehicle": {"plate_no": "시연01가0001", "vehicle_type": "DRY", "capacity_kg": 1000},
        "origin_hub_id": "YI",
        "destination_hub_id": "HS",
        "available_from": at(demo, 7).isoformat(),
        "available_to": at(demo, 13).isoformat(),
        "deadhead_km": 5,
        "approach_min": 10,
    }
    response = login("d3").post("/api/driver/availability/", body)
    assert (response.status_code, response.data["code"]) == (409, "VEHICLE_MISMATCH")


def test_signup_checks(login):
    assert signup("SHIPPER", "shipper").data["code"] == "USERNAME_TAKEN"
    weak = signup("SHIPPER", "weak", password="1234")
    assert weak.data["code"] == "INVALID_INPUT" and "password" in weak.data["fields"]


def check_username(value=None):
    return APIClient().get("/api/auth/username-check/", {} if value is None else {"username": value})


@pytest.fixture
def fresh_throttle():
    cache.clear()
    yield
    cache.clear()


def test_username_check(login, fresh_throttle):
    free = check_username("newshipper")
    assert (free.status_code, free.data) == (200, {"available": True})
    taken = check_username("shipper")
    assert taken.status_code == 200
    assert taken.data["available"] is False and taken.data["code"] == "USERNAME_TAKEN"
    for wrong in (None, "", "빈 칸", "a" * 151):
        response = check_username(wrong)
        assert (response.status_code, response.data["code"]) == (400, "INVALID_INPUT")
        assert "username" in response.data["fields"]


@pytest.mark.parametrize("name", ["Shipper", "ｓｈｉｐｐｅｒ"])
def test_username_check_agrees_with_signup(login, fresh_throttle, name):
    """대소문자는 구분하고, 전각 문자는 반각과 같은 아이디로 본다."""
    available = check_username(name).data["available"]
    response = signup("SHIPPER", name)
    assert available is (response.status_code == 201)
    if not available:
        assert (response.status_code, response.data["code"]) == (409, "USERNAME_TAKEN")


def test_username_check_does_not_reserve_the_name(login, fresh_throttle):
    assert check_username("samename").data["available"] is True
    assert signup("SHIPPER", "samename").status_code == 201
    assert signup("DRIVER", "samename").data["code"] == "USERNAME_TAKEN"


def test_username_check_is_limited_per_minute(login, fresh_throttle):
    assert {check_username("shipper").status_code for _ in range(30)} == {200}
    blocked = check_username("shipper")
    assert (blocked.status_code, blocked.data["code"]) == (429, "THROTTLED")
    assert int(blocked["Retry-After"]) > 0
    assert signup("SHIPPER", "stillopen").status_code == 201


def test_login_required_and_roles_are_separated(login):
    assert APIClient().get("/api/calls/").status_code == 401
    assert login("shipper").get("/api/calls/").status_code == 403
    assert login("d3").get("/api/requests/").status_code == 403
    assert login("shipper").post("/api/calls/1041/accept/").status_code == 403


def test_other_people_cannot_see_an_assignment(login):
    assignment = login("d3").post("/api/calls/1041/accept/").data["assignment_id"]
    signup("SHIPPER", "other")
    other = login_as("other")
    for client in (login("d1"), other):
        assert client.get(f"/api/assignments/{assignment}/").status_code == 404
        assert client.get(f"/api/assignments/{assignment}/contract/").status_code == 404
    assert other.get("/api/requests/1041/").status_code == 404
    assert other.post("/api/requests/1041/cancel/").status_code == 404


def test_shipper_creates_lists_and_cancels(login, demo):
    shipper = login("shipper")
    created = new_request(shipper, demo)
    assert created.status_code == 201, created.data
    assert (created.data["route_km"], created.data["total_min"]) == (55, 110)
    request_id = created.data["request_id"]
    assert shipper.get("/api/requests/").data[0]["request_id"] == request_id
    assert shipper.post(f"/api/requests/{request_id}/cancel/").data["status"] == "CANCELLED"
    assert login("d3").post(f"/api/calls/{request_id}/accept/").data["code"] == "STALE_REQUEST"


def test_confirmed_request_cannot_be_cancelled(login):
    login("d3").post("/api/calls/1041/accept/")
    response = login("shipper").post("/api/requests/1041/cancel/")
    assert (response.status_code, response.data["code"]) == (409, "REQUEST_LOCKED")


@pytest.mark.parametrize(
    "extra, code",
    [
        ({"destination_hub_id": "BS"}, "LANE_NOT_SUPPORTED"),
        ({"destination_hub_id": "YI"}, "INVALID_HUB"),
        ({"destination_hub_id": "none"}, "INVALID_HUB"),
        ({"weight_kg": 0}, "INVALID_INPUT"),
        ({"preferred_at": "2020-01-01T09:00:00+09:00"}, "INVALID_INPUT"),
    ],
)
def test_bad_request_input(login, demo, extra, code):
    response = new_request(login("shipper"), demo, **extra)
    assert (response.status_code, response.data["code"]) == (400, code)


def test_latest_before_preferred(login, demo):
    early = (at(demo, 9) - timedelta(minutes=1)).isoformat()
    assert "latest_at" in new_request(login("shipper"), demo, latest_at=early).data["fields"]


def test_refresh_and_logout(login):
    client = login("d3")
    fresh = client.post("/api/auth/refresh/", {"refresh": client.refresh})
    assert fresh.status_code == 200
    assert client.post("/api/auth/refresh/", {"refresh": client.refresh}).status_code == 401
    assert client.post("/api/auth/logout/", {"refresh": fresh.data["refresh"]}).status_code == 204
    assert client.post("/api/auth/refresh/", {"refresh": fresh.data["refresh"]}).status_code == 401


def test_docs_and_wrong_password(login):
    assert APIClient().get("/api/docs/").status_code == 200
    wrong = APIClient().post("/api/auth/login/", {"username": "d3", "password": PASSWORD + "x"}, format="json")
    assert wrong.status_code == 401 and wrong.data["code"]
