"""화면이 다시 계산하지 않도록 서버가 보내는 값(이수성 요청, 2026-12-21)."""

from datetime import datetime

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIClient

from .test_api import login_as, signup
from .test_dispatch import ACCEPT, at, new_request, race


def when(value):
    return datetime.fromisoformat(str(value))


def test_shipper_sees_assignment_and_signing(login):
    shipper, d3 = login("shipper"), login("d3")
    assert shipper.get("/api/requests/1041/").data["assignment"] is None
    assignment_id = d3.post(ACCEPT).data["assignment_id"]
    receipt = dict.fromkeys(
        ("receiver_name", "receiver_phone", "arrived_at", "code", "exception", "confirmed_at", "confirmed_by")
    )
    expected = {
        "assignment_id": assignment_id, "contract_status": "PENDING_SIGN", "signed_roles": [], "receipt": receipt,
        "expected_unload_at": "2027-01-01T11:00:00+09:00",
    }
    assert shipper.get("/api/requests/1041/").data["assignment"] == expected

    base = f"/api/assignments/{assignment_id}/contract"
    sha = {"content_sha256": d3.get(f"{base}/").data["content_sha256"]}
    d3.post(f"{base}/sign/", sha)
    expected["signed_roles"] = ["DRIVER"]
    assert shipper.get("/api/requests/1041/").data["assignment"] == expected
    shipper.post(f"{base}/sign/", sha)
    expected.update(signed_roles=["DRIVER", "SHIPPER"], contract_status="SIGNED")
    in_list = {r["request_id"]: r["assignment"] for r in shipper.get("/api/requests/").data}
    assert in_list == {"1041": expected, "1042": None, "1043": None}


def test_assignment_has_trip_times_and_signing(login, demo, scalar):
    d3 = login("d3")
    created = d3.post(ACCEPT).data
    detail = d3.get(f"/api/assignments/{created['assignment_id']}/").data
    assert detail == created == d3.get("/api/assignments/").data[0]
    assert (detail["contract_status"], detail["signed_roles"]) == ("PENDING_SIGN", [])
    assert detail["trip_id"] == scalar("SELECT trip_id FROM trips")
    # 09:00 상차, 접근 15분, 상차 20 + 주행 80 + 하차 20분
    assert when(detail["depart_at"]) == at(demo, 8, 45)
    assert when(detail["expected_unload_at"]) == at(demo, 11)


def test_call_has_times_fare_and_fit(login, demo):
    call = login("d3").get("/api/calls/").data[0]
    assert (call["load_min"], call["drive_min"], call["unload_min"]) == (20, 80, 20)
    assert call["fare_per_km"] == 2000
    fit = call["fit"]
    assert when(fit["depart_at"]) == at(demo, 8, 45)
    assert when(fit["expected_unload_at"]) == at(demo, 11)
    assert when(fit["work_ends_at"]) == at(demo, 12)
    assert (fit["remaining_min"], fit["deadhead_km"], fit["capacity_kg"]) == (60, 6, 3000)


def test_fit_stays_with_reasons_but_not_for_another_lane(login):
    blocked = login("d1").get("/api/calls/").data[0]
    assert blocked["can_accept"] is False and blocked["fit"]["capacity_kg"] == 1000
    assert login("a").get("/api/calls/").data[0]["fit"] is None  # 대전 → 부산 기사
    signup("DRIVER", "empty")
    assert login_as("empty").get("/api/calls/").data[0]["fit"] is None  # 운행 정보 없음


def test_fit_matches_the_confirmed_assignment(login):
    d3 = login("d3")
    fit = d3.get("/api/calls/").data[0]["fit"]
    created = d3.post(ACCEPT).data
    assert (fit["depart_at"], fit["expected_unload_at"]) == (created["depart_at"], created["expected_unload_at"])


def test_remaining_is_negative_when_too_late(login):
    with connection.cursor() as cursor:
        cursor.execute("UPDATE driver_availability SET available_to=available_to-interval '90 min' WHERE driver_id='D3'")
    call = login("d3").get("/api/calls/").data[0]
    assert (call["fit"]["remaining_min"], call["can_accept"]) == (-30, False)


def test_same_submission_returns_the_first_request(login, demo, scalar):
    shipper = login("shipper")
    first = new_request(shipper, demo, submission_id="form-1")
    again = new_request(shipper, demo, submission_id="form-1")
    assert (first.status_code, again.status_code) == (201, 200)
    assert first.data == again.data
    assert new_request(shipper, demo, submission_id="form-2").data["request_id"] != first.data["request_id"]
    assert scalar("SELECT count(*) FROM requests") == 5


def test_submission_id_is_per_shipper(login, demo):
    signup("SHIPPER", "other")
    mine = new_request(login("shipper"), demo, submission_id="form-1")
    others = new_request(login_as("other"), demo, submission_id="form-1")
    assert others.status_code == 201 and others.data["request_id"] != mine.data["request_id"]


@pytest.mark.parametrize("attempt", range(5))
def test_submitting_twice_at_once_creates_one_request(login, demo, scalar, attempt):
    shipper = login("shipper")

    class Submit:
        def post(self, _):
            return new_request(shipper, demo, submission_id="form-1")

    results = race([(Submit(), ""), (Submit(), "")])
    assert sorted(r.status_code for r in results) == [200, 201]
    assert scalar("SELECT count(*) FROM requests") == 4


def test_date_header_is_readable_and_login_error_is_korean(login, settings):
    # 같은 출처로 운영하는 서버는 허용 목록이 비어 있다. 설정과 상관없이 같은 결과가 나오게 이 시험에서만 정한다.
    settings.CORS_ALLOWED_ORIGINS = ["http://localhost:5173"]
    wrong = APIClient().post(
        "/api/auth/login/",
        {"username": "d3", "password": "wrong"},
        format="json",
        HTTP_ORIGIN="http://localhost:5173",
    )
    assert wrong.status_code == 401
    assert wrong.data == {"code": "NO_ACTIVE_ACCOUNT", "message": "아이디나 비밀번호가 맞지 않습니다."}
    assert wrong["Access-Control-Expose-Headers"] == "Date"
    bad = APIClient().get("/api/me/", HTTP_AUTHORIZATION="Bearer wrong")
    assert (bad.status_code, bad.data["code"]) == (401, "TOKEN_NOT_VALID")
    assert "로그인" in bad.data["message"]


def test_lists_do_not_query_per_row(login, demo):
    """화면이 5초마다 조회하므로 건수가 늘어도 DB 조회 횟수는 그대로여야 한다."""
    shipper, d3 = login("shipper"), login("d3")

    def count(client, url):
        with CaptureQueriesContext(connection) as queries:
            assert client.get(url).status_code == 200
        return len(queries)

    d3.post(ACCEPT)
    urls = [(shipper, "/api/requests/"), (shipper, "/api/assignments/"), (d3, "/api/calls/")]
    new_request(shipper, demo, weight_kg=1)
    before = [count(*u) for u in urls]
    second = new_request(shipper, demo).data["request_id"]
    assert login("d1").post(f"/api/calls/{second}/accept/").status_code == 201
    for _ in range(3):
        new_request(shipper, demo)
    assert [count(*u) for u in urls] == before
