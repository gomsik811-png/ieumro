"""자동 추천: 1042의 재매칭(시나리오 2), 등급별 공개(시나리오 2-1), 응답과 만료."""

from datetime import timedelta

import pytest
from django.core.management import call_command
from django.db import DatabaseError

from dispatch import lanes, offers, services
from dispatch.models import Driver, Shipper

from .test_api import login_as, signup
from .test_dispatch import at, race
from .test_slots import cold, sql, when

FIND = "/api/requests/{}/matchings/"
_number = iter(range(1, 10**6))


@pytest.fixture
def clock(demo, monkeypatch):
    """시연 시계. 시연일 07:00에서 시작하고 필요한 만큼 앞으로 옮긴다."""

    class Clock:
        time = at(demo, 7)

        def go(self, **delta):
            self.time += timedelta(**delta)

    value = Clock()
    monkeypatch.setattr(offers, "demo_clock", lambda: value.time)
    return value


def find(client, request_id="1042", revision=1, submission=None, **extra):
    body = {"expected_revision": revision, "submission_id": submission or f"s-{next(_number)}", **extra}
    return client.post(FIND.format(request_id), body)


def cards(client, response="PENDING"):
    result = client.get("/api/offers/")
    assert result.status_code == 200, result.data
    return [c for c in result.data if c["response"] == response]


def answer(client, card, response="ACCEPTED"):
    return client.post(f"/api/offers/{card['offer_id']}/respond/", {"response": response})


def grades(request):
    return {g["grade"]: (g["count"], g["opened"]) for g in request["offering"]["grades"]}


def test_scenario_2_no_driver_then_rematch_with_the_same_number(login, demo, clock, scalar):
    shipper, a = login("shipper"), login("a")
    first = find(shipper)
    assert first.status_code == 200, first.data
    assert (first.data["status"], first.data["revision"], first.data["offering"]) == ("ON_HOLD", 1, None)
    hold = first.data["hold"]
    assert (hold["available_slot_count"], hold["reason_codes"]) == (2, ["TOO_EARLY"])
    in_list = next(r for r in shipper.get("/api/requests/").data if r["request_id"] == "1042")
    assert in_list["hold"]["available_slot_count"] == 2

    second = find(shipper, pickup_at=at(demo, 10, 30).isoformat())
    assert (second.data["request_id"], second.data["revision"], second.data["status"]) == ("1042", 2, "OFFERING")
    assert when(second.data["pickup_at"]) == at(demo, 10, 30) and when(second.data["preferred_at"]) == at(demo, 10)
    card = cards(a)[0]
    one, two = answer(a, card), answer(a, card)
    assert (one.status_code, two.status_code) == (201, 200), one.data
    assert one.data["assignment_id"] == two.data["assignment_id"]
    assert when(one.data["request"]["pickup_at"]) == at(demo, 10, 30)
    contract = a.get(f"/api/assignments/{one.data['assignment_id']}/contract/").data
    assert (contract["contract_fare_krw"], when(contract["terms"]["pickup_at"])) == (312000, at(demo, 10, 30))
    done = shipper.get("/api/requests/1042/").data
    assert (done["status"], done["offering"], done["hold"]) == ("ASSIGNED", None, None)
    assert done["assignment"]["assignment_id"] == one.data["assignment_id"]
    assert scalar("SELECT count(*) FROM contracts") == 1


@pytest.fixture
def driver_h(login, demo, monkeypatch):
    """앞선 운송을 10:20에 마치고 26km를 35분 동안 와서 10:55에 도착하는 기사 H(기획서 시나리오 2-1)."""
    monkeypatch.setitem(lanes.LANES, ("GN", "GJ"), (50, 60))
    monkeypatch.setitem(lanes.LANES, ("GJ", "DJ"), (26, 35))
    signup("DRIVER", "driverh")
    client = login_as("driverh")
    vehicle = {"plate_no": "80바0008", "vehicle_type": "COLD", "capacity_kg": 1000}
    common = {"vehicle": vehicle, "deadhead_km": 1, "approach_min": 5}
    for origin, destination, start, end in (("GN", "GJ", 6, 11), ("DJ", "BS", 6, 15.75)):
        body = {
            "origin_hub_id": origin,
            "destination_hub_id": destination,
            "available_from": at(demo, start).isoformat(),
            "available_to": (at(demo, 0) + timedelta(hours=end)).isoformat(),
        }
        assert client.post("/api/driver/availability/", {**body, **common}).status_code == 201
    client.patch("/api/driver/me/", {"accepting_calls": True})
    early = at(demo, 8, 50).isoformat()
    shipper = login("shipper")
    previous = cold(
        shipper, demo, origin_hub_id="GN", destination_hub_id="GJ", preferred_at=early, latest_at=early,
        dispatch_mode="DIRECT",
    )  # fmt: skip
    base = f"/api/assignments/{client.post(f'/api/calls/{previous}/accept/').data['assignment_id']}"
    sha = {"content_sha256": client.get(f"{base}/contract/").data["content_sha256"]}
    for signer in (client, shipper):
        signer.post(f"{base}/contract/sign/", sha)
    for status in ("LOADED", "IN_TRANSIT"):
        assert client.post(f"{base}/status/", {"status": status}).status_code == 200
    return client


def test_scenario_2_1_grades_open_in_order_and_first_accept_wins(login, demo, clock, driver_h, scalar):
    shipper, a, b = login("shipper"), login("a"), login("b")
    found = find(shipper, pickup_at=at(demo, 11).isoformat()).data
    assert grades(found) == {"A": (1, True), "B": (1, False), "C": (1, False)}
    opens = [when(g["open_at"]) - clock.time for g in found["offering"]["grades"]]
    assert opens == [timedelta(0), timedelta(seconds=60), timedelta(seconds=180)]
    scores = scalar(
        "SELECT json_agg(model_score ORDER BY rank) FROM match_candidates JOIN offers USING(run_id,driver_id)"
        " WHERE request_id='1042'"
    )
    assert scores == [91.5, 67.3, 29.8]
    assert [len(cards(c)) for c in (b, a, driver_h)] == [1, 0, 0]

    clock.go(seconds=59)
    assert cards(a) == []
    hidden = scalar("SELECT offer_id FROM offers WHERE driver_id='A'")
    early = answer(a, {"offer_id": hidden})
    assert (early.status_code, early.data["code"]) == (409, "NOT_OPEN")
    clock.go(seconds=1)
    card = cards(a)[0]
    assert grades(shipper.get("/api/requests/1042/").data) == {"A": (1, True), "B": (1, True), "C": (1, False)}

    clock.go(seconds=20)
    assert answer(a, card).status_code == 201
    late = answer(b, {"offer_id": scalar("SELECT offer_id FROM offers WHERE driver_id='B'")})
    assert (late.status_code, late.data["code"]) == (409, "TAKEN")
    assert [c["cancel_reason"] for c in cards(b, "CANCELLED")] == ["TAKEN"]
    assert driver_h.get("/api/offers/").data == []  # 공개 전에 마감된 콜은 알리지 않는다
    clock.go(minutes=11)
    assert b.get("/api/offers/").data == []
    assert scalar("SELECT count(*) FROM offers WHERE request_id='1042'") == 3
    assert scalar("SELECT count(*) FROM assignments WHERE request_id='1042'") == 1


def test_card_has_fit_and_hides_scores(login, demo, clock):
    find(login("shipper"), pickup_at=at(demo, 11).isoformat())
    card = cards(login("b"))[0]
    fit = card["fit"]
    assert (when(fit["depart_at"]), when(fit["expected_unload_at"])) == (at(demo, 10, 40), at(demo, 15))
    assert (when(fit["work_ends_at"]), fit["remaining_min"]) == (at(demo, 17, 30), 150)
    assert (fit["deadhead_km"], fit["capacity_kg"], card["fare_per_km"]) == (9, 1000, 1200)
    text = str(card)
    for secret in ("grade", "score", "rank'", "open_at", "priority", "91.5", "recommend_reasons", "운송 후 여유"):
        assert secret not in text


def test_reject_opens_the_next_grade_and_all_rejected_is_on_hold(login, demo, clock):
    shipper, a, b = login("shipper"), login("a"), login("b")
    find(shipper, pickup_at=at(demo, 11).isoformat())
    clock.go(seconds=10)
    card = cards(b)[0]
    rejected = answer(b, card, "REJECTED")
    assert (rejected.status_code, rejected.data["response"]) == (200, "REJECTED")
    assert answer(b, card, "REJECTED").status_code == 200
    assert answer(b, card).data["code"] == "REJECTED"
    seen = shipper.get("/api/requests/1042/").data
    assert grades(seen)["B"] == (1, True) and seen["offering"]["rejected_count"] == 1
    assert answer(a, cards(a)[0], "REJECTED").status_code == 200
    held = shipper.get("/api/requests/1042/").data
    assert (held["status"], held["hold"]["available_slot_count"]) == ("ON_HOLD", 1)
    # 같은 시각으로 다시 찾으면 차수는 그대로이고, 거절했던 기사도 다시 받는다.
    again = find(shipper, revision=2).data
    assert (again["status"], again["revision"]) == ("OFFERING", 2)
    assert len(cards(b)) == 1


def test_expired_offers_put_the_request_on_hold(login, demo, clock):
    shipper, b = login("shipper"), login("b")
    find(shipper, pickup_at=at(demo, 11).isoformat())
    card = cards(b)[0]
    clock.go(seconds=599)
    assert len(cards(b)) == 1
    clock.go(seconds=1)
    late = answer(b, card)
    assert (late.status_code, late.data["code"]) == (409, "EXPIRED")
    assert shipper.get("/api/requests/1042/").data["status"] == "ON_HOLD"
    assert [c["offer_id"] for c in cards(b, "EXPIRED")] == [card["offer_id"]]


def test_shipper_view_and_job_close_expired_offers_without_drivers(login, demo, clock, scalar):
    shipper = login("shipper")
    find(shipper, pickup_at=at(demo, 11).isoformat())
    clock.go(minutes=10)
    assert shipper.get("/api/requests/1042/").data["status"] == "ON_HOLD"
    find(shipper, revision=2)
    clock.go(minutes=10)
    call_command("run_offers", once=True, verbosity=0)
    assert scalar("SELECT status FROM requests WHERE request_id='1042'") == "ON_HOLD"


def test_changing_time_again_closes_earlier_offers(login, demo, clock, scalar):
    shipper, b = login("shipper"), login("b")
    find(shipper, pickup_at=at(demo, 11).isoformat())
    card = cards(b)[0]
    changed = find(shipper, revision=2, pickup_at=at(demo, 10, 30).isoformat()).data
    assert (changed["revision"], changed["status"]) == (3, "OFFERING")
    assert answer(b, card).data["code"] == "REVISED"
    assert [c["cancel_reason"] for c in cards(b, "CANCELLED")] == ["REVISED"]
    assert scalar("SELECT count(*) FROM assignments") == 0


def test_find_again_errors(login, demo, clock):
    shipper = login("shipper")
    eleven = at(demo, 11).isoformat()
    assert find(shipper, "1041").data["code"] == "NOT_AUTO"
    assert find(shipper, "none").status_code == 404
    assert find(shipper, revision=9).data["code"] == "STALE_REQUEST"
    for bad in (at(demo, 10, 40), at(demo, 11, 30), at(demo, 9, 30)):
        assert find(shipper, pickup_at=bad.isoformat()).data["code"] == "INVALID_PICKUP"
    assert find(shipper, pickup_at=eleven).data["revision"] == 2
    assert find(shipper, revision=2).data["code"] == "ALREADY_OFFERING"
    assert find(shipper, revision=1, pickup_at=eleven).data["code"] == "STALE_REQUEST"
    signup("SHIPPER", "other")
    assert find(login_as("other")).status_code == 404
    assert find(login("a")).status_code == 403


def test_same_submission_sends_once(login, demo, clock, scalar):
    shipper = login("shipper")
    body = {"submission": "form-1", "pickup_at": at(demo, 11).isoformat()}
    one, two = find(shipper, **body), find(shipper, **body)
    assert (one.status_code, two.status_code) == (200, 200), two.data
    assert one.data == two.data and two.data["revision"] == 2
    assert scalar("SELECT count(*) FROM offers") == 2


def test_failed_lookup_restores_everything(login, demo, clock, scalar, monkeypatch):
    shipper, b = login("shipper"), login("b")
    find(shipper, pickup_at=at(demo, 11).isoformat())
    before = [scalar(f"SELECT json_agg(t ORDER BY t::text)::text FROM freight.{t} t") for t in ("requests", "offers")]

    def broken(*_):
        raise DatabaseError("connection lost")

    monkeypatch.setattr(offers, "shifts_for", broken)
    response = find(shipper, revision=2, pickup_at=at(demo, 10, 30).isoformat())
    assert (response.status_code, response.data["code"]) == (503, "LOOKUP_UNAVAILABLE")
    monkeypatch.undo()
    after = [scalar(f"SELECT json_agg(t ORDER BY t::text)::text FROM freight.{t} t") for t in ("requests", "offers")]
    assert after == before
    assert scalar("SELECT max(revision) FROM request_revisions WHERE request_id='1042'") == 2


def test_auto_registration_finds_drivers_at_once(login, demo, scalar, monkeypatch):
    shipper = login("shipper")
    eleven = at(demo, 11).isoformat()
    request_id = cold(shipper, demo, preferred_at=eleven, submission_id="r-1")
    row = shipper.get(f"/api/requests/{request_id}/").data
    assert row["status"] == "OFFERING" and grades(row)["A"] == (1, True)
    assert cold(shipper, demo, preferred_at=eleven, submission_id="r-1") == request_id
    assert scalar("SELECT count(*) FROM offers") == 2

    monkeypatch.setattr(offers, "shifts_for", lambda *_: (_ for _ in ()).throw(DatabaseError("down")))
    left = cold(shipper, demo, preferred_at=eleven, submission_id="r-2")
    monkeypatch.undo()
    assert shipper.get(f"/api/requests/{left}/").data["status"] == "OPEN"
    assert find(shipper, left).data["status"] == "OFFERING"


def test_driver_turning_calls_off_pauses_the_offer(login, demo, clock):
    b = login("b")
    find(login("shipper"), pickup_at=at(demo, 11).isoformat())
    card = cards(b)[0]
    b.patch("/api/driver/me/", {"accepting_calls": False})
    paused = answer(b, card)
    assert paused.status_code == 409 and paused.data["code"] == "OFF_DUTY"
    assert not cards(b)
    b.patch("/api/driver/me/", {"accepting_calls": True})
    assert [c["offer_id"] for c in cards(b)] == [card["offer_id"]]


def test_offer_of_another_driver_and_cancelled_request(login, demo, clock):
    shipper, a, b = login("shipper"), login("a"), login("b")
    find(shipper, pickup_at=at(demo, 11).isoformat())
    card = cards(b)[0]
    assert answer(a, card).status_code == 404
    assert answer(shipper, card).status_code == 403
    assert shipper.post("/api/requests/1042/cancel/").data["status"] == "CANCELLED"
    assert answer(b, card).data["code"] == "REQUEST_CANCELLED"


class Call:
    def __init__(self, run):
        self.run = run

    def post(self, _):
        return self.run()


@pytest.mark.parametrize("attempt", range(4))
def test_two_drivers_accept_at_once(login, demo, scalar, attempt):
    shipper, b = login("shipper"), login("b")
    # B와 같은 조건의 기사 C를 만들어 같은 등급으로 함께 공개한다.
    sql("UPDATE driver_availability c SET available_from=b.available_from,available_to=b.available_to,"
        "deadhead_km=b.deadhead_km,approach_min=b.approach_min FROM driver_availability b"
        " WHERE c.driver_id='C' AND b.driver_id='B'")  # fmt: skip
    eleven = at(demo, 11).isoformat()
    request_id = cold(shipper, demo, preferred_at=eleven, latest_at=eleven)
    pair = [(c, next(x for x in cards(c) if x["request_id"] == request_id)) for c in (b, login("c"))]
    results = race([(Call(lambda c=c, x=x: answer(c, x)), "") for c, x in pair])
    assert sorted(r.status_code for r in results) == [201, 409], [r.data for r in results]
    assert next(r for r in results if r.status_code == 409).data["code"] == "TAKEN"
    assert scalar("SELECT count(*) FROM assignments") == 1


@pytest.mark.parametrize("attempt", range(4))
def test_one_driver_accepts_two_overlapping_offers_at_once(login, demo, scalar, attempt):
    shipper, b = login("shipper"), login("b")
    eleven = at(demo, 11).isoformat()
    ids = [cold(shipper, demo, preferred_at=eleven, latest_at=eleven) for _ in range(2)]
    mine = [c for c in cards(b) if c["request_id"] in ids]
    assert len(mine) == 2
    results = race([(Call(lambda c=c: answer(b, c)), "") for c in mine])
    assert sorted(r.status_code for r in results) == [201, 409], [r.data for r in results]
    assert next(r for r in results if r.status_code == 409).data["code"] == "OVERLAP"
    assert scalar("SELECT count(*) FROM assignments") == 1


@pytest.mark.parametrize("attempt", range(4))
def test_change_time_and_accept_at_once(login, demo, scalar, attempt):
    """화주가 시각을 바꾸는 순간 기사가 수락하면 둘 중 하나만 된다."""
    shipper, b = login("shipper"), login("b")
    find(shipper, pickup_at=at(demo, 11).isoformat())
    card = cards(b)[0]
    change, accept = race(
        [
            (Call(lambda: find(shipper, revision=2, pickup_at=at(demo, 10, 30).isoformat())), ""),
            (Call(lambda: answer(b, card)), ""),
        ]
    )
    if accept.status_code == 201:
        assert change.data["code"] == "REQUEST_LOCKED"
    else:
        assert (accept.data["code"], change.status_code) == ("REVISED", 200)
    assert scalar("SELECT count(*) FROM assignments") == int(accept.status_code == 201)


def test_rules_never_commit_halfway(demo, scalar):
    """기사를 찾은 뒤 바깥 트랜잭션이 실패하면 콜도 함께 사라져야 한다."""
    shipper = Shipper.objects.get(pk="S1")
    with pytest.raises(RuntimeError), services.transaction.atomic():
        offers.find_drivers("1042", shipper, 1, "x", pickup_at=at(demo, 11))
        raise RuntimeError
    assert scalar("SELECT count(*) FROM offers") == 0
    assert scalar("SELECT current_revision FROM requests WHERE request_id='1042'") == 1
    assert Driver.objects.count() == 8


def test_paused_offer_expires_and_is_not_restored(login, demo, clock):
    shipper, b = login("shipper"), login("b")
    find(shipper, pickup_at=at(demo, 11).isoformat())
    card = cards(b)[0]
    b.patch("/api/driver/me/", {"accepting_calls": False})
    assert answer(b, card).data["code"] == "OFF_DUTY"
    clock.go(minutes=10)
    call_command("run_offers", once=True, verbosity=0)
    b.patch("/api/driver/me/", {"accepting_calls": True})
    assert cards(b) == []
    assert [c["offer_id"] for c in cards(b, "EXPIRED")] == [card["offer_id"]]
    result = answer(b, card)
    assert (result.status_code, result.data["code"]) == (409, "EXPIRED")


def test_off_highest_grade_advances_next_grade_immediately(login, demo, clock, scalar):
    shipper, a, b = login("shipper"), login("a"), login("b")
    assert find(shipper, pickup_at=at(demo, 11).isoformat()).status_code == 200
    card = cards(b)[0]
    assert cards(a) == []
    clock.go(seconds=5)
    assert b.patch("/api/driver/me/", {"accepting_calls": False}).status_code == 200
    assert cards(b) == []
    assert len(cards(a)) == 1
    assert scalar("SELECT response FROM offers WHERE offer_id=%s", card["offer_id"]) == "PENDING"
    assert grades(shipper.get("/api/requests/1042/").data)["B"] == (1, True)
    assert b.patch("/api/driver/me/", {"accepting_calls": True}).status_code == 200
    assert [c["offer_id"] for c in cards(b)] == [card["offer_id"]]


def test_only_candidate_off_holds_and_on_restores_same_revision(login, demo, clock, scalar):
    shipper, a = login("shipper"), login("a")
    assert find(shipper, pickup_at=at(demo, 10, 30).isoformat()).status_code == 200
    card = cards(a)[0]
    clock.go(seconds=5)
    a.patch("/api/driver/me/", {"accepting_calls": False})
    held = shipper.get("/api/requests/1042/").data
    assert (held["status"], held["revision"]) == ("ON_HOLD", 2)
    assert when(held["hold"]["paused_until"]) == when(card["expires_at"])
    assert cards(a) == []
    assert answer(a, card).data["code"] == "OFF_DUTY"
    retry = find(shipper, revision=2)
    assert (retry.status_code, retry.data["code"]) == (409, "PAUSED_OFFERS")
    assert scalar("SELECT count(*) FROM offers WHERE request_id='1042'") == 1
    a.patch("/api/driver/me/", {"accepting_calls": True})
    restored = shipper.get("/api/requests/1042/").data
    assert (restored["status"], restored["revision"], restored["hold"]) == ("OFFERING", 2, None)
    new_card = cards(a)[0]
    assert new_card["offer_id"] == card["offer_id"]
    assert new_card["expires_at"] == card["expires_at"]
    assert answer(a, new_card).status_code == 201


@pytest.mark.parametrize("action", ["expire", "cancel", "revise", "invalid"])
def test_hold_does_not_restore_closed_or_invalid_offer(login, demo, clock, scalar, action):
    shipper, a = login("shipper"), login("a")
    assert find(shipper, pickup_at=at(demo, 10, 30).isoformat()).status_code == 200
    card = cards(a)[0]
    a.patch("/api/driver/me/", {"accepting_calls": False})
    assert shipper.get("/api/requests/1042/").data["status"] == "ON_HOLD"
    if action == "expire":
        clock.go(minutes=10)
        call_command("run_offers", once=True, verbosity=0)
    elif action == "cancel":
        assert shipper.post("/api/requests/1042/cancel/").status_code == 200
    elif action == "revise":
        assert find(shipper, revision=2, pickup_at=at(demo, 11).isoformat()).status_code == 200
    else:
        sql("UPDATE vehicles SET capacity_kg=1 WHERE vehicle_id=(SELECT vehicle_id FROM offers WHERE offer_id=%s)", card["offer_id"])
    a.patch("/api/driver/me/", {"accepting_calls": True})
    assert card["offer_id"] not in {c["offer_id"] for c in cards(a)}
    assert scalar("SELECT response FROM offers WHERE offer_id=%s", card["offer_id"]) in ("EXPIRED", "CANCELLED")
