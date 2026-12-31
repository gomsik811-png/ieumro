"""혼적 확정 경로에서 앱이 다음에 수행할 화물별 작업을 결정하는 순수 함수.

이 모듈은 운행 상태를 바꾸거나 정산하지 않는다.
호출자는 현재 경로 차수와 주문별 상태를 같은 DB 스냅샷에서 가져와야 한다.
"""

from dataclasses import dataclass


class ProgressError(ValueError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


@dataclass(frozen=True)
class OrderProgress:
    status: str
    signed: bool = False
    arrived: bool = False


_COMMANDS = {
    "LOAD": "LOADED",
    "START": "IN_TRANSIT",
    "ARRIVE": "ARRIVE",
    "CONFIRM_RECEIPT": "COMPLETED",
}


def _phase(kind, order):
    if kind == "PICKUP":
        if order.status == "ASSIGNED":
            return "PENDING", "LOAD" if order.signed else "WAIT_SIGNATURE"
        if order.status == "LOADED":
            return "ACTIVE", "START"
        return "DONE", None
    if order.status == "COMPLETED":
        return "DONE", None
    if order.arrived:
        return "ACTIVE", "CONFIRM_RECEIPT"
    if order.status == "IN_TRANSIT":
        return "PENDING", "ARRIVE"
    return "PENDING", None


def _validate_orders(orders):
    if not orders:
        raise ProgressError("ROUTE_INCONSISTENT")
    for order in orders.values():
        if (
            not isinstance(order, OrderProgress)
            or order.status not in ("ASSIGNED", "LOADED", "IN_TRANSIT", "COMPLETED")
            or type(order.signed) is not bool
            or type(order.arrived) is not bool
            or (order.arrived and order.status not in ("IN_TRANSIT", "COMPLETED"))
            or (order.status != "ASSIGNED" and not order.signed)
            or (order.status == "COMPLETED" and not order.arrived)
        ):
            raise ProgressError("ROUTE_INCONSISTENT")


def project_progress(*, trip_id, route_revision, stops, orders, recover_history=False):
    """확정된 stop_seq/action_seq 그대로 다음 작업을 고른다.

    빈 정차지(경유만 하는 곳)는 작업을 만들지 않는다.
    검토된 과거 운행만 뒤에 진행된 이력을 인정하고, 가장 이른 미완료 작업부터 이어 간다.
    복구 중에도 전체 정차지·작업 쌍·주문 상태와 새 작업의 순서는 똑같이 검사한다.
    화주에게 전달할 때에는 이 기사 전용 결과의 전체 구조를 사용하지 않는다.
    """
    if not trip_id or type(route_revision) is not int or route_revision < 1 or len(stops) < 2:
        raise ProgressError("ROUTE_INCONSISTENT")
    _validate_orders(orders)

    seen = {}
    next_stop = None
    for seq, stop in enumerate(stops, 1):
        if type(stop.get("stop_seq")) is not int or stop["stop_seq"] != seq or not stop.get("hub_id"):
            raise ProgressError("ROUTE_INCONSISTENT")
        pending = []
        for action_seq, action in enumerate(stop.get("actions", []), 1):
            rid, kind = action.get("request_id"), action.get("action_type")
            if (
                type(action.get("action_seq")) is not int or action["action_seq"] != action_seq
                or rid not in orders
                or kind not in ("PICKUP", "DROPOFF")
                or (rid, kind) in seen
                or (kind == "DROPOFF" and (rid, "PICKUP") not in seen)
                or (kind == "DROPOFF" and seen[(rid, "PICKUP")] >= seq)
            ):
                raise ProgressError("ROUTE_INCONSISTENT")
            seen[(rid, kind)] = seq
            phase, operation = _phase(kind, orders[rid])
            # 다음 작업을 벗어난 상태 변경(이미 진행 또는 완료)은 경로와 모순이다.
            prior_pending = next_stop is not None or bool(pending)
            if prior_pending and phase in ("ACTIVE", "DONE") and recover_history is not True:
                raise ProgressError("ROUTE_INCONSISTENT")
            if phase == "DONE":
                continue
            pending.append({
                "request_id": rid,
                "action_seq": action_seq,
                "action_type": kind,
                "operation": operation if not prior_pending else None,
                "is_next": not prior_pending,
            })
        if pending and next_stop is None:
            next_stop = {
                "stop_seq": seq,
                "hub_id": stop["hub_id"],
                "planned_arrival_at": stop.get("planned_arrival_at"),
                "planned_departure_at": stop.get("planned_departure_at"),
                "actions": pending,
            }

    if set(seen) != {(rid, kind) for rid in orders for kind in ("PICKUP", "DROPOFF")}:
        raise ProgressError("ROUTE_INCONSISTENT")
    if next_stop is not None and not next_stop["actions"][0]["operation"]:
        raise ProgressError("ROUTE_INCONSISTENT")
    return {"trip_id": trip_id, "route_revision": route_revision, "next_stop": next_stop}


def require_action(progress, *, request_id, command, expected_route_revision):
    """새 운송 상태 변경 전 사용할 판정. 호출자가 잠금과 재조회, 기존 재전송 처리를 맡는다."""
    if type(expected_route_revision) is not int or expected_route_revision != progress["route_revision"]:
        raise ProgressError("STALE_ROUTE")
    stop = progress["next_stop"]
    if stop is None:
        raise ProgressError("WRONG_ROUTE_ACTION")
    first = stop["actions"][0]
    if command not in _COMMANDS.values() or first["request_id"] != request_id or _COMMANDS.get(first["operation"]) != command:
        raise ProgressError("WRONG_ROUTE_ACTION")
    return first
