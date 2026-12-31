"""실제 시연 DB의 확정 경로와 모델 작업 판정을 대조한다.

웹 API도 같은 판정으로 순서를 건너뛴 작업을 막는다.
"""
import re
from datetime import datetime

import pytest

from dispatch.models import Assignment, Contract, Request, TransportEvent, Trip
from dispatch.trip_progress import read_progress
from model.trip_progress import ProgressError, require_action

from .test_add_ons import g, offers_of, respond, scenario, search  # noqa: F401
from .test_dispatch import race
from .test_schedule_api import Send
from .test_transport import move, sign


def _accept(g, scenario):
    assert search(g, scenario).status_code == 200
    received = respond(g, offers_of(g, scenario)["1061"]["offer_id"])
    assert received.status_code == 201, received.data
    return {a.request_id: a for a in Assignment.objects.filter(trip=scenario)}


def _signed(g, login, assignments):
    shipper1, shipper2 = login("shipper"), login("shipper2")
    bases = {}
    for rid, assignment in assignments.items():
        owner = shipper2 if rid == "1061" else shipper1
        assert owner.put(f"/api/requests/{rid}/receiver/", {
            "receiver_name": "시연 인수자", "receiver_phone": "01012349876",
        }).status_code == 200
        bases[rid] = (sign(g, owner, assignment.pk), owner)
    return bases


def _current(trip, hub, rid, kind, operation):
    state = read_progress(trip.pk)
    first = state["next_stop"]["actions"][0]
    assert (state["next_stop"]["hub_id"], first["request_id"], first["action_type"], first["operation"]) == (
        hub, rid, kind, operation,
    )
    return state


def test_confirmed_route_1061_projection_uses_current_db_version(g, login, scenario, scalar):
    original = read_progress(scenario.pk)
    before = {c.assignment_id: c.content_sha256 for c in Contract.objects.filter(assignment__trip=scenario)}
    assignments = _accept(g, scenario)
    after = read_progress(scenario.pk)
    assert after["route_revision"] == original["route_revision"] + 1
    assert after["next_stop"]["hub_id"] == "SE"
    assert after["next_stop"]["actions"][0]["request_id"] == "1051"
    assert after["next_stop"]["actions"][0]["operation"] == "WAIT_SIGNATURE"
    bases = _signed(g, login, assignments)
    after = _current(scenario, "SE", "1051", "PICKUP", "LOAD")
    with pytest.raises(ProgressError, match="STALE_ROUTE"):
        require_action(after, request_id="1051", command="LOADED", expected_route_revision=original["route_revision"])
    with pytest.raises(ProgressError, match="WRONG_ROUTE_ACTION"):
        require_action(after, request_id="1061", command="LOADED", expected_route_revision=after["route_revision"])

    expected = [
        ("SE", "1051", "PICKUP"), ("CA", "1052", "PICKUP"), ("CA", "1061", "PICKUP"),
        ("DJ", "1053", "PICKUP"), ("DG", "1052", "DROPOFF"), ("DG", "1061", "DROPOFF"),
        ("BS", "1051", "DROPOFF"), ("BS", "1053", "DROPOFF"),
    ]
    completed = 0
    for hub, rid, kind in expected:
        base, owner = bases[rid]
        if kind == "PICKUP":
            state = _current(scenario, hub, rid, kind, "LOAD")
            assert datetime.fromisoformat(state["next_stop"]["planned_arrival_at"]) <= datetime.fromisoformat(
                state["next_stop"]["planned_departure_at"]
            )
            require_action(state, request_id=rid, command="LOADED", expected_route_revision=state["route_revision"])
            assert move(g, base, "LOADED")["status"] == "LOADED"
            state = _current(scenario, hub, rid, kind, "START")
            # 응답 유실 재시도를 실제 API에서 한 번 더 보낸다.
            assert g.post(f"{base}/status/", {"status": "LOADED"}).status_code == 200
            require_action(state, request_id=rid, command="IN_TRANSIT", expected_route_revision=state["route_revision"])
            assert move(g, base, "IN_TRANSIT")["status"] == "IN_TRANSIT"
            if rid == "1051":
                # 현재 UI가 채택한 request.pickup_at 정렬은 다음 천안 대신 1051의 부산 하차를 선택한다.
                legacy = min(g.get("/api/assignments/").data, key=lambda a: a["request"]["pickup_at"])
                assert legacy["request_id"] == "1051" and legacy["status"] == "IN_TRANSIT"
                next_stop = read_progress(scenario.pk)["next_stop"]
                assert next_stop["hub_id"] == "CA"
                assert [a["request_id"] for a in next_stop["actions"]] == ["1052", "1061"]
                with pytest.raises(ProgressError, match="WRONG_ROUTE_ACTION"):
                    require_action(read_progress(scenario.pk), request_id="1051", command="ARRIVE",
                                   expected_route_revision=after["route_revision"])
        else:
            state = _current(scenario, hub, rid, kind, "ARRIVE")
            require_action(state, request_id=rid, command="ARRIVE", expected_route_revision=state["route_revision"])
            assert g.post(f"{base}/arrive/").status_code == 200
            state = _current(scenario, hub, rid, kind, "CONFIRM_RECEIPT")
            require_action(state, request_id=rid, command="COMPLETED", expected_route_revision=state["route_revision"])
            messages = owner.get(f"/api/requests/{rid}/receiver-messages/").data
            code = "".join(re.search(r"인수 번호 (\d{3}) (\d{3})", messages[-1]["body"]).groups())
            response = g.post(f"{base}/receipt-code/verify/", {"code": code})
            assert response.status_code == 200, response.data
            assert response.data["status"] == "COMPLETED"
            assert g.post(f"{base}/receipt-code/verify/", {"code": code}).status_code == 200
            completed += 1
            assert scalar("SELECT count(*) FROM settlements s JOIN assignments a USING (assignment_id)"
                          " WHERE a.trip_id=%s", scenario.pk) == completed
            assert Trip.objects.get(pk=scenario.pk).status == ("COMPLETED" if completed == 4 else "IN_TRANSIT")
    assert read_progress(scenario.pk)["next_stop"] is None
    assert TransportEvent.objects.filter(assignment__trip=scenario, event_type="COMPLETED").count() == 4
    after_contracts = {c.assignment_id: c.content_sha256 for c in Contract.objects.filter(assignment__trip=scenario)}
    assert len(after_contracts) == 4 and before.items() <= after_contracts.items()

    # 화주 API는 기사 전체 경로가 아닌 자기 배차만 조회한다.
    assert login("shipper2").get(f"/api/assignments/{assignments['1051'].pk}/").status_code == 404
    assert all(a["request_id"] != "1051" for a in login("shipper2").get("/api/assignments/").data)


def test_next_stop_guard_must_be_connected_to_existing_api(g, login, scenario):
    assignments = _accept(g, scenario)
    bases = _signed(g, login, assignments)
    base, _ = bases["1051"]
    move(g, base, "LOADED", "IN_TRANSIT")
    # 서울 출발 직후 특정 화물의 부산 하차를 먼저 누르면 서버가 거절해야 한다.
    response = g.post(f"{base}/arrive/")
    assert response.status_code == 409
    assert response.data["code"] == "WRONG_ROUTE_ACTION"
    assert (response.data["next_request_id"], response.data["message"]) == ("1052", "먼저 천안에서 요청 1052의 상차를 처리해 주세요.")
    assert Assignment.objects.get(pk=assignments["1051"].pk).arrived_at is None
    # 같은 천안에서도 확정한 순서(1052 → 1061)를 지킨다. 이미 처리한 단계의 재전송은 그대로 성공한다.
    assert g.post(f"{bases['1061'][0]}/status/", {"status": "LOADED"}).data["code"] == "WRONG_ROUTE_ACTION"
    assert g.post(f"{base}/status/", {"status": "IN_TRANSIT"}).status_code == 200
    # 기사에게만 다음 화물을 알리고, 화주에게는 다른 화주의 화물이 있는지 드러내지 않는다.
    mine = {a["request_id"]: a["is_next"] for a in g.get("/api/assignments/").data}
    assert mine == {"1051": False, "1052": True, "1053": False, "1061": False}
    assert [a["is_next"] for a in login("shipper2").get("/api/assignments/").data] == [True]


def test_two_orders_of_one_trip_cannot_pass_together(g, login, scenario):
    """천안의 두 상차를 동시에 눌러도 순서인 1052만 처리된다."""
    bases = _signed(g, login, _accept(g, scenario))
    move(g, bases["1051"][0], "LOADED", "IN_TRANSIT")
    first, second = race([(Send(g.post, {"status": "LOADED"}), f"{bases[key][0]}/status/") for key in ("1052", "1061")])
    assert first.status_code == 200
    assert (second.status_code, second.data["code"]) == (409, "WRONG_ROUTE_ACTION")


def test_history_recovery_needs_exact_scope_and_preserves_order(g, login, scenario, settings):
    """이전 버전에서 1061부터 상차한 운행. 앞의 미완료 작업만 이어서 처리한다."""
    bases = _signed(g, login, _accept(g, scenario))
    Request.objects.filter(pk="1061").update(status="LOADED")
    scenario.refresh_from_db()
    revision = scenario.current_route_revision
    url = f"{bases['1051'][0]}/status/"
    for entry in ("", "*", f"REAL:{scenario.pk}:{revision}", f"DEMO:other:{revision}",
                  f"DEMO:{scenario.pk}:{revision - 1}"):
        settings.TRIP_HISTORY_RECOVERY = [entry]
        denied = g.post(url, {"status": "LOADED"})
        assert (denied.status_code, denied.data["code"]) == (409, "ROUTE_REVIEW_REQUIRED")
        assert not any(a["is_next"] for a in g.get("/api/assignments/").data)
    settings.TRIP_HISTORY_RECOVERY = [f"DEMO:{scenario.pk}:{revision}"]
    skipped = g.post(f"{bases['1061'][0]}/status/", {"status": "IN_TRANSIT"})
    assert (skipped.status_code, skipped.data["next_request_id"]) == (409, "1051")
    assert [a["request_id"] for a in g.get("/api/assignments/").data if a["is_next"]] == ["1051"]
    for rid in ("1051", "1052"):
        move(g, bases[rid][0], "LOADED", "IN_TRANSIT")
    settings.TRIP_HISTORY_RECOVERY = []
    _current(scenario, "CA", "1061", "PICKUP", "START")
    move(g, bases["1061"][0], "IN_TRANSIT")
    _current(scenario, "DJ", "1053", "PICKUP", "LOAD")
