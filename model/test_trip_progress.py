"""시나리오 6의 실제 모델 산출물을 다음 작업 판정에 연결한다."""

from copy import deepcopy

import pytest

from model.consolidation import evaluate_add_ons
from model.consolidation_examples import scenario_input
from model.trip_progress import OrderProgress, ProgressError, project_progress, require_action


@pytest.fixture
def route():
    row = next(c for c in evaluate_add_ons(scenario_input())["candidates"] if c["request_id"] == "1061")
    assert row["eligible"]
    return row["proposed_stops"]


@pytest.fixture
def orders():
    return {rid: OrderProgress("ASSIGNED", True) for rid in ("1051", "1052", "1053", "1061")}


def progress(route, orders):
    return project_progress(trip_id="T6", route_revision=4, stops=route, orders=orders)


def change(route, orders, rid, command):
    projected = progress(route, orders)
    require_action(projected, request_id=rid, command=command, expected_route_revision=4)
    states = {
        "LOADED": OrderProgress("LOADED", True),
        "IN_TRANSIT": OrderProgress("IN_TRANSIT", True),
        "ARRIVE": OrderProgress("IN_TRANSIT", True, True),
        "COMPLETED": OrderProgress("COMPLETED", True, True),
    }
    orders[rid] = states[command]


def test_1061_full_progress(route, orders):
    # 실제 모델의 route revision 4 산출 경로 그대로 주문별 완료를 진행한다.
    expected = [
        ("서울", "1051", "PICKUP"), ("천안", "1052", "PICKUP"), ("천안", "1061", "PICKUP"),
        ("대전", "1053", "PICKUP"), ("대구", "1052", "DROPOFF"),
        ("대구", "1061", "DROPOFF"), ("부산", "1051", "DROPOFF"), ("부산", "1053", "DROPOFF"),
    ]
    for hub, rid, kind in expected:
        next_stop = progress(route, orders)["next_stop"]
        assert (next_stop["hub_id"], next_stop["actions"][0]["request_id"],
                next_stop["actions"][0]["action_type"]) == (hub, rid, kind)
        if hub == "천안" and rid == "1052":
            assert [a["request_id"] for a in next_stop["actions"]] == ["1052", "1061"]
            assert [a["is_next"] for a in next_stop["actions"]] == [True, False]
        if hub == "대구" and rid == "1052":
            assert [a["request_id"] for a in next_stop["actions"]] == ["1052", "1061"]
        for command in ("LOADED", "IN_TRANSIT") if kind == "PICKUP" else ("ARRIVE", "COMPLETED"):
            change(route, orders, rid, command)
    assert progress(route, orders)["next_stop"] is None
    assert {rid for rid, state in orders.items() if state.status == "COMPLETED"} == set(orders)


@pytest.mark.parametrize(("rid", "command"), [
    ("1061", "LOADED"), ("1053", "LOADED"), ("1051", "ARRIVE"), ("1051", "COMPLETED"),
    ("1051", "IN_TRANSIT"), ("1051", "UNKNOWN"),
])
def test_reject_new_action_out_of_order(route, orders, rid, command):
    with pytest.raises(ProgressError, match="WRONG_ROUTE_ACTION"):
        require_action(progress(route, orders), request_id=rid, command=command, expected_route_revision=4)


def test_stale_version_and_signature_wait(route, orders):
    orders["1051"] = OrderProgress("ASSIGNED", False)
    result = progress(route, orders)
    assert result["next_stop"]["actions"][0]["operation"] == "WAIT_SIGNATURE"
    with pytest.raises(ProgressError, match="WRONG_ROUTE_ACTION"):
        require_action(result, request_id="1051", command="LOADED", expected_route_revision=4)
    with pytest.raises(ProgressError, match="STALE_ROUTE"):
        require_action(result, request_id="1051", command="LOADED", expected_route_revision=3)


def test_partial_pickup_and_shipper_receipt_wait(route, orders):
    change(route, orders, "1051", "LOADED")
    assert progress(route, orders)["next_stop"]["actions"][0]["operation"] == "START"
    change(route, orders, "1051", "IN_TRANSIT")
    assert progress(route, orders)["next_stop"]["hub_id"] == "천안"
    with pytest.raises(ProgressError, match="WRONG_ROUTE_ACTION"):
        require_action(progress(route, orders), request_id="1051", command="ARRIVE", expected_route_revision=4)


@pytest.mark.parametrize("state", [
    OrderProgress("LOADED", True), OrderProgress("IN_TRANSIT", True),
    OrderProgress("IN_TRANSIT", True, True), OrderProgress("COMPLETED", True, True),
])
def test_preexisting_out_of_order_is_not_silently_recovered(route, orders, state):
    orders["1061"] = state
    with pytest.raises(ProgressError, match="ROUTE_INCONSISTENT"):
        progress(route, orders)


@pytest.mark.parametrize("mutation", ["duplicate", "missing_pickup", "unknown_order", "reversed", "stop_seq", "action_seq"])
@pytest.mark.parametrize("recover", [False, True])
def test_malformed_route_fails_closed(route, orders, mutation, recover):
    copy = deepcopy(route)
    if mutation == "duplicate":
        copy[1]["actions"].append({**copy[1]["actions"][0], "action_seq": 3})
    elif mutation == "missing_pickup":
        copy[0]["actions"].clear()
    elif mutation == "unknown_order":
        copy[0]["actions"][0]["request_id"] = "other"
    elif mutation == "reversed":
        copy[0]["actions"][0]["action_type"] = "DROPOFF"
    elif mutation == "stop_seq":
        copy[0]["stop_seq"] = 3
    elif mutation == "action_seq":
        copy[0]["actions"][0]["action_seq"] = 2
    with pytest.raises(ProgressError, match="ROUTE_INCONSISTENT"):
        project_progress(trip_id="T6", route_revision=4, stops=copy, orders=orders, recover_history=recover)


def test_single_trip_and_empty_pass_through_stop():
    orders = {"1041": OrderProgress("ASSIGNED", True)}
    route = [
        {"stop_seq": 1, "hub_id": "YI", "actions": [
            {"action_seq": 1, "request_id": "1041", "action_type": "PICKUP"},
        ]},
        {"stop_seq": 2, "hub_id": "INTERMEDIATE", "actions": []},
        {"stop_seq": 3, "hub_id": "HS", "actions": [
            {"action_seq": 1, "request_id": "1041", "action_type": "DROPOFF"},
        ]},
    ]
    assert progress(route, orders)["next_stop"]["hub_id"] == "YI"
    change(route, orders, "1041", "LOADED")
    change(route, orders, "1041", "IN_TRANSIT")
    assert progress(route, orders)["next_stop"]["hub_id"] == "HS"
    change(route, orders, "1041", "ARRIVE")
    change(route, orders, "1041", "COMPLETED")
    assert progress(route, orders)["next_stop"] is None


def test_same_stop_dropoff_precedes_another_pickup():
    orders = {"a": OrderProgress("ASSIGNED", True), "b": OrderProgress("ASSIGNED", True)}
    route = [
        {"stop_seq": 1, "hub_id": "X", "actions": [
            {"action_seq": 1, "request_id": "a", "action_type": "PICKUP"},
        ]},
        {"stop_seq": 2, "hub_id": "Y", "actions": [
            {"action_seq": 1, "request_id": "a", "action_type": "DROPOFF"},
            {"action_seq": 2, "request_id": "b", "action_type": "PICKUP"},
        ]},
        {"stop_seq": 3, "hub_id": "Z", "actions": [
            {"action_seq": 1, "request_id": "b", "action_type": "DROPOFF"},
        ]},
    ]
    change(route, orders, "a", "LOADED")
    change(route, orders, "a", "IN_TRANSIT")
    state = progress(route, orders)
    assert [a["action_type"] for a in state["next_stop"]["actions"]] == ["DROPOFF", "PICKUP"]
    with pytest.raises(ProgressError, match="WRONG_ROUTE_ACTION"):
        require_action(state, request_id="b", command="LOADED", expected_route_revision=4)
    change(route, orders, "a", "ARRIVE")
    change(route, orders, "a", "COMPLETED")
    assert progress(route, orders)["next_stop"]["actions"][0]["request_id"] == "b"


@pytest.mark.parametrize("state", [
    OrderProgress("LOADED", True), OrderProgress("IN_TRANSIT", True),
    OrderProgress("IN_TRANSIT", True, True), OrderProgress("COMPLETED", True, True),
])
def test_reviewed_history_can_finish_without_repeating_work(route, orders, state):
    orders["1061"] = state
    consumed = {
        "LOADED": 1, "IN_TRANSIT": 3 if state.arrived else 2, "COMPLETED": 4,
    }[state.status]
    seen = []
    for _ in range(16):
        result = project_progress(trip_id="T6", route_revision=4, stops=route, orders=orders, recover_history=True)
        if not result["next_stop"]:
            break
        first = result["next_stop"]["actions"][0]
        rid, operation = first["request_id"], first["operation"]
        command, new = {
            "LOAD": ("LOADED", OrderProgress("LOADED", True)),
            "START": ("IN_TRANSIT", OrderProgress("IN_TRANSIT", True)),
            "ARRIVE": ("ARRIVE", OrderProgress("IN_TRANSIT", True, True)),
            "CONFIRM_RECEIPT": ("COMPLETED", OrderProgress("COMPLETED", True, True)),
        }[operation]
        require_action(result, request_id=rid, command=command, expected_route_revision=4)
        seen.append((rid, command))
        orders[rid] = new
    assert seen[0] == ("1051", "LOADED")
    assert len(set(seen)) == len(seen) == 16 - consumed
    assert [cmd for rid, cmd in seen if rid == "1061"] == ["LOADED", "IN_TRANSIT", "ARRIVE", "COMPLETED"][consumed:]
    assert progress(route, orders)["next_stop"] is None


@pytest.mark.parametrize("state", [
    OrderProgress("COMPLETED", True, False), OrderProgress("IN_TRANSIT", False),
    OrderProgress("ASSIGNED", True, True), OrderProgress("LOADED", True, True), OrderProgress("UNKNOWN", True),
])
def test_recovery_never_overrides_invalid_state(route, orders, state):
    orders["1061"] = state
    with pytest.raises(ProgressError, match="ROUTE_INCONSISTENT"):
        project_progress(trip_id="T6", route_revision=4, stops=route, orders=orders, recover_history=True)
