"""방문 순서가 고정된 한 운행을 주문별 작업으로 재생한다."""

from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal

from .consolidation_types import Order, Trip


MINUTE = timedelta(minutes=1)


class Issues(list):
    def add(self, code, detail, **context):
        self.append(dict(code=code, detail=detail, **context))

    def review(self, detail, **context):
        self.add("REVIEW_REQUIRED", detail, **context)

    @property
    def codes(self):
        return list(dict.fromkeys(i["code"] for i in self))


@dataclass(frozen=True)
class Leg:
    order: Order
    start: int
    end: int

    def match_type(self, trip):
        if self.start == 0:
            return "SAME_ROUTE" if self.end == len(trip.segments) else "SAME_ORIGIN"
        return "SAME_DESTINATION" if self.end == len(trip.segments) else "ON_ROUTE"


def locate(trip, order, issues):
    def index(hub, seq):
        if seq is not None:
            if seq <= len(trip.stops) and trip.stops[seq - 1].hub_id == hub:
                return seq - 1
            return None
        indices = [n for n, stop in enumerate(trip.stops) if stop.hub_id == hub]
        return indices[0] if len(indices) == 1 else None

    a = index(order.origin_hub_id, order.pickup_stop_seq)
    b = index(order.destination_hub_id, order.dropoff_stop_seq)
    if a is None or b is None or a == b:
        issues.add("ROUTE_UNAVAILABLE", "기존 경로에서 서로 다른 두 방문을 지정해야 합니다.",
                   request_id=order.request_id)
    elif a > b:
        issues.add("REVERSE_DIRECTION", "하차지를 상차지보다 먼저 방문합니다.", request_id=order.request_id)
    else:
        return Leg(order, a, b)
    return None


def _segment(trip, n, aboard, issues):
    leg = trip.segments[n]
    origin, destination = trip.stops[n].hub_id, trip.stops[n + 1].hub_id
    route = f"{origin} → {destination}"
    weight = sum(o.weight_kg for o in aboard)
    remaining = trip.capacity_kg - weight
    if remaining < 0:
        issues.add("SEGMENT_CAPACITY", f"{route}에서 {weight:,}kg으로 한도를 {-remaining:,}kg 초과합니다.",
                   segment_seq=n + 1, excess_kg=-remaining)

    volume = free = None
    if trip.capacity_volume_m3 is not None:
        # 하나라도 미상인 경우 합계를 추정하지 않는다. 이미 확인된 부분만으로 초과할 수도 있다.
        known = sum((Decimal(str(o.volume_m3)) for o in aboard if o.volume_m3 is not None), Decimal(0))
        margin = Decimal(str(trip.capacity_volume_m3)) - known
        if margin < 0:
            issues.add("SEGMENT_VOLUME", f"{route}에서 확인된 부피가 한도를 {-margin}m³ 초과합니다.",
                       segment_seq=n + 1, excess_m3=float(-margin))
        if all(o.volume_m3 is not None for o in aboard):
            volume, free = float(known), float(margin)

    return dict(segment_seq=n + 1, from_hub_id=origin, to_hub_id=destination,
                segment_min=leg.segment_min, segment_km=leg.segment_km,
                loaded_weight_kg=weight, remaining_capacity_kg=remaining,
                loaded_volume_m3=volume, remaining_volume_m3=free,
                request_ids=[o.request_id for o in aboard])


@dataclass
class Plan:
    stops: list[dict]
    segments: list[dict]
    finish: datetime
    slack: dict[str, int | None]


def _check_deadlines(dropoffs, departure, slack, issues):
    for order, end in dropoffs:
        limit = order.delivery_deadline_at
        rid = order.request_id
        slack[rid] = (limit - end) // MINUTE if limit else None
        if limit is None:
            issues.review(f"{rid}번 배송 마감이 없습니다.", request_id=rid)
        elif end > limit:
            issues.add("DELIVERY_DEADLINE",
                       f"{rid}번은 {end:%H:%M:%S}에 하차를 마쳐 마감({limit.astimezone(end.tzinfo):%H:%M:%S})을 넘깁니다.",
                       request_id=rid, finished_at=end.isoformat(), deadline_at=limit.isoformat(),
                       slack_min=slack[rid])
        elif departure > limit:
            # 현재 confirm_route는 개별 하차 완료보다 더 늦은 거점 출발 시각을 검사한다.
            issues.review(f"{rid}번 하차는 제시간에 끝나지만 이 거점 출발이 마감보다 늦습니다.",
                          request_id=rid, field="planned_departure_at", finished_at=end.isoformat(),
                          departure_at=departure.isoformat(), deadline_at=limit.isoformat())


def _check_shift(trip, finish, issues):
    if trip.start_at < trip.available_from or finish > trip.available_to:
        issues.add("TIME_WINDOW", "운행이 기사 근무 시간을 벗어납니다.", field="availability")
    if trip.has_overlap is None or (trip.next_pickup_at is not None and trip.transfer_min is None):
        issues.review("다른 예약과의 충돌 여부 또는 다음 상차지 이동 시간을 확인해야 합니다.")
    if trip.has_overlap or (trip.next_pickup_at is not None
                            and finish + (trip.transfer_min or 0) * MINUTE > trip.next_pickup_at):
        issues.add("OVERLAP", "다음 상차지로 이동하는 시간까지 고려하면 확정 일정과 겹칩니다.")


def replay(trip: Trip, legs: list[Leg], issues: Issues) -> Plan:
    pickups = [[] for _ in trip.stops]
    dropoffs = [[] for _ in trip.stops]
    for leg in legs:
        pickups[leg.start].append(leg.order)
        dropoffs[leg.end].append(leg.order)

    now, aboard, slack = trip.start_at, {}, {}
    stops, segments = [], []
    for n, stop in enumerate(trip.stops):
        arrival, actions, unloaded = now, [], []
        # 하차 → 상차. 같은 종류의 작업은 기존 순서 유지 후 새 요청을 맨 뒤에 둔다.
        for kind, orders in (("DROPOFF", dropoffs[n]), ("PICKUP", pickups[n])):
            for order in orders:
                rid = order.request_id
                if kind == "DROPOFF":
                    start = now
                    now += order.unload_min * MINUTE
                    unloaded.append((order, now))
                    del aboard[rid]
                else:
                    start = max(now, order.selected_pickup_at)
                    if start > order.latest_at:
                        latest = order.latest_at.astimezone(start.tzinfo)
                        issues.add("TIME_WINDOW",
                                   f"{rid}번 상차 시작({start:%H:%M:%S})이 허용 시각({latest:%H:%M:%S})을 넘깁니다.",
                                   request_id=rid, started_at=start.isoformat(), latest_at=order.latest_at.isoformat())
                    now = start + order.load_min * MINUTE
                    aboard[rid] = order
                actions.append(dict(action_seq=len(actions) + 1, request_id=rid, action_type=kind,
                                    started_at=start.isoformat(), finished_at=now.isoformat()))

        now = max(now, stop.planned_departure_at or now)
        _check_deadlines(unloaded, now, slack, issues)
        stops.append(dict(stop_seq=n + 1, hub_id=stop.hub_id, planned_arrival_at=arrival.isoformat(),
                          planned_departure_at=now.isoformat(), actions=actions))
        if n < len(trip.segments):
            segments.append(_segment(trip, n, aboard.values(), issues))
            now += trip.segments[n].segment_min * MINUTE
    _check_shift(trip, now, issues)
    return Plan(stops, segments, now, slack)
