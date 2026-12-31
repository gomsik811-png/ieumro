"""혼적(기획서 시나리오 6): 함께 실을 화물 찾기, 보기, 수락. 기존 화물의 약속과 계약은 그대로 지킨다."""

import json
from datetime import timedelta

import pytest
from django.core.management import call_command
from django.db import transaction
from django.utils import timezone

from dispatch import add_ons
from dispatch.models import Assignment, Contract, Driver, Offer, Request, RequestRevision, Trip, Vehicle

from .test_dispatch import ACCEPT, race
from .test_schedule_api import Send
from .test_transport import move, sign


@pytest.fixture
def scenario(demo):
    call_command("seed_demo", reset=True, date=demo, add_ons=True, verbosity=0)
    return Trip.objects.get(driver_id="G")


@pytest.fixture
def g(scenario, login):
    return login("g")


def search(client, trip, **body):
    return client.post(f"/api/trips/{trip.pk}/add-ons/", body)


def offers_of(client, trip):
    response = client.get(f"/api/offers/?trip_id={trip.pk}")
    assert response.status_code == 200, response.data
    return {row["request_id"]: row for row in response.data}


def respond(client, offer_id, response="ACCEPTED"):
    return client.post(f"/api/offers/{offer_id}/respond/", {"response": response})


def clock(value):
    return timezone.localtime(value).strftime("%H:%M")


def kg(offer, name):
    return [x[name] for x in offer["add_on"]["segments"]]


def test_finds_two_and_recalculates_after_accepting(g, login, scenario, scalar):
    before = {c.assignment_id: c.content_sha256 for c in Contract.objects.filter(assignment__trip=scenario)}
    assert clock(scenario.reserved_to) == "15:20"
    found = search(g, scenario)
    assert (found.status_code, found.data) == (200, {"trip_id": scenario.pk, "offer_count": 2})
    rows = offers_of(g, scenario)
    assert list(rows) == ["1061", "1062"]
    first = rows["1061"]
    assert first["add_on"]["additional_profit_krw"] == 75000 and rows["1062"]["add_on"]["additional_profit_krw"] == 57000
    assert kg(first, "before_weight_kg") == [2000, 3000, 4500, 3500]
    assert kg(first, "after_weight_kg") == [2000, 3500, 5000, 3500]
    assert first["add_on"]["detour_min"] == 30 and first["fare_krw"] == 80000

    accepted = respond(g, first["offer_id"])
    assert accepted.status_code == 201, accepted.data
    assert accepted.data["trip_id"] == scenario.pk and accepted.data["request_id"] == "1061"
    assert set(accepted.data) == set(login("d3").post(ACCEPT).data)  # 콜 목록 수락과 같은 모양
    scenario.refresh_from_db()
    assert clock(scenario.reserved_to) == "15:50"
    assert Assignment.objects.filter(trip=scenario).count() == 4
    # 화주별로 따로 계약하고, 앞서 맺은 계약은 바뀌지 않는다.
    now = {c.assignment_id: c.content_sha256 for c in Contract.objects.filter(assignment__trip=scenario)}
    assert len(now) == 4 and before.items() <= now.items()
    # 함께 있던 1062는 마감되고, 다시 찾으면 1053의 마감을 넘겨 제외된다.
    assert Offer.objects.get(pk=rows["1062"]["offer_id"]).cancel_reason == "STALE_ROUTE"
    assert offers_of(g, scenario) == {}
    assert search(g, scenario).data["offer_count"] == 0
    late = [a for a in Assignment.objects.filter(trip=scenario)
            if a.reserved_to > RequestRevision.objects.get(request_id=a.request_id).delivery_deadline_at]  # fmt: skip
    assert late == []


def test_excluded_requests_keep_their_reason(g, scenario, scalar):
    search(g, scenario)
    reasons = {
        key: scalar(
            "SELECT array_to_string(c.reason_codes, ',') FROM match_candidates c JOIN match_runs USING (run_id)"
            " WHERE request_id=%s AND match_mode='ADD_ON'", key
        )
        for key in ("1063", "1064", "1065")
    }  # fmt: skip
    assert "SEGMENT_CAPACITY" in reasons["1063"]
    assert "REVERSE_DIRECTION" in reasons["1064"]
    assert "CARGO_INCOMPATIBLE" in reasons["1065"]


def test_reading_creates_nothing_and_same_submission_searches_once(g, scenario):
    assert offers_of(g, scenario) == {}
    count = Offer.objects.count()
    assert search(g, scenario, submission_id="s1").data == search(g, scenario, submission_id="s1").data
    assert Offer.objects.count() == count + 2
    old = offers_of(g, scenario)["1061"]["offer_id"]
    assert search(g, scenario, submission_id="s2").data["offer_count"] == 2
    assert respond(g, old).data["code"] == "STALE_ROUTE"
    assert respond(g, offers_of(g, scenario)["1061"]["offer_id"]).status_code == 201


def test_add_ons_stay_out_of_the_call_list(g, scenario):
    search(g, scenario)
    assert g.get("/api/offers/").data == []
    text = json.dumps(offers_of(g, scenario), default=str)
    for hidden in ("시연 화주", "1051", "1052", "1053", "230000", "rank", "score", "grade"):
        assert hidden not in text


def test_planned_wait_is_kept(g, scenario, monkeypatch):
    """대전에서 30분 더 쉬기로 한 운행이면 1061을 실을 때 부산 하차가 16:05라 마감을 넘긴다."""
    original = add_ons.Route.__init__

    def with_rest(self, trip):
        original(self, trip)
        self.stops[2]["planned_departure_at"] += timedelta(minutes=30)

    monkeypatch.setattr(add_ons.Route, "__init__", with_rest)
    assert search(g, scenario).data["offer_count"] == 0


def test_accept_twice_and_reject(g, scenario):
    search(g, scenario)
    rows = offers_of(g, scenario)
    assert respond(g, rows["1062"]["offer_id"], "REJECTED").data["response"] == "REJECTED"
    assert respond(g, rows["1062"]["offer_id"]).data["code"] == "REJECTED"
    assert Request.objects.get(pk="1062").status == "OPEN"
    first = respond(g, rows["1061"]["offer_id"])
    again = respond(g, rows["1061"]["offer_id"])
    assert (first.status_code, again.status_code) == (201, 200)
    assert first.data["assignment_id"] == again.data["assignment_id"]


@pytest.mark.parametrize("attempt", range(3))
def test_two_add_ons_at_once_only_one_joins(g, scenario, attempt):
    search(g, scenario)
    rows = offers_of(g, scenario)
    jobs = [(Send(g.post, {"response": "ACCEPTED"}), f"/api/offers/{r['offer_id']}/respond/") for r in rows.values()]
    results = race(jobs)
    assert sorted(r.status_code for r in results) == [201, 409], [r.data for r in results]
    assert next(r for r in results if r.status_code == 409).data["code"] == "STALE_ROUTE"
    assert Assignment.objects.filter(trip=scenario).count() == 4


@pytest.mark.parametrize("attempt", range(3))
def test_add_on_and_direct_accept_of_the_same_cargo(g, login, demo, scenario, attempt):
    """T22. 같은 화물을 한 기사는 혼적으로, 다른 기사는 콜 목록에서 동시에 수락한다."""
    d3 = Driver.objects.get(pk="D3")
    row = d3.availabilities.get()
    row.origin_hub_id, row.destination_hub_id = "CA", "DG"
    row.available_to = scenario.reserved_to
    row.save()
    search(g, scenario)
    offer = offers_of(g, scenario)["1061"]["offer_id"]
    results = race([
        (Send(g.post, {"response": "ACCEPTED"}), f"/api/offers/{offer}/respond/"),
        (login("d3"), "/api/calls/1061/accept/"),
    ])  # fmt: skip
    assert sorted(r.status_code for r in results) == [201, 409], [r.data for r in results]
    assert Assignment.objects.filter(request_id="1061").count() == 1


def test_cannot_add_after_loading(g, login, scenario):
    search(g, scenario)
    offer = offers_of(g, scenario)["1061"]["offer_id"]
    first = Assignment.objects.get(request_id="1051")
    move(g, sign(g, login("shipper"), first.pk), "LOADED")
    assert search(g, scenario).data["code"] == "TRIP_STARTED"
    assert offers_of(g, scenario) == {}
    assert respond(g, offer).data["code"] == "TRIP_STARTED"
    assert Request.objects.get(pk="1061").status == "OPEN"


@pytest.mark.parametrize("attempt", range(3))
def test_loading_and_adding_at_once(g, login, scenario, attempt):
    """상차가 먼저면 추가를 막고, 추가가 먼저면 둘 다 남는다. 어느 쪽도 서버 오류나 교착이 되지 않는다."""
    search(g, scenario)
    offer = offers_of(g, scenario)["1061"]["offer_id"]
    base = sign(g, login("shipper"), Assignment.objects.get(request_id="1051").pk)
    loaded, added = race([
        (Send(g.post, {"status": "LOADED"}), f"{base}/status/"),
        (Send(g.post, {"response": "ACCEPTED"}), f"/api/offers/{offer}/respond/"),
    ])  # fmt: skip
    assert loaded.status_code == 200, loaded.data
    assert added.status_code == 201 or added.data["code"] == "TRIP_STARTED", added.data
    assert Assignment.objects.filter(trip=scenario).count() == (4 if added.status_code == 201 else 3)


def test_only_the_driver_of_the_trip(g, login, scenario):
    search(g, scenario)
    offer = offers_of(g, scenario)["1061"]["offer_id"]
    d3, shipper = login("d3"), login("shipper")
    assert search(d3, scenario).status_code == d3.get(f"/api/offers/?trip_id={scenario.pk}").status_code == 404
    assert respond(d3, offer).status_code == 404
    assert search(shipper, scenario).status_code == 403


@pytest.mark.parametrize(
    "change, code",
    [
        (lambda: Vehicle.objects.filter(pk="V-G").update(door_width_m=None), "VEHICLE_SIZE_REQUIRED"),
        (lambda: Driver.objects.filter(pk="G").update(accepting_calls=False), "OFF_DUTY"),
    ],
)
def test_says_why_it_cannot_search(g, scenario, change, code):
    search(g, scenario)
    offer = offers_of(g, scenario)["1061"]["offer_id"]
    change()
    assert search(g, scenario).data["code"] == code
    assert respond(g, offer).data["code"] == code


def test_needs_consent_of_every_cargo(login):
    """시연 요청 1041은 혼적을 허용하지 않았다."""
    d3 = login("d3")
    d3.post(ACCEPT)
    assert search(d3, Trip.objects.get(driver_id="D3")).data["code"] == "CONSOLIDATION_NOT_ALLOWED"


def test_leaves_out_what_is_not_open_direct_or_known(g, login, scenario):
    # 자동 추천 요청은 화주가 기사 찾기를 하므로 뺀다.
    with transaction.atomic():
        RequestRevision.objects.filter(request_id="1062").update(dispatch_mode="AUTO")
    assert search(g, scenario).data["offer_count"] == 1
    offer = offers_of(g, scenario)["1061"]["offer_id"]
    assert login("shipper2").post("/api/requests/1061/cancel/").status_code == 200
    assert offers_of(g, scenario) == {}
    assert respond(g, offer).data["code"] == "REQUEST_CANCELLED"
    assert search(g, scenario).data["offer_count"] == 0


def test_expired_offers_are_closed(g, scenario, monkeypatch):
    search(g, scenario)
    offer = Offer.objects.get(pk=offers_of(g, scenario)["1061"]["offer_id"])
    monkeypatch.setattr(add_ons, "now", lambda: offer.expires_at)
    assert offers_of(g, scenario) == {}
    assert respond(g, offer.pk).data["code"] == "EXPIRED"
    add_ons.expire()
    assert not Offer.objects.filter(match_mode="ADD_ON", response="PENDING").exists()


def test_unloading_one_cargo_keeps_the_others(g, login, scenario):
    """T23. 한 건을 내려도 나머지 화물의 상태는 그대로다. 확정한 방문 순서대로 싣고 1052부터 내린다."""
    search(g, scenario)
    respond(g, offers_of(g, scenario)["1061"]["offer_id"])
    bases = {
        a.request_id: sign(g, login("shipper2" if a.request_id == "1061" else "shipper"), a.pk)
        for a in Assignment.objects.filter(trip=scenario)
    }
    for key in ("1051", "1052", "1061", "1053"):
        move(g, bases[key], "LOADED", "IN_TRANSIT")
    move(g, bases["1052"], "COMPLETED")
    states = dict(Request.objects.filter(pk__in=["1051", "1052", "1053", "1061"]).values_list("pk", "status"))
    assert states == {"1051": "IN_TRANSIT", "1052": "COMPLETED", "1053": "IN_TRANSIT", "1061": "IN_TRANSIT"}
    scenario.refresh_from_db()
    assert scenario.status != "COMPLETED"


def test_door_sizes_are_registered_together(login, demo):
    from .test_schedule_api import LIST, body

    vehicle = {"plate_no": "12가3456", "vehicle_type": "DRY", "capacity_kg": 1000, "door_width_m": 2}
    client = login("d1")
    assert client.post(LIST, body(demo, vehicle=vehicle)).data["code"] == "INVALID_INPUT"
    saved = client.post(LIST, body(demo, vehicle={**vehicle, "door_height_m": 1.9}))
    assert saved.status_code == 201, saved.data
    assert float(saved.data["vehicle"]["door_height_m"]) == 1.9
