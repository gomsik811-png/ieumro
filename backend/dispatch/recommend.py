"""서버의 근무·운행 기록을 김명현의 추천 모듈(model/)에 넘긴다.

조건 검사와 점수 계산은 model/이 하고, 여기서는 DB를 읽어 recommendation.v1 형식으로
바꾸기만 한다. 화면이 보낸 기사 상태나 시각은 쓰지 않는다.
"""

import logging
from collections import defaultdict
from datetime import datetime

from django.conf import settings
from django.db import DatabaseError, connection, transaction
from django.db.models import F, Q

from model.recommendation import ContractError
from model.schedule import snapshot_lookup
from model.slots import compare_slots, shipper_preview

from .errors import Conflict
from .lanes import LANES
from .models import Assignment, Availability, Request, RequestRevision, TransportEvent, Trip
from .services import db_now, new_id

log = logging.getLogger(__name__)
SCHEMA_VERSION = "recommendation.v1"


def _number(value):
    return None if value is None else float(value)


def _time(value):
    return None if value is None else value.isoformat()


def travel(origin_hub_id, destination_hub_id):
    """두 거점 사이의 (km, 분). 같은 곳이면 0, 모르는 구간이면 (None, None)이다."""
    if origin_hub_id == destination_hub_id:
        return 0, 0
    return LANES.get((origin_hub_id, destination_hub_id), (None, None))


def request_payload(revision):
    return {
        "request_id": revision.request_id,
        "revision": revision.revision,
        "dispatch_mode": revision.dispatch_mode,
        "origin_hub_id": revision.origin_hub_id,
        "destination_hub_id": revision.destination_hub_id,
        "required_type": revision.required_type,
        "weight_kg": revision.weight_kg,
        "volume_m3": _number(revision.volume_m3),
        "preferred_at": _time(revision.preferred_at),
        "latest_at": _time(revision.latest_at),
        "selected_pickup_at": _time(revision.selected_pickup_at),
        "step_min": revision.step_min,
        "load_min": revision.load_min,
        "drive_min": revision.drive_min,
        "unload_min": revision.unload_min,
        "delivery_deadline_at": _time(revision.delivery_deadline_at),
        "fare_krw": revision.fare_krw,
    }


def _driver_plans(driver_ids, now):
    """기사마다 지금 상태, 진행 중인 운행의 하차 시각과 장소, 다음 예약의 상차 시각과 장소."""
    trips = list(Trip.objects.filter(driver_id__in=driver_ids).exclude(status="COMPLETED"))
    loaded = set(
        TransportEvent.objects.filter(assignment__trip__in=trips, event_type="LOADED").values_list(
            "assignment__trip_id", flat=True
        )
    )
    orders = defaultdict(list)
    rows = (
        Assignment.objects.filter(trip__in=trips)
        .annotate(
            pickup_at=F("request__revisions__selected_pickup_at"),
            origin=F("request__revisions__origin_hub_id"),
            destination=F("request__revisions__destination_hub_id"),
        )
        .filter(request__revisions__revision=F("request_revision"))
    )
    for row in rows:
        orders[row.trip_id].append(row)

    plans = {}
    for driver_id in driver_ids:
        mine = [t for t in trips if t.driver_id == driver_id and orders[t.trip_id]]
        # 화면의 기사 상태(v_driver_status)와 같은 기준: 상차했거나 운송을 시작했으면 운송 중
        driving = [t for t in mine if t.status == "IN_TRANSIT" or t.trip_id in loaded]
        planned = [t for t in mine if t not in driving]
        plan = {"state": "EMPTY", "unload_at": None, "unload_hub": None, "next_at": None, "next_hub": None}
        if planned:
            first = min((o for t in planned for o in orders[t.trip_id]), key=lambda o: o.pickup_at)
            plan.update(state="RESERVED", next_at=first.pickup_at, next_hub=first.origin)
        if driving:
            last = max((o for t in driving for o in orders[t.trip_id]), key=lambda o: o.reserved_to)
            # 예정 시각을 넘겨 아직 운송 중이면 언제 끝날지 알 수 없다.
            plan.update(
                state="DRIVING",
                unload_at=last.reserved_to if last.reserved_to >= now else None,
                unload_hub=last.destination,
            )
        plans[driver_id] = plan
    return plans


def shifts_for(revision, now):
    """승인된 기사의 근무 목록(has_overlap 제외)과, 그 기사·차량의 예약된 시간."""
    rows = list(
        Availability.objects.select_related("driver", "vehicle")
        .filter(driver__approval_status="APPROVED", data_mode=revision.request.data_mode, available_to__gt=now)
        .order_by("availability_id")
    )
    plans = _driver_plans({a.driver_id for a in rows}, now)
    shifts = []
    for a in rows:
        plan = plans[a.driver_id]
        deadhead_km, approach_min = _number(a.deadhead_km), a.approach_min
        if plan["state"] == "DRIVING":
            # 등록한 거리는 지금 위치 기준이라 쓸 수 없다. 마지막 하차지에서 다시 구한다.
            km, minutes = travel(plan["unload_hub"], revision.origin_hub_id)
            deadhead_km, approach_min = _number(km), minutes
        transfer = travel(revision.destination_hub_id, plan["next_hub"])[1] if plan["next_at"] else None
        shifts.append(
            {
                "driver_id": a.driver_id,
                "availability_id": a.availability_id,
                "vehicle_id": a.vehicle_id,
                "data_mode": a.data_mode,
                "approval_status": a.driver.approval_status,
                "accepting_calls": a.driver.accepting_calls,
                "origin_hub_id": a.origin_hub_id,
                "destination_hub_id": a.destination_hub_id,
                "vehicle_type": a.vehicle.vehicle_type,
                "capacity_kg": a.vehicle.capacity_kg,
                "capacity_volume_m3": _number(a.vehicle.capacity_volume_m3),
                "available_from": _time(a.available_from),
                "available_to": _time(a.available_to),
                "deadhead_km": deadhead_km,
                "approach_min": approach_min,
                "prefers_destination": a.prefers_destination,
                "driver_state": plan["state"],
                "current_unload_at": _time(plan["unload_at"]),
                "next_pickup_at": _time(plan["next_at"]),
                "transfer_min": transfer,
            }
        )
    # 일찍 끝난 운행도 예약 시간이 남아 있으면 겹침으로 본다. SQL의 offer_overlaps()와 같다.
    reserved = Trip.objects.filter(
        Q(driver_id__in=[a.driver_id for a in rows]) | Q(vehicle_id__in=[a.vehicle_id for a in rows]),
        reserved_to__gt=now,
    ).values("driver_id", "vehicle_id", "reserved_from", "reserved_to")
    reservations = [
        {**r, "reserved_from": _time(r["reserved_from"]), "reserved_to": _time(r["reserved_to"])} for r in reserved
    ]
    return shifts, reservations


def _preview(request_id, shipper):
    revision = (
        RequestRevision.objects.select_related("request")
        .filter(request_id=request_id, request__shipper=shipper, revision=F("request__current_revision"))
        .first()
    )
    if revision is None:
        raise Conflict("REQUEST_NOT_FOUND", "요청을 찾을 수 없습니다.", status=404)
    if revision.dispatch_mode != "AUTO":
        raise Conflict("NOT_AUTO", "직접 배차 요청은 시각별 후보를 비교하지 않습니다.")
    if revision.request.status not in ("OPEN", "OFFERING", "ON_HOLD"):
        raise Conflict("STALE_REQUEST", "이미 배차되었거나 끝난 요청입니다.")
    return _compare(revision)


def _compare(revision):
    now = db_now()
    comparison = compare_slots(
        {
            "schema_version": SCHEMA_VERSION,
            "preview_id": new_id("preview"),
            "match_mode": "INITIAL",
            "data_mode": settings.DATA_MODE,
            "evaluated_at": _time(now),
            "request": request_payload(revision),
        },
        snapshot_lookup(*shifts_for(revision, now)),
    )
    return shipper_preview(comparison)


def _read_preview(operation):
    """허용한 시각마다 가능한 기사 수. 조회만 하며 요청과 제안을 바꾸지 않는다.

    모든 표를 같은 시점으로 읽고, 실수로 쓰는 코드가 들어와도 DB가 막도록 읽기 전용으로 연다.
    """
    try:
        with transaction.atomic(durable=True):
            with connection.cursor() as cursor:
                cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            result = operation()
    except (ContractError, DatabaseError) as exc:
        if getattr(exc, "code", None) == "TOO_MANY_SLOTS":
            raise Conflict("TOO_MANY_SLOTS", "비교할 시각이 너무 많습니다. 허용 시간을 줄여 주세요.", status=400) from exc
        # 후보 0명과 구분되어야 한다. 원인은 서버 기록에만 남긴다.
        log.exception("시간대 비교 실패")
        raise Conflict("LOOKUP_UNAVAILABLE", "후보를 확인하지 못했습니다. 다시 시도해 주세요.", status=503) from exc
    for slot in result["slots"]:
        slot["pickup_at"] = datetime.fromisoformat(slot["pickup_at"])
        slot["expected_unload_at"] = datetime.fromisoformat(slot["expected_unload_at"])
    for key in ("evaluated_at", "selected_pickup_at"):
        result[key] = datetime.fromisoformat(result[key])
    return result


def preview_slots(request_id, shipper):
    return _read_preview(lambda: _preview(request_id, shipper))


def preview_unregistered(data):
    """A33: 임시 입력 객체는 DB에 저장하지 않는다. 실제 등록 때 새로 계산한다."""
    if data["dispatch_mode"] != "AUTO":
        raise Conflict("NOT_AUTO", "자동 추천만 미리 볼 수 있습니다.", status=400)
    lane = LANES.get((data["origin_hub_id"], data["destination_hub_id"]))
    if lane is None:
        raise Conflict("LANE_NOT_SUPPORTED", "아직 거리와 주행 시간이 등록되지 않은 구간입니다.", status=400)
    # API가 받는 식별자는 사용하지 않고, 모델 내부의 조회 키만 생성한다.
    draft = Request(request_id=new_id("draft"), data_mode=settings.DATA_MODE)
    revision = RequestRevision(request=draft, revision=1, selected_pickup_at=data["preferred_at"],
                               route_km=lane[0], drive_min=lane[1], **data)
    result = _read_preview(lambda: _compare(revision))
    return {k:v for k,v in result.items() if k not in ("request_id", "revision")}


def _current_lookup(request_id):
    """발송/응답 시 잠긴 요청의 최신 차수로 후보를 읽는다."""
    def lookup(pickup, finish):
        revision = RequestRevision.objects.select_related("request").get(
            request_id=request_id, revision=F("request__current_revision"))
        return snapshot_lookup(*shifts_for(revision, db_now()))(pickup, finish)
    return lookup


def _run_model(operation):
    from psycopg import Error
    from .errors import MESSAGES
    try:
        with transaction.atomic():
            connection.ensure_connection()
            return operation(connection.connection)
    except ContractError as exc:
        status = 503 if exc.code == "LOOKUP_UNAVAILABLE" else 404 if exc.code in ("REQUEST_NOT_FOUND", "OFFER_NOT_FOUND") else 409
        raise Conflict(exc.code, MESSAGES.get(exc.code, "추천 조건을 다시 확인해 주세요."), status=status) from exc
    except Error as exc:
        # 원시 psycopg 호출의 업무 오류만 공개한다. 내부 DB 정보는 반환하지 않는다.
        if exc.sqlstate == "P0001":
            code = exc.diag.message_primary.split()[0]
            raise Conflict(code, MESSAGES.get(code, "추천 조건을 다시 확인해 주세요."),
                           status=404 if code in ("OFFER_NOT_FOUND", "REQUEST_NOT_FOUND") else 409) from exc
        if exc.sqlstate in ("40P01", "40001", "23P01"):
            raise Conflict("RETRY", "다른 처리와 겹쳤습니다. 다시 시도해 주세요.") from exc
        log.exception("추천 DB 처리 실패")
        raise Conflict("LOOKUP_UNAVAILABLE", "후보를 확인하지 못했습니다. 다시 시도해 주세요.", status=503) from exc


def publish_request(request_id, shipper, data):
    from hashlib import sha256
    from model.dispatch import publish
    row = RequestRevision.objects.filter(request_id=request_id, request__shipper=shipper,
                                         revision=F("request__current_revision")).first()
    if row is None:
        raise Conflict("REQUEST_NOT_FOUND", "요청을 찾을 수 없습니다.", status=404)
    if row.dispatch_mode != "AUTO":
        raise Conflict("NOT_AUTO", "자동 추천만 기사 찾기를 할 수 있습니다.")
    key = sha256(f"{shipper.pk}:{request_id}:{data['submission_id']}".encode()).hexdigest()
    return _run_model(lambda conn: publish(conn, shipper_id=shipper.pk, request_id=request_id,
                            expected_revision=data["expected_revision"], run_id="match-"+key,
                            pickup_at=data.get("pickup_at"), lookup=_current_lookup(request_id)))


def active_offers(driver):
    from model.dispatch import active
    return _run_model(lambda conn: active(conn, driver_id=driver.pk, lookup_for=_current_lookup))


def respond_to_offer(driver, offer_id, response):
    from model.dispatch import respond
    return _run_model(lambda conn: respond(conn, driver_id=driver.pk, offer_id=offer_id,
                                         response=response, lookup_for=_current_lookup))
