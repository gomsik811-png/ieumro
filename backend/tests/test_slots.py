"""시간대 비교: 팀 정답표의 7개 시각과 비교하고, 조회가 아무것도 바꾸지 않는지 확인한다."""

from datetime import datetime, timedelta

import pytest
from django.db import DatabaseError, connection

from dispatch import recommend, services
from model.schedule import snapshot_lookup
from dispatch.models import Driver

from .test_api import login_as, signup
from .test_dispatch import at, new_request

URL = "/api/requests/{}/slots/"


def sql(text, *params):
    with connection.cursor() as cursor:
        cursor.execute(text, params)


def when(value):
    return datetime.fromisoformat(str(value))


def counts(client, request_id):
    response = client.get(URL.format(request_id))
    assert response.status_code == 200, response.data
    return [(s["eligible_count"], s["reason_codes"]) for s in response.data["slots"]]


def cold(client, day, **extra):
    """1042와 같은 조건의 새 요청."""
    data = {
        "origin_hub_id": "DJ", "destination_hub_id": "BS", "required_type": "COLD", "weight_kg": 800,
        "preferred_at": at(day, 10).isoformat(), "latest_at": at(day, 11).isoformat(),
        "fare_krw": 312000, "dispatch_mode": "AUTO", **extra,
    }  # fmt: skip
    return new_request(client, day, **data).data["request_id"]


def assign(request_id, driver_id):
    """직접 배차로 확정된 운행을 만든다."""
    return services.accept_call(request_id, Driver.objects.get(pk=driver_id))[0]


def test_matches_the_team_answer_sheet(login, demo):
    shipper = login("shipper")
    assert counts(shipper, "1042") == [(0, ["TOO_EARLY"]), (1, []), (2, [])]
    assert counts(shipper, "1043") == [(0, ["ROUTE"])] * 3
    sql("UPDATE request_revisions SET dispatch_mode='AUTO' WHERE request_id='1041'")
    assert counts(shipper, "1041") == [(1, [])]


def test_response_has_times_but_no_driver_information(login, demo):
    data = login("shipper").get(URL.format("1042")).data
    assert (data["request_id"], data["revision"]) == ("1042", 1)
    assert when(data["selected_pickup_at"]) == at(demo, 10)
    assert [when(s["pickup_at"]) for s in data["slots"]] == [at(demo, 10), at(demo, 10, 30), at(demo, 11)]
    assert when(data["slots"][0]["expected_unload_at"]) == at(demo, 14)
    assert data["slots"][0]["pickup_at"].endswith("+09:00")
    assert set(data["slots"][0]) == {"pickup_at", "expected_unload_at", "eligible_count", "reason_codes"}


def test_looking_changes_nothing(login, scalar):
    tables = "requests request_revisions match_runs match_candidates offers trips assignments".split()

    def snapshot():
        return [scalar(f"SELECT coalesce(json_agg(t ORDER BY t::text)::text,'') FROM freight.{t} t") for t in tables]

    before = snapshot()
    shipper = login("shipper")
    for _ in range(2):
        counts(shipper, "1042")
    assert snapshot() == before


def test_only_the_owner_and_only_auto(login):
    shipper = login("shipper")
    signup("SHIPPER", "other")
    assert login_as("other").get(URL.format("1042")).status_code == 404
    assert login("a").get(URL.format("1042")).status_code == 403
    assert shipper.get(URL.format("1041")).data["code"] == "NOT_AUTO"
    shipper.post("/api/requests/1042/cancel/")
    assert shipper.get(URL.format("1042")).data["code"] == "STALE_REQUEST"


def test_driver_changes_are_reflected(login):
    shipper = login("shipper")
    login("a").patch("/api/driver/me/", {"accepting_calls": False})
    assert [n for n, _ in counts(shipper, "1042")] == [0, 0, 1]
    sql("UPDATE drivers SET approval_status='SUSPENDED' WHERE driver_id='B'")
    assert [n for n, _ in counts(shipper, "1042")] == [0, 0, 0]


def test_reserved_driver_is_left_out(login, demo):
    """A가 다른 운행을 맡으면 겹치는 시각에서 빠진다."""
    shipper = login("shipper")
    late = at(demo, 11).isoformat()
    assign(cold(shipper, demo, preferred_at=late, latest_at=late, dispatch_mode="DIRECT"), "A")
    assert [n for n, _ in counts(shipper, "1042")] == [0, 0, 1]


def test_reserved_driver_with_unknown_transfer_is_missing_data(login, demo):
    """시간이 겹치지 않아도 다음 상차지까지의 이동 시간을 모르면 제외한다."""
    shipper = login("shipper")
    sql("UPDATE driver_availability SET available_to=available_to+interval '10 hours' WHERE driver_id='B'")
    evening = at(demo, 19).isoformat()
    assign(cold(shipper, demo, preferred_at=evening, latest_at=evening, dispatch_mode="DIRECT"), "B")
    assert [n for n, _ in counts(shipper, "1042")] == [0, 1, 1]
    revision = services.current_revision(recommend.RequestRevision.objects.get(pk=("1042", 1)).request)
    now = services.db_now()
    shifts = snapshot_lookup(*recommend.shifts_for(revision, now), now=now)(at(demo, 11), at(demo, 15))
    b = next(x for x in shifts if x["driver_id"] == "B")
    assert (b["driver_state"], when(b["next_pickup_at"]), b["transfer_min"]) == ("RESERVED", at(demo, 19), None)


def test_reserved_driver_whose_next_pickup_is_the_same_place(login, demo):
    """다음 상차지가 이번 하차지와 같으면 이동 시간이 0분이라 후보로 남는다."""
    shipper = login("shipper")
    sql("UPDATE driver_availability SET available_to=available_to+interval '10 hours' WHERE driver_id='B'")
    evening = at(demo, 19).isoformat()
    next_id = cold(shipper, demo, preferred_at=evening, latest_at=evening, dispatch_mode="DIRECT")
    assign(next_id, "B")
    revision = services.current_revision(recommend.RequestRevision.objects.get(pk=("1042", 1)).request)
    revision.destination_hub_id = "DJ"  # 다음 예약의 상차지
    now = services.db_now()
    shifts = snapshot_lookup(*recommend.shifts_for(revision, now), now=now)(at(demo, 11), at(demo, 15))
    assert next(x for x in shifts if x["driver_id"] == "B")["transfer_min"] == 0


def test_driving_driver_uses_the_last_unloading_place(login, demo):
    assignment = assign(cold(login("shipper"), demo, preferred_at=at(demo, 11).isoformat(), dispatch_mode="DIRECT"), "A")
    sql("UPDATE trips SET status='IN_TRANSIT' WHERE trip_id=%s", assignment.trip_id)
    revision = services.current_revision(recommend.RequestRevision.objects.get(pk=("1042", 1)).request)
    now = services.db_now()

    def shift_a(at_time):
        shifts = snapshot_lookup(*recommend.shifts_for(revision, at_time), now=at_time)(
            at(demo, 16), at(demo, 20))
        return next(x for x in shifts if x["driver_id"] == "A")

    a = shift_a(now)
    assert (a["driver_state"], when(a["current_unload_at"])) == ("DRIVING", at(demo, 15))
    assert (a["deadhead_km"], a["approach_min"]) == (None, None)  # 부산 → 대전은 등록된 구간이 아니다
    revision.origin_hub_id = "BS"
    assert (shift_a(now)["deadhead_km"], shift_a(now)["approach_min"]) == (0, 0)
    assert shift_a(at(demo, 15) + timedelta(minutes=5))["current_unload_at"] is None  # 예정보다 늦어지는 중


def test_failure_is_not_shown_as_zero(login, monkeypatch):
    def broken(*_):
        raise DatabaseError("connection lost")

    monkeypatch.setattr(recommend, "shifts_for", broken)
    response = login("shipper").get(URL.format("1042"))
    assert (response.status_code, response.data["code"]) == (503, "LOOKUP_UNAVAILABLE")
    assert "slots" not in response.data and "connection" not in str(response.data)


def test_no_drivers_at_all_and_too_many_slots(login, demo):
    shipper = login("shipper")
    sql("UPDATE drivers SET approval_status='SUSPENDED'")
    assert counts(shipper, "1042") == [(0, [])] * 3
    # 기존에 이미 저장된 넓은 요청은 조회 시 기존 오류를 유지한다.
    sql("UPDATE request_revisions SET latest_at=%s WHERE request_id='1042'", at(demo, 10) + timedelta(days=5))
    response = shipper.get(URL.format("1042"))
    assert (response.status_code, response.data["code"]) == (400, "TOO_MANY_SLOTS")


def test_database_refuses_writes_while_looking(login, monkeypatch, scalar):
    def writes(*_):
        sql("UPDATE requests SET status='ON_HOLD' WHERE request_id='1042'")

    monkeypatch.setattr(recommend, "shifts_for", writes)
    assert login("shipper").get(URL.format("1042")).status_code == 503
    assert scalar("SELECT status FROM requests WHERE request_id='1042'") == "OPEN"

def test_unregistered_preview_1042_no_writes(login, demo, scalar):
    shipper = login("shipper")
    tables = "requests request_revisions match_runs match_candidates offers trips assignments".split()
    before = [scalar(f"SELECT count(*) FROM freight.{t}") for t in tables]
    response = shipper.post("/api/requests/slots/preview/", {
        "origin_hub_id":"DJ", "destination_hub_id":"BS", "required_type":"COLD",
        "cargo_category":"식품", "weight_kg":800, "preferred_at":at(demo,10).isoformat(),
        "latest_at":at(demo,11).isoformat(), "fare_krw":312000, "dispatch_mode":"AUTO",
    })
    assert response.status_code == 200, response.data
    assert [r["eligible_count"] for r in response.data["slots"]] == [0,1,2]
    assert set(response.data) == {"evaluated_at","selected_pickup_at","slots"}
    assert before == [scalar(f"SELECT count(*) FROM freight.{t}") for t in tables]

def test_1042_rematch_offer_response(login, demo, scalar):
    shipper = login("shipper")
    # 1042 at 10:30 has one eligible candidate A, which opens immediately.
    response = shipper.post("/api/requests/1042/matchings/", {
        "expected_revision":1, "pickup_at":at(demo,10,30).isoformat(), "submission_id":"slot-test-1042"})
    assert response.status_code == 200, response.data
    assert response.data["status"] == "OFFERING"
    driver = login("a")
    cards = driver.get("/api/offers/")
    assert cards.status_code == 200, cards.data
    assert len(cards.data) == 1
    card = cards.data[0]
    assert not {"recommend_reasons", "grade", "score", "driver_id"} & set(card)
    assert card["response"] == "PENDING"
    assert {"fare_krw", "origin", "destination", "fit"} <= set(card)
    url = f"/api/offers/{card['offer_id']}/respond/"
    driver.patch("/api/driver/me/", {"accepting_calls":False})
    assert driver.get("/api/offers/").data == []
    paused = driver.post(url, {"response":"ACCEPTED"})
    assert paused.status_code == 409
    assert paused.data["code"] == "OFF_DUTY"
    driver.patch("/api/driver/me/", {"accepting_calls":True})
    assert len(driver.get("/api/offers/").data) == 1
    accepted = driver.post(url, {"response":"ACCEPTED"})
    assert accepted.status_code == 201, accepted.data
    assert scalar("SELECT count(*) FROM assignments") == 1
    assert driver.post(url, {"response":"ACCEPTED"}).status_code == 200


def test_automatic_registration_runs_finding(login, demo, scalar):
    rid = cold(login("shipper"), demo, dispatch_mode="AUTO")
    assert scalar("SELECT status FROM requests WHERE request_id=%s", rid) == "ON_HOLD"
    assert scalar("SELECT count(*) FROM match_runs WHERE request_id=%s", rid) == 1


@pytest.mark.parametrize("minutes,expected_count", [(2850, 96), (2879, 96), (2880, 97)])
def test_slot_count_registration_preview_agree(login, demo, scalar, minutes, expected_count):
    shipper = login("shipper")
    start = at(demo, 10)
    data = {
        "origin_hub_id": "DJ", "destination_hub_id": "BS", "required_type": "COLD",
        "cargo_category": "냉장 식품", "category_code": "CHILLED_FOOD", "weight_kg": 800,
        "preferred_at": start.isoformat(), "latest_at": (start + timedelta(minutes=minutes)).isoformat(),
        "fare_krw": 312000, "dispatch_mode": "AUTO",
    }
    before = scalar("SELECT count(*) FROM requests")
    preview = shipper.post("/api/requests/slots/preview/", data)
    created = shipper.post("/api/requests/", data)
    if expected_count > 96:
        fares = shipper.post("/api/requests/fare/compare/", {"request": data, "body_type": "BOX", "tonnage_class": "T1"})
        for response in (preview, created, fares):
            assert (response.status_code, response.data["code"]) == (400, "TOO_MANY_SLOTS")
            assert "latest_at" in response.data["fields"]
        assert scalar("SELECT count(*) FROM requests") == before
    else:
        assert preview.status_code == 200, preview.data
        assert len(preview.data["slots"]) == expected_count
        assert created.status_code == 201, created.data
        actual = shipper.get(URL.format(created.data["request_id"]))
        assert actual.status_code == 200, actual.data
        assert len(actual.data["slots"]) == expected_count


def test_direct_registration_is_not_limited_by_slot_comparison(login, demo):
    result = new_request(login("shipper"), demo, latest_at=(at(demo, 9) + timedelta(days=2)).isoformat())
    assert result.status_code == 201, result.data
