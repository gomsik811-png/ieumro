"""운행 일정 수정·삭제와 내 정보: 확정된 배차는 지키고, 받은 추천 콜은 새 조건으로 다시 검사한다."""

from threading import Thread

import pytest
from django.db import connection

from dispatch.models import Availability, Driver

from model import dispatch as rules

from .test_api import login_as, signup
from .test_dispatch import ACCEPT, at, confirm_receipt, race
from .test_matching import answer, cards, clock, find  # noqa: F401

LIST = "/api/driver/availability/"
D3 = f"{LIST}AV-D3/"


class Send:
    """race()는 주소만 보내므로 방법과 본문을 묶는다."""

    def __init__(self, call, *body):
        self.call, self.body = call, body

    def post(self, url):
        return self.call(url, *self.body)


def body(day, **extra):
    return {
        "origin_hub_id": "YI", "destination_hub_id": "HS", "deadhead_km": 5, "approach_min": 10,
        "available_from": at(day, 7).isoformat(), "available_to": at(day, 13).isoformat(), **extra,
    }  # fmt: skip


def finish(driver, shipper, assignment_id):
    base = f"/api/assignments/{assignment_id}"
    sha = {"content_sha256": driver.get(f"{base}/contract/").data["content_sha256"]}
    for client in (driver, shipper):
        client.post(f"{base}/contract/sign/", sha)
    for status in ("LOADED", "IN_TRANSIT", "COMPLETED"):
        if status == "COMPLETED":
            confirm_receipt(base)
        assert driver.post(f"{base}/status/", {"status": status}).status_code == 200


def test_edit_changes_only_what_was_sent(login, demo):
    d3 = login("d3")
    before = d3.get(LIST).data[0]
    assert d3.get("/api/calls/").data[0]["can_accept"] is True
    short = d3.patch(D3, {"available_to": at(demo, 10).isoformat()})
    assert short.status_code == 200, short.data
    assert {k for k in before if before[k] != short.data[k]} == {"available_to"}
    assert d3.get(LIST).data == [short.data]
    assert [r["code"] for r in d3.get("/api/calls/").data[0]["reasons"]] == ["TOO_LATE"]
    assert d3.patch(D3, {"prefers_destination": None}).data["prefers_destination"] is None


@pytest.mark.parametrize(
    ("change", "field"),
    [({"available_to": 7}, "available_to"), ({"available_from": 13}, "available_to"),
     ({"approach_min": -1}, "approach_min"), ({"vehicle": {"plate_no": "1"}}, "vehicle"),
     ({"vehicle_id": "V-D1"}, "vehicle_id")],
)  # fmt: skip
def test_wrong_edit_is_refused(login, demo, change, field):
    change = {k: at(demo, v).isoformat() if k.startswith("available") else v for k, v in change.items()}
    d3 = login("d3")
    before = d3.get(LIST).data
    response = d3.patch(D3, change)
    assert (response.status_code, set(response.data["fields"])) == (400, {field})
    same_hub = d3.patch(D3, {"destination_hub_id": before[0]["origin_hub_id"]})
    assert (same_hub.status_code, same_hub.data["code"]) == (400, "INVALID_HUB")
    assert d3.get(LIST).data == before


def test_deleted_schedule_is_not_used_but_history_stays(login, scalar):
    d3 = login("d3")
    assert d3.delete(D3).status_code == 204
    assert d3.delete(D3).status_code == 204  # 다시 보내도 같은 결과
    assert d3.get(LIST).data == []
    refused = d3.post(ACCEPT)
    assert (refused.status_code, refused.data["reasons"][0]["code"]) == (422, "MISSING_DATA")
    assert d3.patch(D3, {"approach_min": 1}).data["code"] == "SCHEDULE_NOT_FOUND"
    assert scalar("SELECT count(*) FROM driver_availability WHERE availability_id='AV-D3'") == 1


def test_only_my_schedule(login):
    d1 = login("d1")
    for response in (d1.patch(D3, {"approach_min": 1}), d1.delete(D3)):
        assert (response.status_code, response.data["code"]) == (404, "SCHEDULE_NOT_FOUND")
    assert login("shipper").delete(D3).status_code == 403
    assert Availability.objects.filter(pk="AV-D3").exists()


def test_confirmed_assignment_locks_the_schedule(login, demo):
    d3, shipper = login("d3"), login("shipper")
    assignment_id = d3.post(ACCEPT).data["assignment_id"]
    vehicle_id = d3.get(LIST).data[0]["vehicle"]["vehicle_id"]
    hours = {"available_from": at(demo, 14).isoformat(), "available_to": at(demo, 18).isoformat()}
    other = d3.post(LIST, body(demo, vehicle_id=vehicle_id, **hours)).data["availability_id"]
    for response in (d3.patch(D3, {"approach_min": 1}), d3.delete(D3)):
        assert (response.status_code, response.data["code"]) == (409, "SCHEDULE_IN_USE")
    # 배차와 겹치지 않는 다른 일정은 바꿀 수 있다.
    assert d3.patch(f"{LIST}{other}/", {"approach_min": 1}).status_code == 200
    finish(d3, shipper, assignment_id)
    assert d3.delete(D3).status_code == 204
    assert d3.get(f"/api/assignments/{assignment_id}/").status_code == 200


@pytest.mark.parametrize("change", ["delete", "shorten"])
def test_pending_offer_is_closed(login, demo, clock, scalar, change):  # noqa: F811
    b = login("b")
    find(login("shipper"), pickup_at=at(demo, 11).isoformat())
    card = cards(b)[0]
    if change == "delete":
        assert b.delete(f"{LIST}AV-B/").status_code == 204
    else:
        assert b.patch(f"{LIST}AV-B/", {"available_to": at(demo, 12).isoformat()}).status_code == 200
    assert scalar("SELECT cancel_reason FROM offers WHERE offer_id=%s", card["offer_id"]) == "INELIGIBLE"
    assert cards(b) == []
    assert answer(b, card).data["code"] == "INELIGIBLE"


@pytest.mark.parametrize("attempt", range(4))
def test_accept_and_delete_at_once(login, attempt):
    d3 = login("d3")
    accepted, deleted = race([(d3, ACCEPT), (Send(d3.delete), D3)])
    assert (accepted.status_code, deleted.status_code) in {(201, 409), (422, 204)}


def test_delete_between_offer_check_and_confirm(login, demo, clock, monkeypatch):  # noqa: F811
    """추천 콜 수락이 일정을 확인한 뒤 확정하기 전에 삭제가 끼어들지 못한다."""
    b, deleted, recheck = login("b"), [], rules.recheck
    find(login("shipper"), pickup_at=at(demo, 11).isoformat())
    card = cards(b)[0]

    def delete():
        try:
            deleted.append(b.delete(f"{LIST}AV-B/"))
        finally:
            connection.close()

    thread = Thread(target=delete)

    def paused(*args, **kwargs):
        recheck(*args, **kwargs)
        if thread.ident is None:
            thread.start()
            thread.join(1)  # 막혀 있지 않으면 이 사이에 삭제가 끝난다.

    monkeypatch.setattr(rules, "recheck", paused)
    accepted = answer(b, card)
    thread.join(20)
    assert (accepted.status_code, deleted[0].status_code) == (201, 409)


def test_register_with_my_vehicle_and_submission_id(login, demo):
    d3 = login("d3")
    vehicle = d3.get(LIST).data[0]["vehicle"]
    data = body(demo, vehicle_id=vehicle["vehicle_id"], submission_id="one")
    first, again = d3.post(LIST, data), d3.post(LIST, data)
    assert (first.status_code, again.status_code) == (201, 200), first.data
    assert first.data == again.data and first.data["vehicle"] == vehicle
    assert len(d3.get(LIST).data) == 2
    taken = login("d1").post(LIST, body(demo, vehicle_id=vehicle["vehicle_id"]))
    assert (taken.status_code, set(taken.data["fields"])) == (400, {"vehicle_id"})
    for wrong in (body(demo), {**data, "vehicle": {"plate_no": "1", "vehicle_type": "DRY", "capacity_kg": 1}}):
        assert set(d3.post(LIST, wrong).data["fields"]) == {"vehicle"}


def test_same_submission_at_once(login, demo):
    d3 = login("d3")
    data = body(demo, vehicle_id=d3.get(LIST).data[0]["vehicle"]["vehicle_id"], submission_id="tap")
    results = race([(Send(d3.post, data), LIST)] * 2)
    assert sorted(r.status_code for r in results) == [200, 201]


def test_deleting_does_not_give_the_vehicle_away(login, demo):
    d3 = login("d3")
    vehicle = {k: v for k, v in d3.get(LIST).data[0]["vehicle"].items() if k != "vehicle_id"}
    assert d3.delete(D3).status_code == 204
    assert login("d1").post(LIST, body(demo, vehicle=vehicle)).data["code"] == "VEHICLE_MISMATCH"
    assert d3.post(LIST, body(demo, vehicle=vehicle)).status_code == 201


def test_my_name_and_phone(login):
    assert signup("DRIVER", "newdriver", phone="010-1234-5678").status_code == 201
    driver = login_as("newdriver")
    me = driver.get("/api/me/").data
    assert (me["contact_phone"], me["approval_status"]) == ("010-1234-5678", "APPROVED")
    changed = driver.patch("/api/driver/me/", {"display_name": "새 이름", "contact_phone": "010-0000-0000"})
    assert changed.data == {**me, "display_name": "새 이름", "contact_phone": "010-0000-0000"}
    assert driver.patch("/api/driver/me/", {"contact_phone": None}).data["contact_phone"] is None
    assert "contact_phone" not in login("shipper").get("/api/me/").data
    for wrong in ({}, {"display_name": " "}, {"contact_phone": "0" * 21}, {"approval_status": "APPROVED"}):
        assert driver.patch("/api/driver/me/", wrong).status_code == 400
    assert Driver.objects.get(display_name="새 이름").accepting_calls is False


def test_contract_keeps_the_name_at_accept(login):
    d3 = login("d3")
    url = f"/api/assignments/{d3.post(ACCEPT).data['assignment_id']}/contract/"
    before = d3.get(url).data
    d3.patch("/api/driver/me/", {"display_name": "바뀐 이름"})
    assert d3.get(url).data == before
