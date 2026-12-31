"""배차 처리. 화면(views.py)과 SQL 함수 사이의 순서를 여기에서만 정한다."""

import uuid
from datetime import timedelta

from django.conf import settings
from django.db import connection, transaction
from django.db.models import F
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from . import eligibility, initial_schedule, places, trip_progress
from .errors import Conflict
from .lanes import LANES, PATHS
from .models import (
    Assignment,
    Availability,
    CargoItem,
    Contract,
    ContractSignature,
    DeliveryConfirmation,
    Driver,
    DriverVehicle,
    LocationConsent,
    MatchCandidate,
    MatchRun,
    Offer,
    Request,
    RequestRevision,
    Settlement,
    TransportEvent,
    Trip,
    Vehicle,
)


def new_id(prefix):
    return f"{prefix}-{uuid.uuid4().hex}"


def lock_schedule(driver, availability_id):
    """고치거나 지울 일정을 잠가 돌려준다. 수락도 기사를 먼저 잠그므로 확정과 동시에 바뀌지 않는다."""
    type(driver).objects.select_for_update(no_key=True).get(pk=driver.pk)
    row = Availability.objects.select_for_update().filter(driver=driver, pk=availability_id).first()
    if row is None:
        raise Conflict("SCHEDULE_NOT_FOUND", "운행 일정을 찾을 수 없습니다.", status=404)
    busy = Trip.objects.filter(
        driver=driver, vehicle_id=row.vehicle_id, reserved_from__lt=row.available_to, reserved_to__gt=row.available_from
    )
    if busy.exclude(status="COMPLETED").exists():
        raise Conflict("SCHEDULE_IN_USE", "확정된 배차가 있어 바꿀 수 없습니다. 운송을 마친 뒤 다시 시도해 주세요.")
    return row


def lock_vehicle(driver, vehicle_id):
    """고칠 내 차량을 잠가 돌려준다. 수락과 같은 기사 → 차량 순서라 확정과 동시에 바뀌지 않는다."""
    type(driver).objects.select_for_update(no_key=True).get(pk=driver.pk)
    mine = DriverVehicle.objects.filter(driver=driver, active=True).values("vehicle_id")
    row = Vehicle.objects.select_for_update(no_key=True).filter(pk=vehicle_id, pk__in=mine).first()
    if row is None:
        raise Conflict("VEHICLE_NOT_FOUND", "차량을 찾을 수 없습니다.", status=404)
    if row.owners.exclude(driver=driver).exists():
        raise Conflict("VEHICLE_MISMATCH", "다른 기사도 쓰는 차량이라 고칠 수 없습니다.")
    if Trip.objects.filter(vehicle=row).exclude(status="COMPLETED").exists():
        raise Conflict(
            "VEHICLE_IN_USE", "확정된 배차에 쓰는 차량이라 고칠 수 없습니다. 운송을 마친 뒤 다시 시도해 주세요."
        )
    return row


def _one(sql, params):
    with connection.cursor() as cursor:
        cursor.execute(sql, params)
        return cursor.fetchone()


def db_now():
    return _one("SELECT clock_timestamp()", [])[0]


def current_revision(request):
    return RequestRevision.objects.select_related("request", "origin_hub", "destination_hub").get(
        request_id=request.request_id, revision=request.current_revision
    )


def registered_before(shipper, body):
    """같은 submission_id로 이미 등록한 요청. 길찾기 장애나 지난 시각 때문에 첫 접수 결과를 못 알려 주는 일이 없게 먼저 본다."""
    submission_id = body.get("submission_id") if hasattr(body, "get") else None
    if not isinstance(submission_id, str) or not submission_id:
        return None
    first = (
        RequestRevision.objects.select_related("request")
        .filter(request__shipper=shipper, revision=1, submission_id=submission_id)
        .first()
    )
    if first is None:
        return None
    # 화면은 내용이 바뀌면 새 번호를 만든다. 번호가 같은데 화물이나 운임이 다르면 처음 등록을 결과로 돌려줄 수 없다.
    same = ("weight_kg", "fare_krw", "required_type", "cargo_category", "dispatch_mode")
    if any(name in body and str(body[name]).strip() != str(getattr(first, name)) for name in same):
        raise Conflict("SUBMISSION_CONFLICT", "이미 다른 내용으로 등록한 번호입니다. 등록 화면을 다시 열어 주세요.")
    return first.request


@transaction.atomic
def create_request(shipper, data, route=None):
    """(요청, 새로 만들었는지)를 돌려준다. data의 cargo는 화물의 종류, 수량, 크기다.
    route는 입력한 주소 사이의 도로 경로이고, 거점만 골랐으면 정해 둔 구간 거리를 쓴다.

    submission_id가 같으면 처음 만든 요청을 돌려준다. DB의 고유 제약은 요청 하나 안에서만
    걸려 있으므로, 화주 행을 잠가 같은 화주의 등록을 차례로 처리한다.
    """
    if submission_id := data.get("submission_id"):
        type(shipper).objects.select_for_update(no_key=True).get(pk=shipper.pk)
        first = Request.objects.filter(
            shipper=shipper, revisions__revision=1, revisions__submission_id=submission_id
        ).first()
        if first is not None:
            return first, False
    lane = route[:2] if route else LANES.get((data["origin_hub_id"], data["destination_hub_id"]))
    if lane is None:
        raise Conflict("LANE_NOT_SUPPORTED", "아직 거리와 주행 시간이 등록되지 않은 구간입니다.", status=400)
    route_km, drive_min = lane
    deadline = data.get("delivery_deadline_at")
    work = timedelta(minutes=data["load_min"] + drive_min + data["unload_min"])
    if deadline and data["preferred_at"] + work > deadline:
        # 받을 수 있는 기사가 없는 요청이다. 다른 입력 오류처럼 칸 아래에 보여 줄 수 있게 알린다.
        raise ValidationError({"delivery_deadline_at": ["예상 하차 시각보다 빠를 수 없습니다."]})
    cargo = data.pop("cargo")
    receiver = {name: data.pop(name, None) for name in ("receiver_name", "receiver_phone")}
    number = _one("SELECT nextval('freight.request_number_seq')", [])[0]
    request = Request.objects.create(request_id=str(number), shipper=shipper, data_mode=settings.DATA_MODE, **receiver)
    RequestRevision.objects.create(
        request=request,
        revision=1,
        selected_pickup_at=data["preferred_at"],
        route_km=route_km,
        drive_min=drive_min,
        time_source="KAKAO" if route else "DEMO",
        **data,
    )
    CargoItem.objects.create(
        cargo_item_id=new_id("cargo"),
        request=request,
        revision=1,
        cargo_category=data["cargo_category"],
        weight_kg=data["weight_kg"],
        volume_m3=data.get("volume_m3"),
        **cargo,
    )
    return request, True


@transaction.atomic
def cancel_request(request_id, shipper):
    request = Request.objects.select_for_update().filter(request_id=request_id, shipper=shipper).first()
    if request is None:
        raise Conflict("REQUEST_NOT_FOUND", "요청을 찾을 수 없습니다.", status=404)
    if request.status == "CANCELLED":
        return request
    if request.status not in ("OPEN", "OFFERING", "ON_HOLD"):
        raise Conflict("REQUEST_LOCKED", "배차가 확정된 요청은 취소할 수 없습니다.")
    request.status = "CANCELLED"
    request.save(update_fields=["status"])
    return request


def accept_call(request_id, driver, legs=None):
    """직접 배차. (배차, 새로 확정했는지)를 돌려준다.

    조건이 맞지 않으면 사유를 저장한 뒤 422로 알린다. 저장을 되돌리지 않도록
    트랜잭션을 마치고 나서 예외를 낸다. legs는 중간에 들를 곳이 있는 시연 운행을 만들 때만 쓴다.
    """
    assignment, created, reasons = _accept_call(request_id, driver, legs)
    if reasons:
        raise Conflict(
            "NOT_ELIGIBLE",
            "조건이 맞지 않아 이 콜을 받을 수 없습니다.",
            status=422,
            reasons=eligibility.describe(reasons),
        )
    return assignment, created


@transaction.atomic
def _accept_call(request_id, driver, legs):
    # 요청 → 기사 순서로 잠근다. respond_offer()도 같은 순서라 교착이 생기지 않는다.
    request = Request.objects.select_for_update().filter(request_id=request_id).first()
    if request is None:
        raise Conflict("REQUEST_NOT_FOUND", "요청을 찾을 수 없습니다.", status=404)
    done = Assignment.objects.filter(request=request).first()
    if done is not None:
        if done.driver_id == driver.driver_id:
            return done, False, None
        raise Conflict("TAKEN", "다른 기사에게 배차되었습니다.")
    revision = current_revision(request)
    if revision.dispatch_mode != "DIRECT":
        raise Conflict("NOT_DIRECT", "콜 목록에서 직접 수락할 수 있는 요청이 아닙니다.")
    if request.status != "OPEN":
        raise Conflict("STALE_REQUEST", "지금은 수락할 수 없는 요청입니다.")
    driver = type(driver).objects.select_for_update(no_key=True).get(pk=driver.pk)
    if driver.approval_status != "APPROVED":
        raise Conflict("NOT_APPROVED", "승인된 기사만 콜을 받을 수 있습니다.", status=403)

    # AUTO 수락과 같은 기사 → 차량 순서. 같은 차량을 여러 기사가 써도
    # 갱신된 운행을 차량 잠금 뒤 다시 읽는다. 다중 차량은 ID 순으로 잠근다.
    vehicle_ids = list(driver.availabilities.values_list("vehicle_id", flat=True).distinct())
    locked_vehicles = list(Vehicle.objects.select_for_update(no_key=True)
                           .filter(pk__in=vehicle_ids).order_by("pk"))
    availabilities = list(driver.availabilities.filter(vehicle_id__in=[v.pk for v in locked_vehicles])
                          .select_related("vehicle"))
    now = db_now()
    result = eligibility.check(
        revision, driver, now, eligibility.cargo_sizes([revision]), availabilities=availabilities
    )
    run = _save_evaluation(revision, driver, result, now)
    if not result.ok:
        return None, False, result.reasons

    # 다른 기사가 혼적으로 찾아 둔 제안은 직접 수락을 막지 않는다. 확정하지 못하면 이 변경도 되돌아간다.
    Offer.objects.filter(request=request, match_mode="ADD_ON", response="PENDING").update(
        response="CANCELLED", cancel_reason="TAKEN", closed_at=now
    )
    expires = now + timedelta(minutes=settings.OFFER_EXPIRES_MIN)
    _one("SELECT send_offers(%s, %s, %s)", [run.run_id, expires, now])
    offer_id = f"{run.run_id}:{driver.driver_id}"
    code = _one("SELECT result_code FROM respond_offer(%s, %s, 'ACCEPTED')", [offer_id, driver.driver_id])[0]
    if code != "ACCEPTED":
        raise Conflict(code, "지금은 수락할 수 없는 요청입니다.")
    return _confirm(revision, driver, result, offer_id, legs), True, None


def _save_evaluation(revision, driver, result, now):
    a = result.availability
    prefers_origin, prefers_destination = eligibility.region_preferences({driver.pk}, revision)[driver.pk]
    run = MatchRun.objects.create(
        run_id=new_id("run"),
        request_id=revision.request_id,
        revision=revision.revision,
        pickup_at=revision.selected_pickup_at,
        evaluated_at=now,
        policy="DISTANCE",
        eligible_count=int(result.ok),
        data_mode=revision.request.data_mode,
        max_deadhead_km=settings.MAX_DEADHEAD_KM,
    )
    MatchCandidate.objects.create(
        run=run,
        driver=driver,
        availability=a,
        vehicle_id=a and a.vehicle_id,
        eligible=result.ok,
        reason_codes=result.reasons,
        rank=1 if result.ok else None,
        deadhead_km=result.deadhead_km,
        approach_min=result.approach_min,
        remaining_min=result.remaining_min,
        prefers_origin=prefers_origin,
        prefers_destination=prefers_destination,
        feature_snapshot={
            "dispatch_mode": "DIRECT",
            "weight_kg": revision.weight_kg,
            "capacity_kg": a and a.vehicle.capacity_kg,
            "available_from": a and a.available_from.isoformat(),
            "available_to": a and a.available_to.isoformat(),
        },
    )
    return run


def _confirm(revision, driver, result, offer_id, legs=None):
    """수락한 제안을 운행, 배차, 경로로 저장한다. 계약서 1버전은 SQL 트리거가 만든다.

    legs는 (다음 거점, km, 분) 목록이다. 없으면 상차지에서 하차지로 바로 간다.
    """
    availability = result.availability
    pickup = revision.selected_pickup_at
    finish = revision.expected_unload_at
    trip = Trip.objects.create(
        trip_id=new_id("trip"),
        driver=driver,
        vehicle_id=availability.vehicle_id,
        reserved_from=pickup - timedelta(minutes=result.approach_min),
        reserved_to=finish,
        data_mode=revision.request.data_mode,
    )
    assignment = Assignment.objects.create(
        assignment_id=new_id("asg"),
        request_id=revision.request_id,
        request_revision=revision.revision,
        offer_id=offer_id,
        driver=driver,
        vehicle_id=availability.vehicle_id,
        trip=trip,
        joined_revision=1,
        # 자동 배차와 같이 수락 시각을 쓴다. 시계가 뒤로 보정돼도 시각 순서가 유지된다.
        assigned_at=_one("SELECT responded_at FROM offers WHERE offer_id = %s", [offer_id])[0],
        reserved_from=trip.reserved_from,
        reserved_to=trip.reserved_to,
    )

    def action(kind):
        return {"action_seq": 1, "request_id": revision.request_id, "action_type": kind}

    leave = pickup + timedelta(minutes=revision.load_min)
    stops = [
        {
            "stop_seq": 1,
            "hub_id": revision.origin_hub_id,
            "planned_arrival_at": pickup,
            "planned_departure_at": leave,
            "actions": [action("PICKUP")],
        }
    ]
    segments = []
    for seq, (hub_id, km, minutes) in enumerate(
        legs or [(revision.destination_hub_id, revision.route_km, revision.drive_min)], 1
    ):
        leave += timedelta(minutes=minutes)
        stops.append(
            {
                "stop_seq": seq + 1,
                "hub_id": hub_id,
                "planned_arrival_at": leave,
                "planned_departure_at": leave,
                "actions": [],
            }
        )
        segments.append({"segment_seq": seq, "segment_km": km, "segment_min": minutes})
    stops[-1].update(planned_departure_at=finish, actions=[action("DROPOFF")])
    save_route(assignment, 1, stops, segments)
    return assignment


def save_route(assignment, route_revision, stops, segments):
    """새로 더한 배차와 함께 방문 순서의 다음 차수를 저장하고 확정한다. 구간 적재량은 SQL 트리거가 계산한다."""
    trip = Trip.objects.get(pk=assignment.trip_id)
    route = [trip.trip_id, route_revision]
    ids = {stop["stop_seq"]: new_id("stop") for stop in stops}
    with connection.cursor() as cursor:
        cursor.execute(
            "INSERT INTO trip_orders(trip_id,request_id,request_revision,assignment_id) VALUES (%s,%s,%s,%s)",
            [trip.trip_id, assignment.request_id, assignment.request_revision, assignment.assignment_id],
        )
        cursor.execute(
            "INSERT INTO route_revisions(trip_id,route_revision,route_source,total_km,total_min)"
            " SELECT %s,%s,'DEMO',%s,ceil(extract(epoch FROM %s::timestamptz-%s::timestamptz)/60)",
            [
                *route,
                sum(x["segment_km"] for x in segments),
                stops[-1]["planned_departure_at"],
                stops[0]["planned_arrival_at"],
            ],
        )
        for stop in stops:
            cursor.execute(
                "INSERT INTO trip_stops(stop_id,trip_id,route_revision,stop_seq,hub_id,planned_arrival_at,planned_departure_at)"
                " VALUES (%s,%s,%s,%s,%s,%s,%s)",
                [
                    ids[stop["stop_seq"]],
                    *route,
                    *(stop[k] for k in ("stop_seq", "hub_id", "planned_arrival_at", "planned_departure_at")),
                ],
            )
            for action in stop["actions"]:
                cursor.execute(
                    "INSERT INTO trip_stop_actions(stop_id,action_seq,trip_id,route_revision,request_id,action_type)"
                    " VALUES (%s,%s,%s,%s,%s,%s)",
                    [
                        ids[stop["stop_seq"]],
                        action["action_seq"],
                        *route,
                        action["request_id"],
                        action["action_type"],
                    ],
                )
        for x in segments:
            seq = x["segment_seq"]
            cursor.execute(
                "INSERT INTO trip_segments(trip_id,route_revision,segment_seq,from_stop_id,to_stop_id,segment_km,segment_min)"
                " VALUES (%s,%s,%s,%s,%s,%s,%s)",
                [*route, seq, ids[seq], ids[seq + 1], x["segment_km"], x["segment_min"]],
            )
        cursor.execute("UPDATE route_revisions SET confirmed=true WHERE trip_id=%s AND route_revision=%s", route)


@transaction.atomic
def sign_contract(assignment, role, account_id, content_sha256):
    contract = (
        Contract.objects.select_for_update().filter(assignment=assignment).exclude(status="SUPERSEDED").get()
    )
    if contract.content_sha256 != content_sha256:
        raise Conflict("STALE_CONTRACT", "계약서가 바뀌었습니다. 최신 내용을 확인한 뒤 서명해 주세요.")
    if not ContractSignature.objects.filter(contract=contract, signer_role=role).exists():
        ContractSignature.objects.create(
            signature_id=new_id("sign"),
            contract=contract,
            content_sha256=content_sha256,
            signer_role=role,
            signer_account_id=account_id,
        )
        contract.refresh_from_db()
    return contract


NEXT_STATUS = {"ASSIGNED": "LOADED", "LOADED": "IN_TRANSIT", "IN_TRANSIT": "COMPLETED"}


@transaction.atomic
def change_status(assignment, status, lat=None, lon=None):
    """상차 완료 → 운송 시작 → 하차 완료. 서명 전 상차는 SQL 트리거가 막는다.

    lat, lon은 상차 완료를 누른 곳이다. 위치 때문에 상차를 막지 않으므로, 동의하지 않은 기사의 위치는 버린다.
    """
    request = Request.objects.select_for_update().get(pk=assignment.request_id)
    if request.status == status:
        return request
    if NEXT_STATUS.get(request.status) != status:
        raise Conflict("INVALID_STATUS", f"{request.status} 상태에서 {status}(으)로 바꿀 수 없습니다.")
    if status == "COMPLETED" and not DeliveryConfirmation.objects.filter(assignment=assignment).exists():
        raise Conflict("RECEIPT_REQUIRED", "받는 사람의 인수 번호를 확인해야 하차를 완료할 수 있습니다.")
    if status == "LOADED":
        # 위치 동의를 확인할 때 기사를 잠그므로, 운행을 잠그는 순서 검사보다 먼저 한다.
        if lat is not None:
            # 동의를 거두는 처리와 겹치지 않게 record_location과 같은 순서로 잠근다.
            Driver.objects.select_for_update(no_key=True).get(pk=assignment.driver_id)
            if location_consent(assignment.driver_id) is None:
                lat = lon = None
        # 혼적 수락도 운행을 잠그므로, 상차를 시작한 운행에 화물이 추가되지 않는다.
        Trip.objects.select_for_update(no_key=True).get(pk=assignment.trip_id)
    trip_progress.guard(assignment, status)
    # 서버 시계가 뒤로 보정돼도 앞 단계보다 이른 시각을 남기지 않는다.
    steps = assignment.events.filter(event_type__in=NEXT_STATUS.values())
    before = [assignment.assigned_at, assignment.arrived_at, *steps.values_list("occurred_at", flat=True)]
    now = max(db_now(), *filter(None, before))
    TransportEvent.objects.create(
        event_id=new_id("event"),
        assignment=assignment,
        event_type=status,
        occurred_at=now,
        lat=lat,
        lon=lon,
        data_mode=request.data_mode,
    )
    request.status = status
    request.save(update_fields=["status"])
    if status == "IN_TRANSIT":
        Trip.objects.filter(pk=assignment.trip_id).update(status="IN_TRANSIT")
    elif status == "COMPLETED":
        Assignment.objects.filter(pk=assignment.pk).update(completed_at=now)
        # 함께 실은 화물을 모두 내려야 운행이 끝난다. 동시에 내려도 놓치지 않게 운행을 잠그고 센다.
        trip = Trip.objects.select_for_update(no_key=True).get(pk=assignment.trip_id)
        if not Assignment.objects.filter(trip=trip, completed_at=None).exists():
            trip.status = "COMPLETED"
            trip.save(update_fields=["status"])
        # 정산액은 SQL 트리거가 계약 운임과 이미 승인된 추가 비용으로 채운다.
        Settlement.objects.create(
            settlement_id=new_id("settlement"), assignment=assignment, amount_krw=None, data_mode=request.data_mode
        )
    return request


SIMULATED = "시연 주행"
# 기사 화면의 동의 문구(LocationConsentDialog.tsx)를 바꾸면 함께 올린다. 예전 문구에 동의한 기사에게 다시 묻는다.
CONSENT_VERSION = "LOC-v2"


def location_consent(driver_id):
    """지금 문구에 동의한 기록. 없으면 None."""
    return LocationConsent.objects.filter(
        driver_id=driver_id, policy_version=CONSENT_VERSION, withdrawn_at=None
    ).first()


@transaction.atomic
def agree_location(driver, version):
    if version != CONSENT_VERSION:
        raise Conflict("STALE_CONSENT", "동의 내용이 바뀌었습니다. 화면을 새로 고쳐 다시 확인해 주세요.")
    Driver.objects.select_for_update(no_key=True).get(pk=driver.pk)
    if consent := location_consent(driver.pk):
        return consent
    now = db_now()
    LocationConsent.objects.filter(driver=driver, withdrawn_at=None).update(withdrawn_at=now)
    return LocationConsent.objects.create(
        consent_id=new_id("consent"), driver=driver, policy_version=version, agreed_at=now
    )


@transaction.atomic
def withdraw_location(driver):
    """동의를 거두면 이미 받은 실제 위치도 지운다. 시연 주행의 가상 위치는 개인의 위치가 아니라 남긴다."""
    Driver.objects.select_for_update(no_key=True).get(pk=driver.pk)
    LocationConsent.objects.filter(driver=driver, withdrawn_at=None).update(withdrawn_at=db_now())
    TransportEvent.objects.filter(assignment__driver=driver, event_type="LOCATION", note=None).delete()
    TransportEvent.objects.filter(assignment__driver=driver, event_type="LOADED").update(lat=None, lon=None)


@transaction.atomic
def record_location(assignment, lat, lon, simulated=False):
    """기사의 현재 위치를 남긴다. 화주에게 보이는 값이라 운송 중에만 받는다."""
    request = Request.objects.select_for_update().get(pk=assignment.request_id)
    if request.status != "IN_TRANSIT":
        raise Conflict("NOT_IN_TRANSIT", "운송 중일 때만 위치를 보낼 수 있습니다.")
    # 동의를 거두는 처리와 겹쳐도 지운 뒤에 위치가 다시 남지 않게 기사를 잠그고 확인한다.
    Driver.objects.select_for_update(no_key=True).get(pk=assignment.driver_id)
    if not simulated and location_consent(assignment.driver_id) is None:
        raise Conflict("LOCATION_CONSENT_REQUIRED", "위치 제공에 동의해야 위치를 보낼 수 있습니다.")
    return TransportEvent.objects.create(
        event_id=new_id("event"),
        assignment=assignment,
        event_type="LOCATION",
        occurred_at=db_now(),
        lat=lat,
        lon=lon,
        note=SIMULATED if simulated else None,
        data_mode=request.data_mode,
    )


def loading_gap_km(assignment, status, lat, lon):
    """상차 완료를 누른 곳에서 상차지까지의 직선거리. 막는 조건이 아니라 화주에게 보여 줄 값이다."""
    if status not in ("LOADED", "IN_TRANSIT") or lat is None or lon is None:
        return None
    event = assignment.events.filter(event_type="LOADED", lat__isnull=False).first()
    if event is None or location_consent(assignment.driver_id) is None:
        return None
    return round(places.distance_km(event.lat, event.lon, lat, lon), 1)


def tracking(assignment, status, revision):
    """지도에 그릴 경로와 마지막 위치. 운송이 끝나면 기사의 위치를 더 보여 주지 않는다."""
    lane = (revision.origin_hub_id, revision.destination_hub_id)
    known = lane in PATHS and not (revision.origin_address or revision.destination_address)
    position, sharing = None, location_consent(assignment.driver_id) is not None
    if status == "IN_TRANSIT":
        found = assignment.events.filter(event_type="LOCATION")
        if not sharing:
            found = found.exclude(note=None)
        position = found.order_by("-occurred_at", "-event_id").first()
    return {
        "status": status,
        "path": PATHS[lane] if known else places.path_of(revision),
        "position": position,
        "sharing": sharing or position is not None,
        "loading_gap_km": loading_gap_km(assignment, status, *places.point(revision, "origin")),
    }


def list_calls(driver):
    """직접 배차로 모집 중인 요청과, 이 기사가 받을 수 있는지를 함께 돌려준다."""
    now = timezone.now()
    availabilities = list(driver.availabilities.select_related("vehicle"))
    trips = eligibility.reserved_trips(driver)
    revisions = list(
        RequestRevision.objects.with_order()
        .filter(
            request__status="OPEN",
            request__data_mode=settings.DATA_MODE,
            revision=F("request__current_revision"),
            dispatch_mode="DIRECT",
            selected_pickup_at__gt=now,
        )
        .order_by("selected_pickup_at", "request_id")
    )
    sizes = eligibility.cargo_sizes(revisions)
    categories = eligibility.cargo_category_codes(revisions)
    schedule_snapshot = initial_schedule.reservation_snapshot(revisions, trips, now)
    return [(r, eligibility.check(r, driver, now, sizes, availabilities, trips,
                                  categories=categories, schedule_snapshot=schedule_snapshot))
            for r in revisions]
