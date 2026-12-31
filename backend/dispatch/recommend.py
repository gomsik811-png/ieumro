"""서버의 근무·운행 기록을 김명현의 추천 모듈(model/)에 넘긴다.

조건 검사와 점수 계산은 model/이 하고, 여기서는 DB를 읽어 recommendation.v1 형식으로
바꾸기만 한다. 화면이 보낸 기사 상태나 시각은 쓰지 않는다.
"""

import logging
from collections import defaultdict
from copy import deepcopy
from datetime import datetime

from django.conf import settings
from django.db import DatabaseError, connection, transaction
from django.db.models import F, Q

from model.recommendation import ContractError
from model.scoring import REGION_VERSION
from model.schedule import snapshot_lookup
from model.service_ranking import rank_for_service
from model.slots import compare_slots, shipper_preview

from . import initial_schedule, model_fares
from .eligibility import bay_size, cargo_category_codes, cargo_sizes
from .errors import Conflict
from .lanes import LANES
from .models import Availability, DriverPreferredRegion, Hub, Request, RequestRevision, Trip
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


def request_payload(revision, draft_cargo=None):
    if draft_cargo is None:
        key = (revision.request_id, revision.revision)
        sizes = cargo_sizes([revision]).get(key, [])
        codes = cargo_category_codes([revision]).get(key, [])
    else:
        # 검증된 단품 크기와 실제 수량을 읽는다. 총부피에 수량을 다시 곱하지 않는다.
        sizes = [[draft_cargo[k] for k in ("length_m", "width_m", "height_m", "quantity")]] if "length_m" in draft_cargo else []
        codes = [draft_cargo.get("category_id")]
    return {
        "request_id": revision.request_id,
        "revision": revision.revision,
        "dispatch_mode": revision.dispatch_mode,
        "origin_hub_id": revision.origin_hub_id,
        "destination_hub_id": revision.destination_hub_id,
        "required_type": revision.required_type,
        "weight_kg": revision.weight_kg,
        "volume_m3": _number(revision.volume_m3),
        "cargo_sizes_m": [list(map(float, size[:3])) for size in sizes],
        "cargo_quantities": [size[3] for size in sizes],
        "cargo_category_codes": codes,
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


def _regional_preferences(revision, driver_ids):
    """한 번의 지역/기사-지역 목록 조회로 같은 요청의 모든 근무에 동일한 근거를 적용한다."""
    hubs = dict(Hub.objects.filter(
        pk__in=(revision.origin_hub_id, revision.destination_hub_id)
    ).values_list("hub_id", "region_id"))
    origin, destination = hubs.get(revision.origin_hub_id), hubs.get(revision.destination_hub_id)
    choices = defaultdict(set)
    for driver_id, region in DriverPreferredRegion.objects.filter(driver_id__in=driver_ids).values_list(
        "driver_id", "region_id"
    ):
        choices[driver_id].add(region)
    results = {}
    for driver_id in driver_ids:
        preferred = choices[driver_id]
        if not preferred:
            pair = (None, None, "UNREGISTERED")
        elif origin is None or destination is None:
            pair = (None, None, "MISSING_REGION")
        else:
            pair = (origin in preferred, destination in preferred, "REGISTERED_REGIONS")
        results[driver_id] = dict(zip(("prefers_origin", "prefers_destination", "preference_source"), pair))
    return results


def shifts_for(revision, now):
    """승인된 기사의 근무 목록(has_overlap 제외)과, 그 기사·차량의 예약된 시간."""
    rows = list(
        Availability.objects.select_related("driver", "vehicle")
        .filter(driver__approval_status="APPROVED", data_mode=revision.request.data_mode, available_to__gt=now)
        .order_by("availability_id")
    )
    driver_ids = {a.driver_id for a in rows}
    preferences = _regional_preferences(revision, driver_ids)
    shifts = []
    for a in rows:
        bay = bay_size(a.vehicle)
        deadhead_km, approach_min = _number(a.deadhead_km), a.approach_min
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
                "cargo_bay_m": list(map(float, bay)) if bay else None,
                "volume_fill_rate": float(settings.VOLUME_FILL_RATE),
                "available_from": _time(a.available_from),
                "available_to": _time(a.available_to),
                "deadhead_km": deadhead_km,
                "approach_min": approach_min,
                **preferences[a.driver_id],
                "driver_state": "EMPTY",
                "current_unload_at": None,
                "next_pickup_at": None,
                "transfer_min": None,
            }
        )
    # 일찍 끝난 운행도 예약 시간이 남아 있으면 겹침으로 본다. SQL의 offer_overlaps()와 같다.
    reserved = Trip.objects.filter(
        Q(driver_id__in=[a.driver_id for a in rows]) | Q(vehicle_id__in=[a.vehicle_id for a in rows]),
        Q(reserved_to__gt=now) | ~Q(status="COMPLETED"),
        data_mode=revision.request.data_mode,
    )
    return shifts, initial_schedule.read_reservations(revision, list(reserved), now)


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


def _slot_results(revision, now, driver_ranking, *, draft_cargo=None):
    return compare_slots(
        {
            "schema_version": SCHEMA_VERSION,
            "score_version": REGION_VERSION,
            "preview_id": new_id("preview"),
            "match_mode": "INITIAL",
            "data_mode": settings.DATA_MODE,
            "evaluated_at": _time(now),
            "request": request_payload(revision, draft_cargo),
        },
        snapshot_lookup(*shifts_for(revision, now), now=now),
        route_km=revision.route_km,
        driver_ranking=driver_ranking,
    )


def _compare(revision, draft_cargo=None):
    enabled = settings.DRIVER_MODEL_ENABLED and settings.DATA_MODE == "DEMO"
    baseline = _slot_results(revision, db_now(), enabled, draft_cargo=draft_cargo)
    return _slot_times(shipper_preview(baseline))


def _read_preview(operation):
    """허용한 시각마다 가능한 기사 수. 조회만 하며 요청과 제안을 바꾸지 않는다.

    모든 표를 같은 시점으로 읽고, 실수로 쓰는 코드가 들어와도 DB가 막도록 읽기 전용으로 연다.
    """
    try:
        with transaction.atomic(durable=True):
            with connection.cursor() as cursor:
                cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            return operation()
    except (ContractError, DatabaseError) as exc:
        if getattr(exc, "code", None) == "TOO_MANY_SLOTS":
            raise Conflict("TOO_MANY_SLOTS", "비교할 시각이 너무 많습니다. 허용 시간을 줄여 주세요.", status=400) from exc
        # 후보 0명과 구분되어야 한다. 원인은 서버 기록에만 남긴다.
        log.exception("시간대 비교 실패")
        raise Conflict("LOOKUP_UNAVAILABLE", "후보를 확인하지 못했습니다. 다시 시도해 주세요.", status=503) from exc


def _slot_times(result):
    for slot in result["slots"]:
        slot["pickup_at"] = datetime.fromisoformat(slot["pickup_at"])
        slot["expected_unload_at"] = datetime.fromisoformat(slot["expected_unload_at"])
    for key in ("evaluated_at", "selected_pickup_at"):
        result[key] = datetime.fromisoformat(result[key])
    return result


def preview_slots(request_id, shipper):
    return _read_preview(lambda: _preview(request_id, shipper))


def _draft_revision(data, route=None):
    """A33: 임시 입력 객체는 DB에 저장하지 않는다. 실제 등록 때 새로 계산한다."""
    if data["dispatch_mode"] != "AUTO":
        raise Conflict("NOT_AUTO", "자동 추천만 미리 볼 수 있습니다.", status=400)
    lane = route[:2] if route else LANES.get((data["origin_hub_id"], data["destination_hub_id"]))
    if lane is None:
        raise Conflict("LANE_NOT_SUPPORTED", "아직 거리와 주행 시간이 등록되지 않은 구간입니다.", status=400)
    cargo = data.get("cargo", {})
    data = {k: v for k, v in data.items() if k not in ("cargo", "submission_id", "receiver_name", "receiver_phone")}
    # API가 받는 식별자는 사용하지 않고, 모델 내부의 조회 키만 생성한다.
    draft = Request(request_id=new_id("draft"), data_mode=settings.DATA_MODE)
    revision = RequestRevision(request=draft, revision=1, selected_pickup_at=data["preferred_at"],
                               route_km=lane[0], drive_min=lane[1], **data)
    return revision, cargo


def preview_unregistered(data, route=None):
    result = _read_preview(lambda: _compare(*_draft_revision(data, route)))
    return {k: v for k, v in result.items() if k not in ("request_id", "revision")}


def compare_fares(data, route=None):
    """거리·운행·근무·안전 조건은 한 번만 읽고 독립된 복사본에서 운임만 바꾼다."""
    def evaluate():
        quote = model_fares.preview(data["quote"], route)
        if quote["status"] == "ROUTE_PENDING":
            raise Conflict("LANE_NOT_SUPPORTED", quote["message"], status=400)
        draft, cargo = _draft_revision(data["request"], route)
        now = db_now()
        baseline = _slot_results(draft, now, driver_ranking=None, draft_cargo=cargo)
        scenarios = []
        seen = set()
        for source, amount in (
            ("CURRENT", draft.fare_krw),
            ("MODEL", quote["estimate_krw"]),
            ("CUSTOM", data.get("custom_fare_krw")),
        ):
            if amount is None or amount in seen:
                continue
            seen.add(amount)
            scenario = deepcopy(baseline)
            for slot in scenario["slots"]:
                rank_for_service(slot["result"], route_km=draft.route_km, fare_krw=amount,
                                 enabled=settings.DRIVER_MODEL_ENABLED and settings.DATA_MODE == "DEMO")
            slots = _slot_times(shipper_preview(scenario))["slots"]
            scenarios.append({"source": source, "fare_krw": amount, "slots": slots})
        return {"evaluated_at": now, "fare_preview": quote, "scenarios": scenarios}

    return _read_preview(evaluate)
