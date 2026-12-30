"""운송 지도: 기사가 보낸 현재 위치와 도로 경로."""

import pytest

from dispatch.lanes import LANES, PATHS
from dispatch.models import Hub, LocationConsent, TransportEvent
from dispatch.services import CONSENT_VERSION

from .test_dispatch import ACCEPT
from .test_transport import move, sign

CONSENT = "/api/driver/location-consent/"
HERE = {"lat": 37.17512345678, "lon": 127.1}


@pytest.fixture
def ride(login):
    d3, shipper = login("d3"), login("shipper")
    assert d3.post(CONSENT, {"version": CONSENT_VERSION}).status_code == 200
    base = sign(d3, shipper, d3.post(ACCEPT).data["assignment_id"])
    return d3, shipper, base


def test_shipper_sees_the_last_position_only_in_transit(ride):
    d3, shipper, base = ride
    url = f"{base}/location/"
    before = shipper.get(url).data
    assert (before["status"], before["position"]) == ("ASSIGNED", None) and len(before["path"]) > 50
    for _ in range(2):  # 상차 전과 상차 뒤
        refused = d3.post(url, HERE)
        assert (refused.status_code, refused.data["code"]) == (409, "NOT_IN_TRANSIT")
        move(d3, base, "LOADED")

    move(d3, base, "IN_TRANSIT")
    assert shipper.get(url).data["position"] is None
    assert d3.post(url, HERE).status_code == 201
    sent = d3.post(url, HERE | {"lon": 127.05, "simulated": True})
    assert sent.status_code == 201
    seen = shipper.get(url).data
    assert seen == sent.data
    position = seen["position"]
    assert (position["lat"], position["lon"], position["simulated"]) == (37.175123, 127.05, True)

    done = move(d3, base, "COMPLETED")
    assert done["loaded_at"] <= done["in_transit_at"] <= done["completed_at"]
    assert shipper.get(url).data["position"] is None
    assert d3.post(url, HERE).status_code == 409
    assert TransportEvent.objects.filter(event_type="LOCATION").count() == 2


def test_only_the_two_parties(ride, login):
    d3, shipper, base = ride
    move(d3, base, "LOADED", "IN_TRANSIT")
    url = f"{base}/location/"
    assert login("d1").get(url).status_code == 404
    assert login("d1").post(url, HERE).status_code == 404
    assert shipper.post(url, HERE).status_code == 403


@pytest.mark.parametrize("bad", [{"lat": 91}, {"lon": -181}, {"lat": None}, {"lat": "nan"}, {"lon": "x"}])
def test_bad_positions(ride, bad):
    d3, _, base = ride
    move(d3, base, "LOADED", "IN_TRANSIT")
    response = d3.post(f"{base}/location/", HERE | bad)
    assert (response.status_code, response.data["code"]) == (400, "INVALID_INPUT")


def test_simulated_positions_are_for_the_demo_only(ride, settings):
    d3, _, base = ride
    move(d3, base, "LOADED", "IN_TRANSIT")
    settings.DATA_MODE = "REAL"
    assert d3.post(f"{base}/location/", HERE | {"simulated": True}).status_code == 400


def test_every_lane_has_a_road_between_its_hubs():
    assert set(PATHS) == set(LANES)
    for lane, path in PATHS.items():
        for hub_id, point in zip(lane, (path[0], path[-1])):
            hub = Hub.objects.get(pk=hub_id)
            # 도로에서 떨어진 거점도 있어 약 1km까지 허용한다.
            assert abs(float(hub.lat) - point[0]) < 0.01 and abs(float(hub.lon) - point[1]) < 0.01


def test_positions_need_consent(ride):
    d3, shipper, base = ride
    url = f"{base}/location/"
    move(d3, base, "LOADED", "IN_TRANSIT")
    agreed = d3.get(CONSENT).data["agreed_at"]
    assert agreed and d3.post(CONSENT, {"version": CONSENT_VERSION}).data["agreed_at"] == agreed
    d3.post(url, HERE | {"simulated": True})
    d3.post(url, HERE)
    seen = shipper.get(url).data
    assert seen["sharing"] and not seen["position"]["simulated"]

    # 거두면 실제 위치는 지워지고 가상 위치만 남는다.
    assert d3.delete(CONSENT).data["agreed_at"] is None
    assert list(TransportEvent.objects.filter(event_type="LOCATION").values_list("note", flat=True)) == ["시연 주행"]
    assert shipper.get(url).data["position"]["simulated"]
    refused = d3.post(url, HERE)
    assert (refused.status_code, refused.data["code"]) == (409, "LOCATION_CONSENT_REQUIRED")
    TransportEvent.objects.filter(event_type="LOCATION").delete()
    hidden = shipper.get(url).data
    assert (hidden["sharing"], hidden["position"]) == (False, None)

    # 다시 동의하면 새 기록이 생기고 예전 기록도 남는다.
    assert d3.post(CONSENT, {"version": CONSENT_VERSION}).data["agreed_at"] > agreed
    assert d3.post(url, HERE).status_code == 201
    assert LocationConsent.objects.count() == 2 and LocationConsent.objects.filter(withdrawn_at=None).count() == 1
    assert move(d3, base, "COMPLETED")["completed_at"]


def test_changed_text_asks_again(ride, monkeypatch):
    d3, _, base = ride
    move(d3, base, "LOADED", "IN_TRANSIT")
    monkeypatch.setattr("dispatch.services.CONSENT_VERSION", "LOC-next")
    assert d3.get(CONSENT).data == {"version": "LOC-next", "agreed_at": None}
    assert d3.post(f"{base}/location/", HERE).status_code == 409
    stale = d3.post(CONSENT, {"version": CONSENT_VERSION})
    assert (stale.status_code, stale.data["code"]) == (409, "STALE_CONSENT")
    assert d3.post(CONSENT, {"version": "LOC-next"}).data["agreed_at"]
    assert LocationConsent.objects.filter(withdrawn_at=None).get().policy_version == "LOC-next"


def test_consent_is_only_for_the_driver(ride, login):
    _, shipper, _ = ride
    for method in (shipper.get, shipper.delete):
        assert method(CONSENT).status_code == 403
    assert shipper.post(CONSENT, {"version": CONSENT_VERSION}).status_code == 403
    assert login("d1").get(CONSENT).data["agreed_at"] is None


def load(d3, base, **here):
    response = d3.post(f"{base}/status/", {"status": "LOADED", **here})
    assert response.status_code == 200, response.data


def test_shipper_sees_how_far_the_loading_was(ride):
    d3, shipper, base = ride
    url, origin = f"{base}/location/", Hub.objects.get(pk="YI")
    assert shipper.get(url).data["loading_gap_km"] is None
    load(d3, base, lat=float(origin.lat) + 0.1, lon=float(origin.lon))
    assert shipper.get(url).data["loading_gap_km"] == 11.1
    load(d3, base, lat=float(origin.lat), lon=float(origin.lon))  # 다시 보내도 처음 위치가 남는다
    move(d3, base, "IN_TRANSIT")
    assert shipper.get(url).data["loading_gap_km"] == 11.1
    # 동의를 거두면 상차한 위치도 지우고, 다시 동의해도 되살아나지 않는다.
    d3.delete(CONSENT)
    event = TransportEvent.objects.get(event_type="LOADED")
    assert (event.lat, event.lon) == (None, None)
    d3.post(CONSENT, {"version": CONSENT_VERSION})
    assert shipper.get(url).data["loading_gap_km"] is None


def test_loading_gap_is_hidden_after_unloading(ride):
    d3, shipper, base = ride
    load(d3, base, lat=37.1, lon=127.1)
    move(d3, base, "IN_TRANSIT", "COMPLETED")
    assert shipper.get(f"{base}/location/").data["loading_gap_km"] is None


def test_loading_without_consent_keeps_no_position(ride):
    d3, shipper, base = ride
    d3.delete(CONSENT)
    load(d3, base, lat=37.1, lon=127.1)
    assert TransportEvent.objects.get(event_type="LOADED").lat is None
    assert shipper.get(f"{base}/location/").data["loading_gap_km"] is None


@pytest.mark.parametrize("bad", [{"lat": 37.1}, {"lon": 127.1}, {"lat": 91, "lon": 127.1}, {"lat": "nan", "lon": 127.1},
                                 {"status": "IN_TRANSIT", "lat": 37.1, "lon": 127.1}])
def test_bad_loading_positions_change_nothing(ride, bad):
    d3, _, base = ride
    response = d3.post(f"{base}/status/", {"status": "LOADED"} | bad)
    assert (response.status_code, response.data["code"]) == (400, "INVALID_INPUT")
    assert not TransportEvent.objects.exists()
