"""주소로 등록하기: 도로 거리, 가까운 거점, 배차 전후에 보이는 주소."""

import json
import urllib.error

import pytest
from django.core.cache import cache
from rest_framework.test import APIClient

from dispatch import places
from dispatch.models import Hub

from .test_dispatch import at, new_request
from .test_fare_compare import SLOTS, URL, body
from .test_transport import move, sign

PREVIEW = "/api/routes/preview/"
DAEJEON = {"origin_address": "대전광역시 대덕구 한밭대로 1027, 2층", "origin_lat": "36.355000", "origin_lon": "127.420000"}
BUSAN = {"destination_address": "부산광역시 강서구 제도로 1100", "destination_lat": "35.210000", "destination_lon": "128.930000"}
YONGIN = {"origin_address": "경기도 용인시 처인구 원삼면 죽양대로 1700", "origin_lat": "37.190000", "origin_lon": "127.320000"}
HWASEONG = {"destination_address": "경기도 화성시 팔탄면 푸른들판로 500", "destination_lat": "37.150000", "destination_lon": "126.900000"}
SEOUL = {"origin_address": "서울특별시 송파구 양재대로 932", "origin_lat": "37.494538", "origin_lon": "127.108714"}
# test_dispatch.new_request는 거점을 채워 보내므로, 주소로 보낼 때도 거점이 무시되는지 함께 확인된다.


def answer(km=61.24, seconds=3601, code=0):
    ways = [{"vertexes": [127.32, 37.19, 127.1, 37.17]}, {"vertexes": [127.0, 37.16, 126.9, 37.15]}]
    return {"routes": [{
        "result_code": code,
        "summary": {"distance": int(km * 1000), "duration": seconds, "fare": {"toll": 5800}},
        "sections": [{"roads": ways}],
    }]}


@pytest.fixture
def kakao(monkeypatch):
    """실제로 부르지 않고 물어본 구간을 모은다."""
    cache.clear()
    asked = []

    def fetch(start, end):
        asked.append((start, end))
        return fetch.reply

    fetch.reply = answer()
    monkeypatch.setattr(places, "_fetch", fetch)
    fetch.asked = asked
    yield fetch
    cache.clear()


def result(response):
    return response.status_code, response.data.get("code")


def test_preview_tells_the_distance_and_the_hub(login, kakao):
    shipper = login("shipper")
    found = shipper.post(PREVIEW, YONGIN | HWASEONG)
    assert found.status_code == 200, found.data
    data = found.data
    assert (data["route_km"], data["drive_min"], data["toll_krw"], data["problem"]) == (61.2, 61, 5800, None)
    assert (data["origin_area"], data["origin_hub"]["hub_id"]) == ("용인", "YI")
    assert (data["destination_area"], data["destination_hub"]["hub_id"]) == ("화성", "HS")
    # 카카오는 경도를 먼저 받는다. 같은 구간은 다시 묻지 않는다.
    shipper.post(PREVIEW, YONGIN | HWASEONG)
    assert kakao.asked == [("127.32000,37.19000", "126.90000,37.15000")]


def test_one_side_may_stay_a_hub(login, kakao):
    data = login("shipper").post(PREVIEW, YONGIN | {"destination_hub_id": "HS"}).data
    assert (data["destination_area"], data["destination_hub"]["hub_id"]) == ("화성", "HS")
    assert kakao.asked == [("127.32000,37.19000", "126.90003,37.15556")]


def test_two_hubs_without_a_fixed_distance_use_the_road(login, demo, kakao, scalar):
    """정해 둔 시연 구간이 아닌 거점끼리도 거리를 미리 보고 등록할 수 있다."""
    shipper, ends = login("shipper"), {"origin_hub_id": "YI", "destination_hub_id": "BS"}
    kakao.reply = answer(km=350.04, seconds=14_400)
    assert shipper.post(PREVIEW, ends).data["route_km"] == 350.0
    created = new_request(shipper, demo, **ends)
    assert created.status_code == 201, created.data
    assert (created.data["route_km"], created.data["drive_min"], created.data["by_address"]) == (350.0, 240, False)
    assert shipper.get("/api/hubs/path/", ends).data["path"]
    assert len(kakao.asked) == 1  # 한 번 구한 거리를 함께 쓴다.
    assert scalar("SELECT time_source FROM request_revisions WHERE request_id=%s", created.data["request_id"]) == "KAKAO"


def test_fixed_demo_distance_does_not_ask_kakao(login, demo, kakao):
    found = login("shipper").post(PREVIEW, {"origin_hub_id": "YI", "destination_hub_id": "HS"}).data
    assert (found["route_km"], found["drive_min"], found["toll_krw"], found["problem"], kakao.asked) == (55, 80, None, None, [])


def test_hub_without_a_location_says_why(login, demo, kakao):
    Hub.objects.create(hub_id="SE", hub_type="WAREHOUSE", name="서울 가상 거점", address="서울 (가상)", area="서울",
                       region_id="11000", data_mode="DEMO")
    shipper, ends = login("shipper"), {"origin_hub_id": "YI", "destination_hub_id": "SE"}
    for refused in (shipper.post(PREVIEW, ends), new_request(shipper, demo, **ends)):
        assert result(refused) == (400, "LANE_NOT_SUPPORTED")
        assert "위치가 등록되지 않아" in refused.data["message"]
    assert shipper.get("/api/hubs/path/", ends).data["path"] == [] and kakao.asked == []


def test_far_address_shows_the_fare_but_cannot_be_registered(login, demo, kakao):
    shipper = login("shipper")
    data = shipper.post(PREVIEW, SEOUL | HWASEONG).data
    assert (data["origin_hub"], data["route_km"]) == (None, 61.2)
    assert "상차지 근처에는 아직 운행하는 기사가 없습니다" in data["problem"]
    quote = shipper.post("/api/requests/fare/preview/", SEOUL | HWASEONG | {
        "required_type": "DRY", "weight_kg": 500, "body_type": "CARGO", "tonnage_class": "T1"})
    assert (quote.data["status"], quote.data["route_km"], quote.data["distance_source"]) == ("OK", 61.2, "KAKAO")
    # 카카오 응답 61.2km, 1톤 카고의 원본 예측 93,181원은 참고값 93,200원으로 제공한다.
    assert quote.data["estimate_krw"] == 93200
    assert result(new_request(shipper, demo, **SEOUL, **HWASEONG)) == (400, "PLACE_NOT_SERVED")


def test_both_ends_near_one_hub(login, demo, kakao):
    near = {f"destination_{k}": v for k, v in (("address", "경기도 용인시 처인구 원삼면 1"), ("lat", "37.2"), ("lon", "127.33"))}
    assert result(new_request(login("shipper"), demo, **YONGIN, **near)) == (400, "SAME_HUB")


@pytest.mark.parametrize("bad", [
    {"origin_address": "경기도 용인시"},
    {**YONGIN, "origin_lat": "0"},
    {**YONGIN, "allow_consolidation": True, "volume_m3": "1"},
])
def test_incomplete_address_is_refused(login, demo, kakao, bad):
    assert result(new_request(login("shipper"), demo, **bad)) == (400, "INVALID_INPUT")
    assert kakao.asked == []


def test_registered_address_is_hidden_until_the_driver_is_assigned(login, demo, kakao, scalar):
    shipper, d3 = login("shipper"), login("d3")
    # 화면이 엉뚱한 거점을 함께 보내도 서버가 주소로 다시 정한다.
    made = new_request(shipper, demo, **YONGIN, **HWASEONG, origin_hub_id="DJ", receiver_name="김인수", receiver_phone="01012345678")
    assert made.status_code == 201, made.data
    rid, mine = made.data["request_id"], made.data
    assert (mine["origin"]["hub_id"], mine["origin"]["name"], mine["origin"]["lat"]) == ("YI", YONGIN["origin_address"], "37.190000")
    assert (mine["route_km"], mine["drive_min"], mine["by_address"]) == (61.2, 61, True)
    assert mine["origin_address"] == YONGIN["origin_address"]
    assert scalar("SELECT time_source FROM request_revisions WHERE request_id=%s", rid) == "KAKAO"

    call = next(c for c in d3.get("/api/calls/").data if c["request_id"] == rid)
    assert (call["origin"]["name"], call["origin"]["area"], call["origin"]["lat"]) == ("경기도 용인시 처인구 원삼면", "용인", "37.19")
    assert "죽양대로" not in json.dumps(call, default=str, ensure_ascii=False)
    assert call["can_accept"], call["reasons"]

    taken = d3.post(f"/api/calls/{rid}/accept/")
    assert taken.status_code == 201, taken.data
    base = f"/api/assignments/{taken.data['assignment_id']}"
    assert d3.get(f"{base}/").data["request"]["destination"]["address"] == HWASEONG["destination_address"]
    terms = d3.get(f"{base}/contract/").data["terms"]
    assert (terms["origin"]["name"], terms["destination"]["address"]) == (YONGIN["origin_address"], HWASEONG["destination_address"])
    assert terms["receiver_name"] == "김인수" and "010-1234" not in json.dumps(terms, ensure_ascii=False)

    sign(d3, shipper, taken.data["assignment_id"])
    path = d3.get(f"{base}/location/").data["path"]
    assert (path[0], path[-1], len(path)) == ([37.19, 127.32], [37.15, 126.9], 4)
    move(d3, base, "LOADED", "IN_TRANSIT")
    d3.post(f"{base}/arrive/")
    message = shipper.get(f"/api/requests/{rid}/receiver-messages/").data[0]["body"]
    assert "용인 → 화성" in message


def test_map_still_works_when_kakao_is_down(login, demo, kakao, monkeypatch):
    shipper, d3 = login("shipper"), login("d3")
    rid = new_request(shipper, demo, **YONGIN, **HWASEONG).data["request_id"]
    base = f"/api/assignments/{d3.post(f'/api/calls/{rid}/accept/').data['assignment_id']}"
    cache.clear()
    kakao.reply = {}
    found = d3.get(f"{base}/location/")
    assert (found.status_code, found.data["path"]) == (200, [])


def test_auto_match_uses_the_nearest_hub(login, demo, kakao):
    """1042와 같은 냉장 구간을 주소로 등록하면 가까운 거점의 기사에게 콜이 간다."""
    kakao.reply = answer(248.7, 178 * 60)
    shipper = login("shipper")
    form = body(demo, **DAEJEON, **BUSAN)
    slots = shipper.post(SLOTS, form["request"])
    assert slots.status_code == 200, slots.data
    # 11시에 거점에 딱 맞춰 오는 기사 B는 거점에서 1km 떨어진 이 주소에는 늦는다.
    assert slots.data["slots"][-1]["eligible_count"] == 1
    compared = shipper.post(URL, form)
    assert compared.status_code == 200, compared.data
    assert compared.data["fare_preview"]["route_km"] == 248.7
    assert compared.data["fare_preview"]["estimate_krw"] == 313600
    assert next(row["fare_krw"] for row in compared.data["scenarios"] if row["source"] == "MODEL") == 313600
    made = shipper.post("/api/requests/", form["request"] | {"preferred_at": at(demo, 11).isoformat()})
    assert (made.status_code, made.data["status"]) == (201, "OFFERING"), made.data
    assert len(kakao.asked) == 1


@pytest.mark.parametrize(("reply", "expected"), [
    (answer(code=104), (400, "ROUTE_NOT_FOUND")),
    ({"routes": []}, (503, "ROUTE_UNAVAILABLE")),
])
def test_kakao_failure_is_explained(login, demo, kakao, reply, expected):
    kakao.reply = reply
    shipper = login("shipper")
    assert result(shipper.post(PREVIEW, YONGIN | HWASEONG)) == expected
    assert result(new_request(shipper, demo, **YONGIN, **HWASEONG)) == expected


def test_no_key_or_no_reply(login, settings, monkeypatch):
    cache.clear()
    shipper = login("shipper")
    settings.KAKAO_REST_KEY = ""
    assert result(shipper.post(PREVIEW, YONGIN | HWASEONG)) == (503, "ROUTE_UNAVAILABLE")
    settings.KAKAO_REST_KEY = "secret-key"

    def down(*_, **__):
        raise urllib.error.URLError("secret-key")

    monkeypatch.setattr(places.urllib.request, "urlopen", down)
    refused = shipper.post(PREVIEW, YONGIN | HWASEONG)
    assert result(refused) == (503, "ROUTE_UNAVAILABLE") and "secret-key" not in str(refused.data)


def test_only_shippers_can_ask(login, kakao):
    assert login("d3").post(PREVIEW, YONGIN | HWASEONG).status_code == 403


@pytest.mark.parametrize(("address", "name"), [
    ("대전광역시 대덕구 한밭대로 987", "대전"), ("경기도 용인시 처인구 원삼면 1", "용인"), ("세종특별자치시 한누리대로 2130", "세종"),
    ("서울특별시 송파구 양재대로 932", "서울"), ("강원특별자치도 강릉시 유산로 11-10", "강릉"), ("경상북도 울릉군 울릉읍 1", "울릉"),
])
def test_short_city_name(address, name):
    assert places.city(address) == name


def test_popup_answer_reaches_the_page_safely():
    """로그인 없이 누구나 부를 수 있으므로 값이 스크립트로 실행되면 안 된다."""
    client = APIClient()
    page = client.post("/api/address/chosen/?ticket=t1", {
        "roadAddrPart1": "대전광역시 대덕구 한밭대로 987", "addrDetail": "</script><script>alert(1)</script>"})
    text = page.content.decode()
    assert page.status_code == 200 and "대전광역시 대덕구 한밭대로 987" in text and '"ticket": "t1"' in text
    assert "<script>alert" not in text and text.count("</script>") == 1
    assert page["Cross-Origin-Opener-Policy"] == "unsafe-none"
    assert client.get("/api/address/chosen/").status_code == 405


@pytest.mark.parametrize(("address", "shown"), [
    ("세종특별자치시 한누리대로 2130", "세종특별자치시"),
    ("강원특별자치도 강릉시 유산로 11-10", "강원특별자치도 강릉시"),
    ("대전광역시 대덕구 한밭대로 987, 1층", "대전광역시 대덕구"),
    ("서울특별시 구로구 디지털로26길 5", "서울특별시 구로구"),
    ("경기도 용인시 처인구 원삼면 죽양대로1763번길 36-2, 2층", "경기도 용인시 처인구 원삼면"),
    ("한밭대로 987", ""),
])
def test_street_and_number_are_never_shown_before_assignment(address, shown):
    assert places.rough(address) == shown
