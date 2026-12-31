"""기사 기다리기와, 입력한 주소까지의 거리 보정."""

import pytest
from django.core.management import call_command

from dispatch import offers
from dispatch.models import Availability, Offer

from .test_dispatch import at, new_request
from .test_fare_compare import body
from .test_matching import answer, cards, find
from .test_places import BUSAN, DAEJEON, answer as road, kakao  # noqa: F401

URL = "/api/requests/{}/waiting/"


@pytest.fixture
def held(login, demo):
    """1043(광주 → 강릉)은 맞는 기사가 없어 보류된다."""
    shipper = login("shipper")
    assert find(shipper, "1043").data["status"] == "ON_HOLD"
    return shipper


def add_driver(demo):
    Availability.objects.filter(pk="AV-D").update(origin_hub_id="GJ", destination_hub_id="GN", available_to=at(demo, 23))


def status(client, rid="1043"):
    return client.get(f"/api/requests/{rid}/").data["status"]


def test_a_new_driver_gets_the_call_automatically(held, login, demo, scalar):
    assert held.get("/api/requests/1043/").data["waiting"] is False
    add_driver(demo)
    assert offers.search_waiting() == 0  # 켜지 않은 요청은 그대로 둔다
    assert held.put(URL.format("1043"), {"waiting": True}).data["waiting"] is True
    call_command("run_offers", once=True, verbosity=0)
    assert status(held) == "OFFERING"
    offer = cards(login("d"))[0]
    assert offer["request_id"] == "1043"
    assert offers.search_waiting() == 0
    assert answer(login("d"), offer).status_code == 201
    assert held.put(URL.format("1043"), {"waiting": True}).data["code"] == "REQUEST_LOCKED"


def test_refused_driver_is_not_asked_again(held, login, demo):
    add_driver(demo)
    held.put(URL.format("1043"), {"waiting": True})
    assert offers.search_waiting() == 1
    assert answer(login("d"), cards(login("d"))[0], "REJECTED").status_code == 200
    assert status(held) == "ON_HOLD"
    assert offers.search_waiting() == 0
    assert Offer.objects.filter(request_id="1043").count() == 1
    # 다른 기사가 새로 생기면 그 기사에게만 보낸다. 거절한 D에게는 다시 가지 않는다.
    Availability.objects.filter(pk="AV-F").update(origin_hub_id="GJ", destination_hub_id="GN", available_to=at(demo, 23))
    assert offers.search_waiting() == 1
    assert list(Offer.objects.filter(request_id="1043", response="PENDING").values_list("driver_id", flat=True)) == ["F"]
    assert cards(login("d")) == []
    assert Offer.objects.filter(request_id="1043", driver_id="D").count() == 1


def test_nothing_happens_without_a_driver_or_after_turning_off(held, demo):
    held.put(URL.format("1043"), {"waiting": True})
    assert offers.search_waiting() == 0 and status(held) == "ON_HOLD"
    held.put(URL.format("1043"), {"waiting": False})
    add_driver(demo)
    assert offers.search_waiting() == 0


def test_who_can_wait(held, login):
    assert held.put(URL.format("1041"), {"waiting": True}).data["code"] == "NOT_AUTO"
    assert held.put(URL.format("9999"), {"waiting": True}).status_code == 404
    assert held.put(URL.format("1043"), {}).data["code"] == "INVALID_INPUT"
    assert login("d3").put(URL.format("1043"), {"waiting": True}).status_code == 403


def test_distance_to_the_address_is_added_to_the_hub_distance(login, demo, kakao, scalar):  # noqa: F811
    """기사가 등록한 거리는 거점까지다. 거점에서 약 11km 떨어진 상차지면 그만큼 더 간다."""
    away = {"origin_address": "경기도 용인시 처인구 남사읍 1", "origin_lat": "37.193509", "origin_lon": "127.200000",
            "destination_hub_id": "HS"}
    shipper, d3 = login("shipper"), login("d3")
    rid = new_request(shipper, demo, **away).data["request_id"]
    call = next(c for c in d3.get("/api/calls/").data if c["request_id"] == rid)
    plain = next(c for c in d3.get("/api/calls/").data if c["request_id"] == "1041")
    assert (plain["fit"]["deadhead_km"], float(call["fit"]["deadhead_km"])) == (6, 21.1)
    assert call["can_accept"], call["reasons"]
    assert d3.post(f"/api/calls/{rid}/accept/").status_code == 201
    # 예약 시간도 늘어난 이동 시간만큼 일찍 시작해야 한다. 15분 + 처음 10km 24분 + 나머지 5.1km 6분
    assert scalar("SELECT extract(epoch FROM selected_pickup_at-reserved_from)/60 FROM trips,request_revisions WHERE request_id=%s", rid) == 45


def test_driver_too_far_from_the_address_is_excluded(login, demo, kakao):  # noqa: F811
    kakao.reply = road(248.7, 178 * 60)
    far = DAEJEON | BUSAN | {"origin_lon": "127.230000"}  # 거점에서 약 16km, 도로로 22km
    shipper = login("shipper")
    slots = shipper.post("/api/requests/slots/preview/", body(demo, **far)["request"]).data["slots"]
    # B는 거점까지 9km라 30km를 넘고, A는 거리는 되지만 11시에도 도착할 수 없다. 9시부터 일하는 C만 10시에 갈 수 있다.
    assert [slot["eligible_count"] for slot in slots] == [1, 0, 0]
