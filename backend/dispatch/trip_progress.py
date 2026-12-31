"""확정 경로의 기사 작업 순서 검토용 읽기 전용 어댑터.

아직 공개 API 및 수락/운송 상태 변경에 연결되지 않았다.
변경 요청용 호출자는 기존 잠금 순서를 유지하면서 운행 행을 잠근 뒤 호출해야 한다.
"""

from django.db import connection

from model.trip_progress import OrderProgress, ProgressError, project_progress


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
