"""혼적: 출발 전 운행에 함께 실을 화물 찾기, 보기, 수락.

실을 수 있는지와 순수익 순서는 김명현의 model/consolidation.py가 계산한다. 여기서는 DB를 읽어
넘기고 결과를 저장한다. 수락할 때는 잠근 뒤 다시 읽은 값으로 한 번 더 계산한다.

잠금 순서는 다른 수락과 같이 요청 → 기사 → 차량 → 운행이다.
"""

import hashlib
import json
from datetime import datetime, timedelta

from django.conf import settings
from django.db import DatabaseError, connection, transaction
from django.db.models import F, Q

from model.consolidation import evaluate_add_ons, recheck_add_on

from .errors import Conflict, from_database
from .lanes import ADD_ON_COST_KRW, ADD_ON_COST_PARTS
from .models import (
    Assignment,
    Availability,
    CargoItem,
    Driver,
    Hub,
    MatchCandidate,
    MatchRun,
    Offer,
    Request,
    RequestRevision,
    TransportEvent,
    Trip,
    Vehicle,
)
from .offers import failure, now, outcome, translated
from .services import new_id, save_route

VEHICLE_SIZES = (
    "capacity_volume_m3",
    "cargo_bay_length_m",
    "cargo_bay_width_m",
    "cargo_bay_height_m",
    "door_width_m",
    "door_height_m",
)
ITEM_SIZES = ("volume_m3", "length_m", "width_m", "height_m")


def _rows(sql, params):
    with connection.cursor() as cursor:
        cursor.execute(sql, params)
        names = [c.name for c in cursor.description]
        return [dict(zip(names, row)) for row in cursor.fetchall()]


def _insert(table, row):
    """표와 열 이름은 이 파일에 적은 것만 쓴다."""
    with connection.cursor() as cursor:
        cursor.execute(
            f"INSERT INTO {table}({','.join(row)}) VALUES ({','.join(['%s'] * len(row))})", list(row.values())
        )


def _number(value):
    return None if value is None else float(value)


def _time(value):
    return None if value is None else value.isoformat()


def _started(trip):
    return (
        trip.status != "PLANNED"
        or TransportEvent.objects.filter(assignment__trip=trip, event_type="LOADED").exists()
    )


class Route:
    """확정된 운행 한 건. 잠근 뒤에 만들면 그 시점의 최신 값이다."""

    def __init__(self, trip):
        self.trip = trip
        key = [trip.trip_id, trip.current_route_revision]
        self.stops = _rows(
            "SELECT stop_seq, hub_id, planned_arrival_at, planned_departure_at FROM trip_stops"
            " WHERE trip_id=%s AND route_revision=%s ORDER BY stop_seq",
            key,
        )
        self.segments = _rows(
            "SELECT segment_km, segment_min FROM trip_segments WHERE trip_id=%s AND route_revision=%s ORDER BY segment_seq",
            key,
        )
        self.visits = {
            (a["request_id"], a["action_type"]): a["stop_seq"]
            for a in _rows(
                "SELECT a.request_id, a.action_type, s.stop_seq FROM trip_stop_actions a JOIN trip_stops s USING (stop_id)"
                " WHERE a.trip_id=%s AND a.route_revision=%s",
                key,
            )
        }
        self.assignments = list(Assignment.objects.filter(trip=trip).order_by("joined_revision"))
        first = Offer.objects.get(pk=self.assignments[0].offer_id)
        candidate = MatchCandidate.objects.get(run_id=first.run_id, driver_id=trip.driver_id)
        self.availability = Availability.with_deleted.get(pk=candidate.availability_id)
        self.start_at = self.stops[0]["planned_arrival_at"]
        self.orders = _orders((a.request_id, a.request_revision) for a in self.assignments)

    def check_ready(self, at):
        """화물과 상관없이 이 운행에서 혼적을 찾을 수 있는지. 기사가 고칠 수 있는 이유를 알려 준다."""
        driver, vehicle = self.trip.driver, self.trip.vehicle
        if _started(self.trip) or at >= self.start_at:
            raise failure("TRIP_STARTED")
        if driver.approval_status != "APPROVED":
            raise failure("NOT_APPROVED")
        if not driver.accepting_calls:
            raise failure("OFF_DUTY")
        if not all(o["allow_consolidation"] for o in self.orders):
            raise failure("CONSOLIDATION_NOT_ALLOWED")
        if any(getattr(vehicle, name) is None for name in VEHICLE_SIZES):
            raise failure("VEHICLE_SIZE_REQUIRED")
        if any(
            o["delivery_deadline_at"] is None
            or not o["items"]
            or any(i["category_code"] is None or any(i[k] is None for k in ITEM_SIZES) for i in o["items"])
            for o in self.orders
        ):
            raise failure("REVIEW_REQUIRED")

    def payload(self):
        trip, vehicle = self.trip, self.trip.vehicle
        # 다른 예약은 상차지로 출발하는 시각부터 잡혀 있어 이동 시간을 더하지 않는다.
        upcoming = (
            Trip.objects.filter(Q(driver=trip.driver) | Q(vehicle=vehicle), reserved_from__gte=trip.reserved_to)
            .exclude(pk=trip.pk)
            .order_by("reserved_from")
            .first()
        )
        return {
            "trip_id": trip.trip_id,
            "driver_id": trip.driver_id,
            "vehicle_id": trip.vehicle_id,
            "current_route_revision": trip.current_route_revision,
            "status": trip.status,
            "has_loaded_event": _started(trip),
            "approval_status": trip.driver.approval_status,
            "accepting_calls": trip.driver.accepting_calls,
            "data_mode": trip.data_mode,
            "route_source": "DEMO",
            "vehicle_type": vehicle.vehicle_type,
            "capacity_kg": vehicle.capacity_kg,
            **{name: _number(getattr(vehicle, name)) for name in VEHICLE_SIZES},
            "available_from": _time(self.availability.available_from),
            "available_to": _time(self.availability.available_to),
            "start_at": _time(self.start_at),
            "has_overlap": False,  # 확정된 운행끼리는 DB가 겹치지 않게 막는다.
            "next_pickup_at": upcoming and _time(upcoming.reserved_from),
            "transfer_min": 0 if upcoming else None,
            # 휴식처럼 일부러 기다리는 시간이 있으면 그보다 일찍 출발하는 것으로 계산하지 않는다.
            "stops": [
                {"hub_id": x["hub_id"], "planned_departure_at": _time(x["planned_departure_at"])} for x in self.stops
            ],
            "segments": [
                {"segment_min": x["segment_min"], "segment_km": _number(x["segment_km"])} for x in self.segments
            ],
            "orders": [
                {
                    **order,
                    "pickup_stop_seq": self.visits[order["request_id"], "PICKUP"],
                    "dropoff_stop_seq": self.visits[order["request_id"], "DROPOFF"],
                }
                for order in self.orders
            ],
        }


def _orders(keys):
    """(요청, 차수) 목록을 계산 입력으로 바꾼다. 순서를 지킨다."""
    keys = list(keys)
    ids = [request_id for request_id, _ in keys]
    revisions = {
        (r.request_id, r.revision): r
        for r in RequestRevision.objects.select_related("request").filter(request_id__in=ids)
    }
    items = {}
    for item in CargoItem.objects.filter(request_id__in=ids).select_related("category").order_by("cargo_item_id"):
        items.setdefault((item.request_id, item.revision), []).append(
            {
                # 기존 주문의 내용은 보존한다. 새 혼적은 현재 확인할 수 있는 종류로만 판단한다.
                "category_code": item.category_id if item.category and item.category.active else None,
                "weight_kg": item.weight_kg,
                "quantity": item.quantity,
                **{name: _number(getattr(item, name)) for name in ITEM_SIZES},
                "min_temp_c": _number(item.min_temp_c),
                "max_temp_c": _number(item.max_temp_c),
                "mixing_restriction": item.mixing_restriction or None,
            }
        )
    rows = []
    for key in keys:
        r = revisions[key]
        rows.append(
            {
                "request_id": r.request_id,
                "revision": r.revision,
                "current_revision": r.request.current_revision,
                "data_mode": r.request.data_mode,
                "status": r.request.status,
                "origin_hub_id": r.origin_hub_id,
                "destination_hub_id": r.destination_hub_id,
                "required_type": r.required_type,
                "allow_consolidation": r.allow_consolidation,
                "weight_kg": r.weight_kg,
                "volume_m3": _number(r.volume_m3),
                "items": items.get(key, []),
                "preferred_at": _time(r.preferred_at),
                "selected_pickup_at": _time(r.selected_pickup_at),
                "latest_at": _time(r.latest_at),
                "delivery_deadline_at": _time(r.delivery_deadline_at),
                "load_min": r.load_min,
                "unload_min": r.unload_min,
                "fare_krw": r.fare_krw,
            }
        )
    return rows


def _batch(route, keys, batch_id, at):
    requests = _orders(keys)
    for row in requests:
        lane = row["origin_hub_id"], row["destination_hub_id"]
        if route.trip.data_mode != "DEMO" or settings.DATA_MODE != "DEMO":
            continue
        cost = ADD_ON_COST_KRW.get(lane)
        # 비용을 모르는 구간은 0원으로 보지 않는다. 계산 함수가 검토 대상으로 빼 준다.
        if cost is not None:
            row.update(additional_cost_krw=cost, cost_source="DEMO", cost_calculated_at=_time(at),
                       operating_costs=ADD_ON_COST_PARTS.get(lane))
    version = settings.CARGO_RULE_VERSION
    return {
        "batch_id": batch_id,
        "evaluated_at": _time(at),
        "trip": route.payload(),
        "requests": requests,
        "rule_version": version,
        "rules": _rows(
            "SELECT cargo_category_a, cargo_category_b, decision, rule_version "
            "FROM cargo_compatibility WHERE rule_version=%s",
            [version],
        ),
    }


def _lock(trip_id, driver):
    """기사 → 차량 → 운행. 요청은 부르는 쪽에서 먼저 잠근다."""
    driver = Driver.objects.select_for_update(no_key=True).get(pk=driver.pk)
    vehicle_id = Trip.objects.values_list("vehicle_id", flat=True).get(pk=trip_id)
    vehicle = Vehicle.objects.select_for_update(no_key=True).get(pk=vehicle_id)
    trip = Trip.objects.select_for_update().get(pk=trip_id)
    trip.driver, trip.vehicle = driver, vehicle
    return trip


def _own_trip(trip_id, driver):
    trip = Trip.objects.filter(pk=trip_id, driver=driver).first()
    if trip is None:
        raise failure("TRIP_NOT_FOUND")
    return trip


def _close(rows, reason, at):
    """대기 중인 혼적 제안을 닫는다. 응답을 처리하고 있는 제안은 건너뛴다."""
    ids = list(
        rows.filter(match_mode="ADD_ON", response="PENDING")
        .select_for_update(skip_locked=True)
        .values_list("pk", flat=True)
    )
    rows = Offer.objects.filter(pk__in=ids)
    rows.filter(expires_at__lte=at).update(response="EXPIRED")
    rows.filter(expires_at__gt=at).update(response="CANCELLED", cancel_reason=reason, closed_at=at)


@transaction.atomic
def expire():
    """기한이 지난 혼적 제안을 닫는다. 추천 콜의 정리 작업과 함께 실행한다."""
    at = now()
    _close(Offer.objects.filter(expires_at__lte=at), "STALE_ROUTE", at)


@translated
@transaction.atomic
def find(trip_id, driver, submission_id=None):
    """함께 실을 화물을 새로 찾아 제안을 만든다. 앞서 찾은 제안은 닫는다. 보낸 제안 수를 돌려준다.

    submission_id가 같으면 다시 찾지 않는다. 처음에 검사한 요청이 하나도 없었으면 남긴 기록이 없어 다시 찾는다.
    """
    trip = _own_trip(trip_id, driver)
    key = f"{trip_id}\n{submission_id}" if submission_id else new_id("search")
    batch_id = hashlib.sha256(key.encode()).hexdigest()[:32]
    # 방문지는 혼적을 수락해도 바뀌지 않으므로 운행을 잠그기 전에 읽어도 된다.
    hubs = {
        x["hub_id"] for x in _rows("SELECT DISTINCT hub_id FROM trip_stops WHERE trip_id=%s", [trip_id])
    }
    # 자동 추천 요청은 화주가 기사 찾기를 다시 할 수 있어야 하므로 넣지 않는다.
    keys = list(
        Request.objects.select_for_update(of=("self",))
        .filter(
            status="OPEN",
            data_mode=trip.data_mode,
            revisions__revision=F("current_revision"),
            revisions__dispatch_mode="DIRECT",
            revisions__allow_consolidation=True,
            revisions__origin_hub_id__in=hubs,
            revisions__destination_hub_id__in=hubs,
            revisions__selected_pickup_at__gt=now(),
        )
        .order_by("pk")
        .values_list("request_id", "current_revision")
    )
    trip = _lock(trip_id, driver)
    if MatchRun.objects.filter(run_id__startswith=f"add:{batch_id}:").exists():
        return len(_waiting(trip, now()))
    route, at = Route(trip), now()
    route.check_ready(at)
    mine = Offer.objects.filter(driver=driver)
    _close(mine.filter(Q(trip_id=trip_id) | Q(request_id__in=[k[0] for k in keys])), "STALE_ROUTE", at)
    result = evaluate_add_ons(_batch(route, keys, batch_id, at))
    expires = min(at + timedelta(minutes=settings.OFFER_EXPIRES_MIN), route.start_at)
    for row in result["candidates"]:
        if row["match_type"] is None:  # 같은 거점을 두 번 들러 어느 방문인지 정할 수 없는 요청
            continue
        _save_evaluation(route, row)
        if row["eligible"]:
            _insert(
                "offers",
                {
                    "offer_id": row["run_id"],
                    **{k: row[k] for k in ("run_id", "request_id", "revision", "driver_id", "vehicle_id")},
                    **{k: row[k] for k in ("route_candidate_id", "trip_id", "base_route_revision")},
                    "match_mode": "ADD_ON",
                    "data_mode": trip.data_mode,
                    "offered_krw": row["additional_fare_krw"],
                    "offered_at": at,
                    "open_at": at,
                    "expires_at": expires,
                },
            )
    return len(result["ranked_request_ids"])


ROUTE_COLUMNS = (
    "run_id driver_id vehicle_id trip_id base_route_revision route_candidate_id match_type eligible reason_codes"
    " evaluated_at route_source route_overlap_ratio detour_km detour_min remaining_capacity_kg remaining_volume_m3"
    " additional_fare_krw additional_cost_krw cost_source cost_calculated_at delivery_slack_min cargo_compatible"
    " load_factor_gain rule_version"
).split()


def _save_evaluation(route, row):
    """제외한 요청도 이유와 함께 남긴다. 기사에게는 통과한 요청만 보낸다."""
    ok = row["eligible"]
    _insert(
        "match_runs",
        {
            **{k: row[k] for k in ("run_id", "request_id", "revision", "pickup_at", "evaluated_at")},
            "match_mode": "ADD_ON",
            "policy": "ADDITIONAL_PROFIT",
            "eligible_count": int(ok),
            "data_mode": route.trip.data_mode,
        },
    )
    _insert(
        "match_candidates",
        {
            **{k: row[k] for k in ("run_id", "driver_id", "vehicle_id", "eligible", "reason_codes")},
            "availability_id": route.availability.pk,
            "rank": 1 if ok else None,
            "route_candidate_id": row["route_candidate_id"] if ok else None,
            "feature_snapshot": json.dumps({
                "mode": "ADD_ON", "issues": row["issues"],
                "operating_costs": row["operating_costs"], "empty_delta_min": row["empty_delta_min"],
            }, ensure_ascii=False),
        },
    )
    _insert(
        "route_candidates",
        {
            **{k: row[k] for k in ROUTE_COLUMNS},
            "proposed_stops": json.dumps(row["proposed_stops"]),
            "proposed_segments": json.dumps(row["proposed_segments"]),
        },
    )


def _waiting(trip, at):
    """지금 수락할 수 있는 제안과 그 계산 결과. 추가 순수익이 큰 순서다."""
    if _started(trip) or not trip.driver.accepting_calls:
        return []
    return _rows(
        "SELECT o.offer_id, r.proposed_stops::text AS stops, r.proposed_segments::text AS segments,"
        " r.additional_profit_krw, r.additional_cost_krw, r.detour_min, r.delivery_slack_min,"
        " r.cost_source, r.cost_calculated_at,"
        " (c.feature_snapshot->>'empty_delta_min')::integer AS empty_delta_min"
        " FROM offers o JOIN route_candidates r USING (route_candidate_id)"
        " JOIN match_candidates c ON c.run_id=o.run_id AND c.driver_id=o.driver_id"
        " WHERE o.trip_id=%s AND o.base_route_revision=%s AND o.response='PENDING' AND o.expires_at>%s"
        " ORDER BY r.additional_profit_krw DESC, empty_delta_min ASC NULLS LAST, r.detour_min, o.request_id",
        [trip.trip_id, trip.current_route_revision, at],
    )


def trip_offers(trip_id, driver):
    """이 운행의 혼적 제안. 조회만 하고 새로 만들지 않는다."""
    trip = _own_trip(trip_id, driver)
    rows = _waiting(trip, now())
    offers = Offer.objects.in_bulk([row["offer_id"] for row in rows])
    orders = {
        (r.request_id, r.revision): r
        for r in RequestRevision.objects.with_order().filter(request_id__in=[o.request_id for o in offers.values()])
    }
    works = {
        c.run_id: c
        for c in MatchCandidate.objects.select_related("availability").filter(
            driver=driver, run_id__in=[o.run_id for o in offers.values()]
        )
    }
    names = dict(Hub.objects.values_list("hub_id", "name"))
    result = []
    for row in rows:
        offer = offers[row["offer_id"]]
        order = offer.order = orders[offer.request_id, offer.revision]
        stops, segments = json.loads(row["stops"]), json.loads(row["segments"])
        pickup, dropoff = _visits(stops, offer.request_id)
        ends_at = datetime.fromisoformat(stops[-1]["planned_departure_at"])
        candidate = works[offer.run_id]
        work_ends_at = candidate.availability.available_to
        offer.fit = {
            "depart_at": None,
            "expected_unload_at": datetime.fromisoformat(dropoff["finished_at"]),
            "work_ends_at": work_ends_at,
            "remaining_min": int((work_ends_at - ends_at).total_seconds() // 60),
            "deadhead_km": None,
            "capacity_kg": trip.vehicle.capacity_kg,
        }
        offer.add_on = {
            "trip_id": trip_id,
            "operating_costs": candidate.feature_snapshot.get("operating_costs"),
            "empty_delta_min": row["empty_delta_min"],
            "cost_source": row["cost_source"] or "UNKNOWN",
            "cost_calculated_at": row["cost_calculated_at"],
            **{k: row[k] for k in ("additional_profit_krw", "additional_cost_krw", "detour_min", "delivery_slack_min")},
            "load_at": datetime.fromisoformat(pickup["started_at"]),
            "trip_ends_at": ends_at,
            "segments": [
                {
                    "from_hub": names[x["from_hub_id"]],
                    "to_hub": names[x["to_hub_id"]],
                    "before_weight_kg": x["loaded_weight_kg"]
                    - (order.weight_kg if offer.request_id in x["request_ids"] else 0),
                    "after_weight_kg": x["loaded_weight_kg"],
                }
                for x in segments
            ],
        }
        result.append(offer)
    return result


def _visits(stops, request_id):
    """이 화물의 상차와 하차 작업."""
    actions = {a["action_type"]: a for s in stops for a in s["actions"] if a["request_id"] == request_id}
    return actions["PICKUP"], actions["DROPOFF"]


def is_add_on(driver, offer_id):
    return Offer.objects.filter(pk=offer_id, driver=driver, match_mode="ADD_ON").exists()


def respond(driver, offer_id, response):
    """추천 콜의 응답과 같은 값을 돌려준다. 닫은 제안을 저장한 뒤에 오류를 낸다."""
    return outcome(_respond(driver, offer_id, response), response)


def _matches_offer(offer, row):
    """확인 화면에 보인 제안과 잠금 후 다시 계산한 비용을 대조한다. 산정 시각은 매번 바뀐다."""
    saved = _rows(
        "SELECT o.offered_krw, r.additional_fare_krw, r.additional_cost_krw, r.additional_profit_krw,"
        " r.cost_source, c.feature_snapshot::text AS snapshot"
        " FROM offers o JOIN route_candidates r USING (route_candidate_id)"
        " JOIN match_candidates c ON c.run_id=o.run_id AND c.driver_id=o.driver_id"
        " WHERE o.offer_id=%s", [offer.offer_id],
    )
    if not saved:
        return False
    old = saved[0]
    snapshot = json.loads(old["snapshot"])
    return (
        old["offered_krw"] == row["additional_fare_krw"]
        and all(old[key] == row[key] for key in (
            "additional_fare_krw", "additional_cost_krw", "additional_profit_krw", "cost_source",
        ))
        and all(key not in snapshot or snapshot[key] == row[key] for key in ("operating_costs", "empty_delta_min"))
    )


def _recheck(route, offer, at):
    """수락할 제안과 현재 규칙이 다른 버전이면 새 조회가 필요하다."""
    try:
        route.check_ready(at)
    except Conflict as exc:
        if exc.payload["code"] == "REVIEW_REQUIRED":
            return None
        raise
    saved = _rows(
        "SELECT r.rule_version FROM offers o JOIN route_candidates r USING(route_candidate_id) "
        "WHERE o.offer_id=%s FOR SHARE OF r",
        [offer.pk],
    )
    if not saved or saved[0]["rule_version"] != settings.CARGO_RULE_VERSION:
        return None
    batch = _batch(route, [(offer.request_id, offer.revision)], new_id("accept"), at)
    return recheck_add_on(
        batch,
        trip_id=route.trip.pk,
        base_route_revision=offer.base_route_revision,
        request_id=offer.request_id,
        revision=offer.revision,
    )


@translated
@transaction.atomic
def _respond(driver, offer_id, response):
    offer = Offer.objects.get(pk=offer_id, driver=driver, match_mode="ADD_ON")
    Request.objects.select_for_update().get(pk=offer.request_id)
    offer.refresh_from_db()
    # 시계가 뒤로 보정돼도 제안을 만든 시각보다 앞서지 않게 한다.
    at = max(now(), offer.open_at)
    route = row = None
    if response == "ACCEPTED" and offer.response == "PENDING" and at < offer.expires_at:
        trip = _lock(offer.trip_id, driver)
        code = None
        if trip.current_route_revision != offer.base_route_revision:
            code = "STALE_ROUTE"
        else:
            route = Route(trip)
            row = _recheck(route, offer, at)
            if row is None or not row["eligible"] or not _matches_offer(offer, row):
                code = "INELIGIBLE"
        # 대기 중 기한이 지나면 조건 변경보다 만료를 먼저 처리한다.
        at = max(at, now())
        if code and at < offer.expires_at:
            _close(Offer.objects.filter(pk=offer_id), code, at)
            return {"result": code, "assignment_id": None}
    try:
        # 확정 중 DB가 거부하면 수락·배차·계약과 다른 제안의 취소까지 함께 되돌린다.
        with transaction.atomic():
            answer = _rows("SELECT * FROM respond_offer(%s,%s,%s,%s)", [offer_id, driver.driver_id, response, at])[0]
            code, assignment_id = answer["result_code"], answer["confirmed_assignment_id"]
            if code == "ACCEPTED":
                assignment_id = _confirm(route, offer, row).assignment_id
    except DatabaseError as exc:
        conflict = from_database(exc)
        if row is None or not conflict or conflict.payload["code"] not in {"CARGO_INCOMPATIBLE", "REVIEW_REQUIRED"}:
            raise
        _close(Offer.objects.filter(pk=offer_id), "INELIGIBLE", at)
        return {"result": "INELIGIBLE", "assignment_id": None}
    return {"result": code, "assignment_id": assignment_id}


def _confirm(route, offer, row):
    """운행에 화물을 더하고 경로의 다음 차수를 확정한다. 적재량과 마감은 SQL 트리거가 다시 확인한다."""
    trip, stops = route.trip, row["proposed_stops"]
    revision = trip.current_route_revision + 1
    ends_at = datetime.fromisoformat(stops[-1]["planned_departure_at"])
    Trip.objects.filter(pk=trip.pk).update(reserved_to=ends_at)
    # 함께 싣는 화물 때문에 늦어진 기존 화물의 예상 시각도 맞춘다. 계약서는 그대로다.
    for old in route.assignments:
        pickup, dropoff = _visits(stops, old.request_id)
        times = {"reserved_to": datetime.fromisoformat(dropoff["finished_at"])}
        if old.joined_revision > 1:
            times["reserved_from"] = datetime.fromisoformat(pickup["started_at"])
        Assignment.objects.filter(pk=old.pk).update(**times)
    pickup, dropoff = _visits(stops, offer.request_id)
    assignment = Assignment.objects.create(
        assignment_id=new_id("asg"),
        request_id=offer.request_id,
        request_revision=offer.revision,
        offer_id=offer.offer_id,
        driver_id=trip.driver_id,
        vehicle_id=trip.vehicle_id,
        trip=trip,
        joined_revision=revision,
        assigned_at=_rows("SELECT responded_at FROM offers WHERE offer_id=%s", [offer.offer_id])[0]["responded_at"],
        reserved_from=datetime.fromisoformat(pickup["started_at"]),
        reserved_to=datetime.fromisoformat(dropoff["finished_at"]),
    )
    save_route(assignment, revision, stops, row["proposed_segments"])
    return assignment
