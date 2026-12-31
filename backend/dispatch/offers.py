"""자동 추천: 기사 찾기, 등급별 공개, 추천 콜 응답.

발송과 응답의 규칙은 김명현의 model/dispatch.py와 DB v0.5의 SQL 함수에 있다. 여기서는
Django 트랜잭션 안에서 그 함수를 부르고, 결과를 API의 코드와 문구로 바꾼다.
"""

import functools
import hashlib
import logging
from contextlib import contextmanager
from datetime import timedelta

from django.conf import settings
from django.core.cache import cache
from django.db import DatabaseError, connection, transaction
from django.db.models import Exists, F, OuterRef

from model import dispatch as rules
from model.recommendation import ContractError
from model.scoring import REGION_VERSION
from model.schedule import snapshot_lookup
from model.service_ranking import order_active_offers

from .errors import Conflict, from_database
from .models import Driver, MatchCandidate, MatchRun, Offer, Request, RequestRevision, Vehicle
from .recommend import preview_slots, request_payload, shifts_for
from .services import current_revision, db_now

log = logging.getLogger(__name__)
CLOSED_NOTICE = timedelta(minutes=10)
HOLD_SECONDS = 30


def demo_clock():
    """시연 자료의 기준 시각. None이면 DB 시각을 쓴다. 시험에서만 바꾼다."""
    return None


def now():
    return demo_clock() or db_now()


MESSAGES = {
    "REQUEST_NOT_FOUND": (404, "요청을 찾을 수 없습니다."),
    "OFFER_NOT_FOUND": (404, "추천 콜을 찾을 수 없습니다."),
    "NOT_AUTO": (409, "직접 배차 요청은 기사를 추천하지 않습니다."),
    "STALE_REQUEST": (409, "요청 내용이 바뀌었습니다. 최신 내용을 확인해 주세요."),
    "RUN_CONFLICT": (409, "요청 내용이 바뀌었습니다. 최신 내용을 확인해 주세요."),
    "REQUEST_LOCKED": (409, "이미 배차되었거나 끝난 요청입니다."),
    "PAUSED_OFFERS": (409, "일시 보류된 추천 콜이 있습니다. 기존 기한까지 기다리거나 상차 시각을 변경해 주세요."),
    "ALREADY_OFFERING": (409, "이미 기사를 찾고 있습니다."),
    "INVALID_PICKUP": (409, "고를 수 없는 상차 시각입니다. 허용한 시간과 간격을 확인해 주세요."),
    "TAKEN": (409, "다른 기사에게 배차되었습니다."),
    "EXPIRED": (409, "응답 시간이 지나 수락할 수 없습니다."),
    "OVERLAP": (409, "이미 확정된 다른 운행과 시간이 겹칩니다."),
    "OFF_DUTY": (409, "콜 받기가 꺼져 있어 응답할 수 없습니다."),
    "INELIGIBLE": (409, "조건이 바뀌어 수락할 수 없습니다."),
    "REVISED": (409, "화주가 상차 시각을 변경해 이 콜은 취소되었습니다."),
    "REQUEST_CANCELLED": (409, "화주가 요청을 취소했습니다."),
    "REJECTED": (409, "이미 거절한 콜입니다."),
    "ALREADY_ACCEPTED": (409, "이미 수락한 콜입니다."),
    "NOT_OPEN": (409, "지금은 응답할 수 없는 콜입니다."),
    "TRIP_NOT_FOUND": (404, "운행을 찾을 수 없습니다."),
    "NOT_APPROVED": (403, "승인된 기사만 콜을 받을 수 있습니다."),
    "TRIP_STARTED": (409, "상차를 시작해 화물을 추가할 수 없습니다."),
    "STALE_ROUTE": (409, "운행이 변경되었습니다. 함께 실을 화물을 다시 찾아 주세요."),
    "CONSOLIDATION_NOT_ALLOWED": (409, "다른 화물과 함께 싣지 않기로 한 화물이 있습니다."),
    "VEHICLE_SIZE_REQUIRED": (409, "차량의 적재 부피, 적재함 크기, 문 크기를 등록해야 찾을 수 있습니다."),
    "REVIEW_REQUIRED": (409, "이미 실을 화물의 종류, 크기 또는 배송 마감을 확인할 수 없습니다."),
}


def failure(code, **extra):
    status, message = MESSAGES[code]
    return Conflict("STALE_REQUEST" if code == "RUN_CONFLICT" else code, message, status=status, **extra)


@contextmanager
def _rules_connection():
    """model/dispatch.py에 넘길 psycopg 연결.

    그 함수들은 스스로 conn.transaction()을 연다. 바깥 트랜잭션이 이미 시작된 상태여야
    저장 지점으로만 동작하고 중간에 커밋하지 않으므로, 먼저 한 문장을 실행해 둔다.
    """
    with transaction.atomic():
        db_now()
        with connection.wrap_database_errors:
            yield connection.connection


def translated(func):
    """규칙 위반은 API 오류로, 조회 장애는 503으로 바꾼다. 교착은 한 번만 다시 시도한다."""

    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        for last in (False, True):
            try:
                return func(*args, **kwargs)
            except ContractError as exc:
                if exc.code in MESSAGES:
                    raise failure(exc.code) from exc
                cause = exc
            except DatabaseError as exc:
                conflict = from_database(exc)
                if conflict and conflict.payload["code"] == "RETRY" and not last:
                    continue
                if conflict:
                    code = conflict.payload["code"]
                    raise (failure(code) if code in MESSAGES else conflict) from exc
                cause = exc
            log.error("자동 배차 처리 실패", exc_info=cause)
            raise Conflict(
                "LOOKUP_UNAVAILABLE", "후보를 확인하지 못했습니다. 다시 시도해 주세요.", status=503
            ) from cause

    return wrapper


def _lookup_revision(revision, moment, only_new=False):
    """한 차수의 후보 읽기. 최종 발송은 여전히 잠금 아래 최신 차수를 읽어 평가한다."""
    snapshot = snapshot_lookup(*shifts_for(revision, moment), now=moment)
    if not only_new:
        return snapshot
    asked = set(
        Offer.objects.filter(
            request_id=revision.request_id, revision=revision.revision, match_mode="INITIAL"
        ).values_list("driver_id", flat=True)
    )

    def lookup(pickup, finish):
        return [row for row in snapshot(pickup, finish) if row["driver_id"] not in asked]

    return lookup


def lookup_for(request_id, only_new=False):
    """발송·갱신·수락 시 최신 근무를 읽는다. only_new이면 이 차수에서 이미 연락한 기사를 뺀다."""

    def lookup(pickup, finish):
        revision = current_revision(Request.objects.get(pk=request_id))
        return _lookup_revision(revision, now(), only_new)(pickup, finish)

    return lookup


def _run_id(*parts):
    return "run-" + hashlib.sha256("\n".join(map(str, parts)).encode()).hexdigest()[:32]


@translated
def find_drivers(request_id, shipper, expected_revision, submission_id, pickup_at=None, only_new=False):
    """기사 찾기. 새 시각을 주면 차수를 올리고, 없으면 같은 시각으로 다시 찾는다.

    같은 submission_id로 다시 보내면 콜을 또 보내지 않는다. 후보 조회가 실패하면 차수와
    이전 콜까지 모두 처음 상태로 돌아간다.
    """
    seen = RequestRevision.objects.filter(
        request_id=request_id, request__shipper=shipper, revision=expected_revision
    ).first()
    if seen is None:
        exists = Request.objects.filter(pk=request_id, shipper=shipper).exists()
        raise failure("STALE_REQUEST" if exists else "REQUEST_NOT_FOUND")
    if seen.dispatch_mode != "AUTO":
        raise failure("NOT_AUTO")
    if pickup_at == seen.selected_pickup_at:
        pickup_at = None
    with _rules_connection() as conn:
        return rules.publish(
            conn,
            shipper_id=shipper.shipper_id,
            request_id=request_id,
            expected_revision=expected_revision,
            run_id=_run_id(request_id, submission_id),
            lookup=lookup_for(request_id, only_new),
            pickup_at=pickup_at,
            demo_at=demo_clock(),
            ttl_seconds=settings.OFFER_EXPIRES_MIN * 60,
            driver_ranking=settings.DRIVER_MODEL_ENABLED and settings.DATA_MODE == "DEMO",
            score_version=REGION_VERSION,
        )


def find_after_signup(request, shipper):
    """자동 추천으로 등록한 직후의 기사 찾기. 실패해도 등록은 남기고, 화주가 다시 찾을 수 있다."""
    try:
        find_drivers(request.request_id, shipper, 1, "registration")
    except Conflict as exc:
        log.warning("등록 직후 기사 찾기 실패: 요청 %s, %s", request.request_id, exc.payload["code"])


@translated
def refresh(request_id):
    """만료된 콜과 조건이 바뀐 콜을 닫고, 필요하면 다음 등급을 앞당기거나 요청을 보류한다."""
    with _rules_connection() as conn:
        rules.recheck(conn, request_id, lookup_for(request_id), demo_at=demo_clock())


def pending_requests(driver=None):
    """현재 차수의 최초 자동 대기 콜. 보류 중 콜도 만료와 복원 대상이다."""
    qs = Offer.objects.filter(response="PENDING", match_mode="INITIAL",
                              revision=F("request__current_revision"),
                              request__status__in=["OFFERING", "ON_HOLD"],
                              request__data_mode=settings.DATA_MODE)
    if driver is not None:
        qs = qs.filter(driver=driver)
    return qs


def refresh_driver(driver):
    """기사 ON/OFF를 커밋한 뒤 요청을 정렬해 갱신한다(기사 잠금과 요청 잠금을 함께 잡지 않는다)."""
    for request_id in pending_requests(driver).order_by("request_id").values_list("request_id", flat=True).distinct():
        try:
            refresh(request_id)
        except Conflict:
            log.warning("콜 상태 갱신 실패, 주기 작업에서 재시도: 요청 %s", request_id)


def refresh_all():
    """기사를 찾는 중 또는 보류된 활성 콜을 정리한다."""
    done = 0
    active = Request.objects.filter(status="OFFERING", data_mode=settings.DATA_MODE).values_list("pk", flat=True)
    ids = set(active) | set(pending_requests().values_list("request_id", flat=True))
    for request_id in sorted(ids):
        try:
            refresh(request_id)
            done += 1
        except Conflict:
            log.warning("추천 콜 정리 실패: 요청 %s", request_id)
    return done


def set_waiting(shipper, request_id, waiting):
    """기사 기다리기를 켜고 끈다. 배차가 확정됐거나 끝난 요청은 기다릴 기사가 없다."""
    with transaction.atomic():
        request = Request.objects.select_for_update().filter(pk=request_id, shipper=shipper).first()
        if request is None:
            raise failure("REQUEST_NOT_FOUND")
        if current_revision(request).dispatch_mode != "AUTO":
            raise failure("NOT_AUTO")
        if request.status not in ("OPEN", "OFFERING", "ON_HOLD"):
            raise failure("REQUEST_LOCKED")
        request.wait_for_driver = waiting
        request.save(update_fields=["wait_for_driver"])


def _has_new_driver(revision):
    """대기 목록에서 이미 읽은 차수로 사전 검사하고, 실제 발송은 최신 값을 다시 검사한다."""
    moment = now()
    if revision.selected_pickup_at <= moment:
        return False
    lookup = _lookup_revision(revision, moment, only_new=True)
    result, _ = rules._evaluate(
        request_payload(revision), revision.request.data_mode, "waiting", moment, lookup,
        score_version=REGION_VERSION,
    )
    return any(row["eligible"] for row in result["candidates"])


@transaction.atomic
def _publish_waiting(revision):
    """사전 검사 중 기다리기 해제·차수 변경·다른 작업자 발송이 있었으면 보내지 않는다."""
    request = (Request.objects.select_for_update(of=("self",)).select_related("shipper").filter(
        pk=revision.request_id, current_revision=revision.revision, wait_for_driver=True,
        status="ON_HOLD", data_mode=settings.DATA_MODE,
    ).first())
    if (request is None or revision.selected_pickup_at <= now()
            or pending_requests().filter(request=request).exists()):
        return False
    tries = MatchRun.objects.filter(request=request).count()
    result = find_drivers(request.pk, request.shipper, revision.revision, f"waiting-{tries}", only_new=True)
    return result["sent"] > 0 and not result["replayed"]


def search_waiting():
    """보류 중인 최신 차수만 한 번에 읽고 새 기사 여부를 사전 검사한 뒤 잠금에서 다시 확인한다."""
    sent = 0
    pending = pending_requests().filter(request_id=OuterRef("request_id"))
    rows = RequestRevision.objects.select_related("request", "origin_hub", "destination_hub").filter(
        request__wait_for_driver=True, request__status="ON_HOLD", request__data_mode=settings.DATA_MODE,
        revision=F("request__current_revision"), selected_pickup_at__gt=now(),
    ).filter(~Exists(pending)).order_by("request_id")
    for revision in rows:
        try:
            if _has_new_driver(revision) and _publish_waiting(revision):
                sent += 1
        except (Conflict, ContractError):
            log.warning("기다리는 요청의 기사 찾기 실패, 다음에 다시 시도: 요청 %s", revision.request_id)
    return sent


@translated
def _active(driver):
    with _rules_connection() as conn:
        cards = rules.active(conn, driver_id=driver.driver_id, lookup_for=lookup_for, demo_at=demo_clock())
    return [card["offer_id"] for card in cards]


def driver_offers(driver):
    """지금 응답할 수 있는 콜(점수순)과, 최근 10분 안에 마감된 콜. 공개 전에 마감된 콜은 뺀다."""
    active = _active(driver)
    moment = now()
    closed = (
        Offer.objects.filter(
            driver=driver,
            match_mode="INITIAL",
            response__in=["EXPIRED", "CANCELLED"],
            closed_at__gt=moment - CLOSED_NOTICE,
            closed_at__lte=moment,
            closed_at__gte=F("open_at"),
        )
        .order_by("-closed_at", "offer_id")
        .values_list("offer_id", flat=True)
    )
    ids = [*active, *closed]
    offers = {o.offer_id: o for o in Offer.objects.filter(pk__in=ids)}
    candidates = {
        c.run_id: c
        for c in MatchCandidate.objects.select_related("availability", "vehicle").filter(
            driver=driver, run_id__in=[o.run_id for o in offers.values()]
        )
    }
    revisions = {
        (r.request_id, r.revision): r
        for r in RequestRevision.objects.with_order().filter(
            request_id__in=[o.request_id for o in offers.values()]
        )
    }
    if settings.DRIVER_MODEL_ENABLED and settings.DATA_MODE == "DEMO":
        rankings = {key: candidates[offers[key].run_id].feature_snapshot.get("ranking") for key in active}
        ids = [*order_active_offers(active, rankings), *closed]
    rows = []
    for offer_id in ids:
        offer = offers[offer_id]
        offer.order, candidate = revisions[offer.request_id, offer.revision], candidates[offer.run_id]
        # 목록을 읽는 사이에 끝났으면 다음 조회에서 마감된 콜로 보낸다.
        if offer_id in active and offer.response != "PENDING":
            continue
        offer.fit = {
            "depart_at": offer.order.selected_pickup_at - timedelta(minutes=candidate.approach_min),
            "expected_unload_at": offer.order.expected_unload_at,
            "work_ends_at": candidate.availability.available_to,
            "remaining_min": candidate.remaining_min,
            "deadhead_km": candidate.deadhead_km,
            "capacity_kg": candidate.vehicle.capacity_kg,
        }
        rows.append(offer)
    return rows


@translated
def _respond(driver, offer_id, response):
    def locked_lookup(request_id):
        """일정을 읽기 전에 기사를 잠근다. 확인한 뒤 확정하기 전에 일정이 바뀌거나 지워지지 않는다."""
        lookup = lookup_for(request_id)

        def read(pickup, finish):
            Driver.objects.select_for_update(no_key=True).get(pk=driver.pk)
            # 직접 배차와 같은 순서로 잠근 뒤 제안 당시 차량의 최신 치수를 다시 읽는다.
            vehicle = Offer.objects.filter(pk=offer_id, driver=driver).values("vehicle_id")
            Vehicle.objects.select_for_update(no_key=True).get(pk__in=vehicle)
            return lookup(pickup, finish)

        return read

    with _rules_connection() as conn:
        return rules.respond(
            conn,
            driver_id=driver.driver_id,
            offer_id=offer_id,
            response=response,
            lookup_for=locked_lookup,
            demo_at=demo_clock(),
        )


def respond(driver, offer_id, response):
    """(배차 번호, 새로 확정했는지)를 돌려준다. 거절했으면 (None, False)이다.

    늦은 응답이면 만료나 마감을 먼저 저장해야 하므로, 트랜잭션을 마친 뒤에 오류를 낸다.
    """
    return outcome(_respond(driver, offer_id, response), response)


def outcome(result, response):
    code, assignment_id = result["result"], result["assignment_id"]
    if response == "ACCEPTED" and code in ("ACCEPTED", "ALREADY_ACCEPTED"):
        return assignment_id, code == "ACCEPTED"
    if response == "REJECTED" and code == "REJECTED":
        return None, False
    raise failure(code, **({"assignment_id": assignment_id} if assignment_id else {}))


def offering_summary(rows):
    """기사를 찾는 중인 요청마다 등급별 공개 현황. 기사 이름이나 점수는 넣지 않는다."""
    moment = now()
    wanted = {(r.request_id, r.revision) for r in rows}
    offers = list(
        Offer.objects.filter(request_id__in=[r.request_id for r in rows], match_mode="INITIAL").order_by("offered_at")
    )
    latest = {(o.request_id, o.revision): o.run_id for o in offers}  # 다시 찾은 요청은 마지막 발송만
    grades = {
        (run_id, driver_id): grade
        for run_id, driver_id, grade in MatchCandidate.objects.filter(run_id__in=latest.values()).values_list(
            "run_id", "driver_id", "grade"
        )
    }
    result = {}
    for key in wanted & latest.keys():
        sent = [o for o in offers if o.run_id == latest[key]]
        groups = []
        for grade in "ABC":
            opens = [o.open_at for o in sent if grades[o.run_id, o.driver_id] == grade]
            groups.append(
                {
                    "grade": grade,
                    "count": len(opens),
                    "opened": bool(opens) and min(opens) <= moment,
                    "open_at": min(opens, default=None),
                }
            )
        result[key[0]] = {
            "expires_at": sent[0].expires_at,
            "grades": groups,
            "pending_count": sum(o.response == "PENDING" for o in sent),
            "rejected_count": sum(o.response == "REJECTED" for o in sent),
        }
    return result


def hold_summary(row, shipper, fresh=True):
    """보류된 요청에서 다른 시각에 가능한 기사가 있는지. 확인하지 못했으면 개수가 None이다.

    모든 기사를 다시 평가하는 조회라, fresh가 아니면 같은 차수의 최근 결과를 HOLD_SECONDS 동안 다시 쓴다.
    """
    key = f"hold:{row.request_id}:{row.revision}"
    if not fresh and (kept := cache.get(key)):
        return kept
    found = _hold_summary(row, shipper)
    if found is None or found["available_slot_count"] is None:
        cache.delete(key)
    else:
        cache.set(key, found, HOLD_SECONDS)
    return found


def _hold_summary(row, shipper):
    paused_until = (pending_requests().filter(request_id=row.request_id, expires_at__gt=now())
                    .order_by("expires_at").values_list("expires_at", flat=True).first())
    try:
        preview = preview_slots(row.request_id, shipper)
    except Conflict as exc:
        if exc.payload["code"] == "STALE_REQUEST":
            return None  # 읽는 사이에 상태가 바뀌었다. 다음 조회에서 맞춰진다.
        return {"checked_at": now(), "available_slot_count": None, "reason_codes": [], "paused_until": paused_until}
    selected = preview["selected_pickup_at"]
    others = [s for s in preview["slots"] if s["pickup_at"] != selected and s["eligible_count"]]
    current = next((s for s in preview["slots"] if s["pickup_at"] == selected), None)
    return {
        "checked_at": preview["evaluated_at"],
        "available_slot_count": len(others),
        "reason_codes": current["reason_codes"] if current else [],
        "paused_until": paused_until,
    }


def due_for_refresh(row):
    """만료 시각이 지났는데 아직 닫히지 않은 콜이 있는지."""
    return Offer.objects.filter(request_id=row.request_id, response="PENDING", expires_at__lte=now()).exists()
