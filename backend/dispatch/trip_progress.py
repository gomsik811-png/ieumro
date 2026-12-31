"""혼적 운행의 작업 순서. 확정 경로를 읽어 다음 작업을 구하고, 순서를 건너뛴 상태 변경을 막는다."""

import logging

from django.conf import settings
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
            """SELECT t.current_route_revision, t.data_mode, s.stop_seq, s.hub_id,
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
    for version, mode, seq, hub, arrival, departure, action, rid, kind, state, arrived, signed, expected in rows:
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
    revision, mode = rows[0][:2]
    return project_progress(
        trip_id=trip_id, route_revision=revision, stops=list(stops.values()), orders=orders,
        recover_history=f"{mode}:{trip_id}:{revision}" in settings.TRIP_HISTORY_RECOVERY,
    )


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
    """요청 잠금 후 호출한다. 확정 경로를 판정할 수 없으면 쓰지 않는다."""
    # 혼적 수락과 같은 운행 잠금을 먼저 잡아 배차 수와 확정 차수를 함께 고정한다.
    trip = Trip.objects.select_for_update(no_key=True).get(pk=assignment.trip_id)
    if Assignment.objects.filter(trip=trip).count() < 2:
        return
    stop = None
    try:
        progress = read_progress(trip.pk)
        stop = progress["next_stop"]
        require_action(progress, request_id=assignment.request_id, command=command,
                       expected_route_revision=trip.current_route_revision)
    except ProgressError as exc:
        if exc.code == "STALE_ROUTE":
            raise Conflict("STALE_ROUTE", "운행 경로가 바뀌었습니다. 새로고침 후 다시 확인해 주세요.") from exc
        # 하차 완료는 화주 승인으로도 호출된다. 다른 화주의 요청 번호나 거점을 내보내지 않는다.
        if exc.code == "WRONG_ROUTE_ACTION" and stop and command != "COMPLETED":
            first = stop["actions"][0]
            hub = Hub.objects.get(pk=stop["hub_id"])
            raise Conflict(
                "WRONG_ROUTE_ACTION",
                f"먼저 {hub.area or hub.name}에서 요청 {first['request_id']}의 {TASK[first['action_type']]}를 처리해 주세요.",
                next_request_id=first["request_id"],
            ) from exc
        log.warning("운행 순서 확인 필요: 운행 %s, 차수 %s, %s", trip.pk, trip.current_route_revision, exc.code)
        raise Conflict(
            "ROUTE_REVIEW_REQUIRED",
            "운송 순서를 확인할 수 없습니다. 새로고침 후에도 계속되면 담당자에게 문의해 주세요.",
        ) from exc
