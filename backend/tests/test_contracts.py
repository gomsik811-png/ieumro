"""계약서: 같은 제안을 여러 번 수락해도 1건이고, 내용은 수락한 조건과 같으며, 나중에 원본이 바뀌어도 그대로다."""

from datetime import datetime, timedelta

import pytest
from django.core.management import call_command
from django.db import DatabaseError, transaction
from django.utils import timezone

from dispatch.models import Contract, Hub, Request, Shipper, Trip, Vehicle

from .test_dispatch import ACCEPT, at, new_request, race
from .test_matching import answer, cards, clock, find  # noqa: F401
from .test_schedule_api import Send


def when(text):
    return datetime.fromisoformat(text)


def contract_of(client, assignment_id):
    response = client.get(f"/api/assignments/{assignment_id}/contract/")
    assert response.status_code == 200, response.data
    return response.data


def counts(scalar):
    return tuple(scalar(f"SELECT count(*) FROM {t}") for t in ("trips", "assignments", "contracts"))


@pytest.mark.parametrize("attempt", range(3))
def test_same_offer_accepted_twice_at_once(login, demo, clock, scalar, attempt):  # noqa: F811
    """12/31 시험. 1042를 동시에 두 번 수락하고 한 번 더 눌러도 배차와 계약서는 각각 1건이다."""
    shipper, a = login("shipper"), login("a")
    find(shipper, pickup_at=at(demo, 10, 30).isoformat())
    card = cards(a)[0]
    url = f"/api/offers/{card['offer_id']}/respond/"
    results = race([(Send(a.post, {"response": "ACCEPTED"}), url)] * 2)
    assert sorted(r.status_code for r in results) == [200, 201], [r.data for r in results]
    again = answer(a, card)
    assert again.status_code == 200
    assert {r.data["assignment_id"] for r in (*results, again)} == {again.data["assignment_id"]}
    assert counts(scalar) == (1, 1, 1)


def test_rematched_contract_matches_what_was_accepted(login, demo, clock):  # noqa: F811
    """시나리오 4. 처음 희망한 10:00이 아니라 수락한 10:30의 조건이 들어간다."""
    shipper, a = login("shipper"), login("a")
    due = demo + timedelta(days=30)
    Request.objects.get(pk="1042").revisions.update(
        payment_due_on=due, loading_requester_name="박상차", loading_requester_phone="010-1111-2222"
    )
    find(shipper, pickup_at=at(demo, 10, 30).isoformat())
    card = cards(a)[0]
    assert card["payment_due_on"] == due.isoformat()  # 수락하기 전에 보인다.
    contract = contract_of(a, answer(a, card).data["assignment_id"])
    terms = contract["terms"]
    assert (terms["request_id"], terms["request_revision"], contract["version"]) == ("1042", 2, 1)
    assert when(terms["pickup_at"]) == when(card["pickup_at"]) == at(demo, 10, 30)
    assert when(terms["expected_dropoff_at"]) == when(card["fit"]["expected_unload_at"]) == at(demo, 14, 30)
    assert contract["contract_fare_krw"] == terms["fare_krw"] == card["fare_krw"] == 312000
    assert contract["payment_due_on"] == due.isoformat()
    assert terms["loading_requester"] == {"name": "박상차", "phone": "010-1111-2222"}


def test_every_term_comes_from_the_request(login, demo):
    """등록 화면에서 보낸 값이 계약서까지 그대로 간다."""
    Shipper.objects.filter(pk="S1").update(contact_name="김담당", contact_phone="02-123-4567")
    due = demo + timedelta(days=15)
    created = new_request(
        login("shipper"), demo, cargo_category="사과", category_code="PRODUCE", weight_kg=900,
        length_cm=100, width_cm=80, height_cm=50, quantity=4, latest_at=at(demo, 9, 30).isoformat(),
        delivery_deadline_at=at(demo, 18).isoformat(), fare_krw=123000, allow_consolidation=True,
        payment_due_on=due.isoformat(), loading_requester_name="박상차", loading_requester_phone="010-1111-2222",
    )  # fmt: skip
    assert created.status_code == 201, created.data
    assert created.data["payment_due_on"] == due.isoformat()
    d3 = login("d3")
    accepted = d3.post(f"/api/calls/{created.data['request_id']}/accept/")
    assert accepted.status_code == 201, accepted.data
    contract = contract_of(d3, accepted.data["assignment_id"])
    terms = dict(contract["terms"])
    times = {k: when(terms.pop(k)) for k in ("pickup_at", "pickup_latest_at", "expected_dropoff_at", "delivery_deadline_at")}
    assert times == {
        "pickup_at": at(demo, 9), "pickup_latest_at": at(demo, 9, 30),
        "expected_dropoff_at": when(accepted.data["expected_unload_at"]), "delivery_deadline_at": at(demo, 18),
    }  # fmt: skip
    origin, destination = Hub.objects.get(pk="YI"), Hub.objects.get(pk="HS")
    assert terms == {
        "request_id": created.data["request_id"], "request_revision": 1,
        "shipper": {"name": "시연 화주", "contact_name": "김담당", "phone": "02-123-4567"},
        "loading_requester": {"name": "박상차", "phone": "010-1111-2222"},
        "driver": {"name": "기사 D3", "phone": None},
        "vehicle": {"plate_no": Vehicle.objects.get(pk="V-D3").plate_no, "vehicle_type": "DRY",
                    "body_type": "윙바디", "tonnage_class": "3.5톤", "capacity_kg": 3000},
        "cargo": [{"category": "사과", "category_name": "상온 농산물", "quantity": 4, "weight_kg": 900,
                   "volume_m3": 1.6, "length_m": 1, "width_m": 0.8, "height_m": 0.5}],
        "origin": {"name": origin.name, "address": origin.address},
        "destination": {"name": destination.name, "address": destination.address},
        "allow_consolidation": True, "fare_krw": 123000,
        "extra_cost_rule": "화주가 승인한 추가 비용만 정산액에 더한다.",
        "receiver_name": None,
    }  # fmt: skip
    assert contract["contract_fare_krw"] == 123000 and contract["payment_due_on"] == due.isoformat()


def test_optional_terms_and_bad_input(login, demo):
    shipper, d3 = login("shipper"), login("d3")
    for bad in (
        {"payment_due_on": (timezone.localdate() - timedelta(days=1)).isoformat()},
        {"loading_requester_phone": "010-1111-2222"},
    ):
        refused = new_request(shipper, demo, **bad)
        assert (refused.status_code, refused.data["code"]) == (400, "INVALID_INPUT")
    Shipper.objects.filter(pk="S1").update(contact_phone="02-123-4567")
    contract = contract_of(d3, d3.post(ACCEPT).data["assignment_id"])
    # 화물적재요청자를 따로 적지 않으면 화주가 요청자다.
    assert contract["terms"]["loading_requester"] == {"name": "시연 화주", "phone": "02-123-4567"}
    assert contract["payment_due_on"] is None


def test_later_changes_do_not_touch_the_contract(login):
    d3 = login("d3")
    before = contract_of(d3, d3.post(ACCEPT).data["assignment_id"])
    Shipper.objects.filter(pk="S1").update(display_name="바뀐 화주")
    Hub.objects.filter(pk="YI").update(name="바뀐 거점")
    Vehicle.objects.filter(pk="V-D3").update(plate_no="99바9999", body_type="CARGO")
    assert contract_of(d3, Contract.objects.get().assignment_id) == before
    for change in ({"contract_fare_krw": 1}, {"terms": {}}, {"payment_due_on": "2030-01-01"}):
        with pytest.raises(DatabaseError, match="CONTRACT_IMMUTABLE"), transaction.atomic():
            Contract.objects.update(**change)


def test_signature_time_and_order(login, scalar):
    d3, shipper = login("d3"), login("shipper")
    assignment_id = d3.post(ACCEPT).data["assignment_id"]
    contract = contract_of(d3, assignment_id)
    assert contract["signatures"] == []
    sign = {"content_sha256": contract["content_sha256"]}
    url = f"/api/assignments/{assignment_id}/contract/sign/"
    results = race([(Send(client.post, sign), url) for client in (d3, shipper)])
    assert [r.status_code for r in results] == [200, 200], [r.data for r in results]
    done = contract_of(shipper, assignment_id)
    assert (done["status"], done["content_sha256"]) == ("SIGNED", contract["content_sha256"])
    assert {x["role"] for x in done["signatures"]} == {"DRIVER", "SHIPPER"}
    assert all(x["signed_at"] for x in done["signatures"])
    assert "account" not in str(done)  # 로그인 계정 번호는 보내지 않는다.


def test_add_on_contract_uses_the_offered_times(login, demo):
    """혼적은 09:00부터 실을 수 있어도 실제로 들르는 시각이 다르다. 제안에서 본 시각을 계약서에 적는다."""
    call_command("seed_demo", reset=True, date=demo, add_ons=True, verbosity=0)
    trip, g = Trip.objects.get(driver_id="G"), login("g")
    g.post(f"/api/trips/{trip.pk}/add-ons/")
    offer = next(x for x in g.get(f"/api/offers/?trip_id={trip.pk}").data if x["request_id"] == "1061")
    accepted = answer(g, offer)
    contract = contract_of(g, accepted.data["assignment_id"])
    terms = contract["terms"]
    assert when(terms["pickup_at"]) == when(offer["add_on"]["load_at"]) > at(demo, 9)
    assert when(terms["expected_dropoff_at"]) == when(offer["fit"]["expected_unload_at"])
    assert contract["contract_fare_krw"] == offer["fare_krw"] == 80000
    assert terms["shipper"]["name"] == "시연 화주 2"
