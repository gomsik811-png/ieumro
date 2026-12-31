"""최초 배차의 실제 앞뒤 예약 조회. 자동 추천과 직접 수락이 공유한다."""

from django.db import connection

from model.schedule import Reservation

from . import places
from .errors import Conflict
from .lanes import LANES
from .models import Hub, TransportEvent


def _date(value):
    return value.isoformat() if value is not None else None


def reservation_snapshot(revisions, trips, now):
    """목록 한 번에 쓰는 예약·경유지·좌표를 일괄 조회한다. 행별 DB 조회를 금지한다."""
    modes = {r.request.data_mode for r in revisions}
    trips = [t for t in trips if t.data_mode in modes and (t.reserved_to > now or t.status != "COMPLETED")]
    if not trips:
        return [], set(), {}, {}, {}
    ids = [t.trip_id for t in trips]
    running = set(TransportEvent.objects.filter(
        assignment__trip_id__in=ids, event_type="LOADED"
    ).values_list("assignment__trip_id", flat=True))

    # Current route is authoritative (in mixed loading, request pickup_at can be obsolete).
    # Each FORM address is meaningful only for the corresponding pickup/dropoff action.
    with connection.cursor() as cursor:
        cursor.execute("""
            SELECT t.trip_id, s.stop_seq, s.hub_id, s.planned_arrival_at,
                   a.action_type,
                   r.origin_address, r.origin_lat, r.origin_lon,
                   r.destination_address, r.destination_lat, r.destination_lon
              FROM trips t
              JOIN trip_stops s ON s.trip_id=t.trip_id AND s.route_revision=t.current_route_revision
              LEFT JOIN trip_stop_actions a ON a.stop_id=s.stop_id
              LEFT JOIN assignments x ON x.trip_id=t.trip_id AND x.request_id=a.request_id
              LEFT JOIN request_revisions r ON r.request_id=x.request_id AND r.revision=x.request_revision
             WHERE t.trip_id=ANY(%s) ORDER BY t.trip_id,s.stop_seq,a.action_seq
        """, [ids])
        stops = {}
        for row in cursor.fetchall():
            stops.setdefault(row[0], []).append(row[1:])

    def endpoint(row, side):
        seq, hub, at, kind, oa, olat, olon, da, dlat, dlon = row
        if side == "origin" and kind == "PICKUP" and oa:
            return hub, (olat, olon)
        if side == "destination" and kind == "DROPOFF" and da:
            return hub, (dlat, dlon)
        return hub, None

    first_last = {}
    hubs = {hub for r in revisions for hub in (r.origin_hub_id, r.destination_hub_id)}
    for trip in trips:
        rows = stops.get(trip.trip_id, [])
        if not rows:
            continue
        first_seq, last_seq = rows[0][0], rows[-1][0]
        first = next((r for r in rows if r[0] == first_seq and r[3] == "PICKUP"), None)
        last = next((r for r in reversed(rows) if r[0] == last_seq and r[3] == "DROPOFF"), None)
        if first is None or last is None:
            continue
        first_place, last_place = endpoint(first, "origin"), endpoint(last, "destination")
        first_last[trip.trip_id] = (first_place, last_place, first[2])
        hubs.update((first_place[0], last_place[0]))

    coordinates = {h.hub_id: (h.lat, h.lon) for h in Hub.objects.filter(pk__in=hubs)}
    return trips, running, first_last, coordinates, {}


def read_reservations(revision, trips, now, *, snapshot=None):
    """요청 한 건의 앞·뒤 이동 시간을 계산한다. 최종 수락은 잠금 안에서 새로 조회한다.

    시연의 순수 거점 구간은 LANES에 있는 값만 사용한다.
    실제 모드/주소 입력은 기존 좌표 길찾기 어댑터를 거치고, 실패는 None이다.
    """
    if snapshot is None:
        snapshot = reservation_snapshot([revision], trips, now)
    trips, running, first_last, coordinates, cache = snapshot
    trips = [t for t in trips if t.data_mode == revision.request.data_mode]

    def requested(side):
        address = getattr(revision, f"{side}_address")
        return (getattr(revision, f"{side}_hub_id"),
                (getattr(revision, f"{side}_lat"), getattr(revision, f"{side}_lon")) if address else None)

    def travel(start, end):
        key = (revision.request.data_mode, start, end)
        if key not in cache:
            src, src_point = start
            dst, dst_point = end
            if revision.request.data_mode == "DEMO" and src_point is None and dst_point is None:
                value = (0, 0) if src == dst else LANES.get((src, dst), (None, None))
            else:
                src_point = src_point or coordinates.get(src)
                dst_point = dst_point or coordinates.get(dst)
                if src_point is None or dst_point is None or None in (*src_point, *dst_point):
                    value = (None, None)
                elif src_point == dst_point:
                    value = (0, 0)
                else:
                    try:
                        route = places.road(src_point, dst_point)
                        value = (route.km, route.minutes)
                    except Conflict:
                        value = (None, None)
            cache[key] = value
        return cache[key]

    records = []
    for trip in trips:
        endpoints = first_last.get(trip.trip_id)
        km, before, after, pickup = None, None, None, None
        if endpoints:
            origin, destination, pickup = endpoints
            km, before = travel(destination, requested("origin"))
            _, after = travel(requested("destination"), origin)
        records.append(dict(
            driver_id=trip.driver_id, vehicle_id=trip.vehicle_id,
            reserved_from=_date(trip.reserved_from), reserved_to=_date(trip.reserved_to),
            pickup_at=_date(pickup), completed=trip.status == "COMPLETED",
            running=trip.status != "COMPLETED" and (trip.status == "IN_TRANSIT" or trip.trip_id in running),
            before_km=km, before_min=before, after_min=after,
        ))
    return records


def typed_records(records):
    return [Reservation.model_validate(record) for record in records]
