"""혼적 운행의 작업 순서. 확정 경로를 읽어 다음 작업을 구하고, 순서를 건너뛴 상태 변경을 막는다."""

import logging

from django.db import connection
from django.db.models import Count

from model.trip_progress import OrderProgress, ProgressError, project_progress, require_action

from .errors import Conflict
from .models import Assignment, Hub, Trip

log = logging.getLogger(__name__)
TASK = {"PICKUP": "상차", "DROPOFF": "하차"}


def read_progress(trip_id):
    # 한 문장 안에서 최신 route_revision, 정차지와 작업, 배차 상태를 읽는다.
    # 사용하는 DB 객체는 기존 스키마 그대로이며 새 컬럼이나 마이그레이션을 만들지 않는다.
    with connection.cursor() as cursor:
        cursor.execute(
            """SELECT t.current_route_revision, s.stop_seq, s.hub_id,
                      s.planned_arrival_at, s.planned_departure_at,
                      a.action_seq, a.request_id, a.action_type,
                      r.status, x.arrived_at,
                      EXISTS (SELECT 1 FROM contracts c
                              WHERE c.assignment_id=x.assignment_id AND c.status='SIGNED') AS signed,
                      (SELECT count(*) FROM assignments y WHERE y.trip_id=t.trip_id) AS expected_count
                 FROM trips t
                 JOIN route_revisions v ON v.trip_id=t.trip_id
                      AND v.route_revision=t.current_route_revision AND v.confirmed
                 JOIN trip_stops s ON s.trip_id=t.trip_id AND s.route_revision=v.route_revision
                 LEFT JOIN trip_stop_actions a ON a.stop_id=s.stop_id
                      AND a.trip_id=s.trip_id AND a.route_revision=s.route_revision
                 LEFT JOIN assignments x ON x.trip_id=t.trip_id AND x.request_id=a.request_id
                 LEFT JOIN requests r ON r.request_id=x.request_id
                WHERE t.trip_id=%s ORDER BY s.stop_seq, a.action_seq""",
            [trip_id],
        )
        rows = cursor.fetchall()
    stops, orders = {}, {}
    for version, seq, hub, arrival, departure, action, rid, kind, state, arrived, signed, expected in rows:
        stop = stops.setdefault(seq, {
            "stop_seq": seq, "hub_id": hub,
            "planned_arrival_at": arrival.isoformat(), "planned_departure_at": departure.isoformat(),
            "actions": [],
        })
        if action is not None:
            if state is None:
                raise ProgressError("ROUTE_INCONSISTENT")
            stop["actions"].append({"action_seq": action, "request_id": rid, "action_type": kind})
            orders[rid] = OrderProgress(state, signed, arrived is not None)

    if not rows or len(orders) != rows[0][-1]:
        raise ProgressError("ROUTE_INCONSISTENT")
    return project_progress(trip_id=trip_id, route_revision=rows[0][0], stops=list(stops.values()), orders=orders)


def shared_trips(trip_ids):
    """화물을 두 건 이상 실은, 아직 끝나지 않은 운행"""
    rows = Trip.objects.filter(pk__in=set(trip_ids)).exclude(status="COMPLETED")
    return list(rows.annotate(orders=Count("assignment")).filter(orders__gt=1).values_list("pk", flat=True))


def next_request(trip_id):
    """이 운행에서 지금 처리할 요청 번호. 모두 끝났거나 순서를 알 수 없으면 None이다."""
    try:
        stop = read_progress(trip_id)["next_stop"]
    except ProgressError:
        return None
    return stop and stop["actions"][0]["request_id"]


def guard(assignment, command):
    """함께 실은 화물을 확정 경로의 순서대로만 처리하게 한다. 요청 행을 잠근 뒤에 부른다.

    화물이 한 건인 운행은 요청의 상태만으로 순서가 정해져 검사하지 않는다.
    이 검사가 생기기 전에 순서를 건너뛴 운행은 다음 작업을 알 수 없다. 기사가 하차를 끝내지 못하는 일이 없게 막지 않고 기록만 남긴다.
    """
    if Assignment.objects.filter(trip_id=assignment.trip_id).count() < 2:
        return
    # 요청 → 기사 → 차량 → 운행 순서. 같은 운행의 두 작업이 동시에 와도 차례로 판정한다.
    Trip.objects.select_for_update(no_key=True).get(pk=assignment.trip_id)
    try:
        progress = read_progress(assignment.trip_id)
        require_action(progress, request_id=assignment.request_id, command=command,
                       expected_route_revision=progress["route_revision"])
    except ProgressError as exc:
        if exc.code != "WRONG_ROUTE_ACTION":
            log.warning("혼적 작업 순서를 확인하지 못했습니다: 운행 %s, %s", assignment.trip_id, exc.code)
            return
        stop = progress["next_stop"]
        first = stop["actions"][0]
        hub = Hub.objects.get(pk=stop["hub_id"])
        raise Conflict(
            "WRONG_ROUTE_ACTION",
            f"먼저 {hub.area or hub.name}에서 요청 {first['request_id']}의 {TASK[first['action_type']]}를 처리해 주세요.",
            next_request_id=first["request_id"],
        ) from exc
