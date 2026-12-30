"""콜 상세 지도: 두 거점 사이의 도로 경로."""

from dispatch.lanes import PATHS


def test_driver_sees_the_road_before_accepting(login):
    d3, url = login("d3"), "/api/hubs/path/"
    call = next(c for c in d3.get("/api/calls/").data if c["request_id"] == "1041")
    lane = (call["origin"]["hub_id"], call["destination"]["hub_id"])
    ask = dict(zip(("origin_hub_id", "destination_hub_id"), lane))
    assert d3.get(url, ask).data == {"path": PATHS[lane]}
    # 반대 방향처럼 준비하지 않은 구간은 오류가 아니라 빈 경로다.
    assert d3.get(url, dict(zip(ask, reversed(lane)))).data == {"path": []}
    missing = d3.get(url, {"origin_hub_id": "YI"})
    assert (missing.status_code, missing.data["code"]) == (400, "INVALID_INPUT")


def test_road_needs_login(client):
    assert client.get("/api/hubs/path/", {"origin_hub_id": "YI", "destination_hub_id": "HS"}).status_code == 401
