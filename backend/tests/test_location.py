"""운송 지도: 기사가 보낸 현재 위치와 도로 경로."""

import pytest

from dispatch.lanes import LANES, PATHS
from dispatch.models import Hub, TransportEvent

from .test_dispatch import ACCEPT
from .test_transport import move, sign

HERE = {"lat": 37.17512345678, "lon": 127.1}


@pytest.fixture
def ride(login):
    d3, shipper = login("d3"), login("shipper")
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
