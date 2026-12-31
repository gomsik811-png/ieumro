"""인수 번호 확인. 기사 혼자서는 하차를 완료할 수 없게, 받는 사람이 알려 준 번호나 화주의 승인을 받는다.

번호는 기사에게 보내는 응답에 절대 넣지 않는다. 모든 처리는 요청 행을 먼저 잠가 차례로 한다.
"""

import secrets
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac

from . import places, trip_progress
from .errors import Conflict
from .models import (
    Assignment,
    DeliveryApproval,
    DeliveryCode,
    DeliveryConfirmation,
    DeliveryProof,
    DemoMessage,
    Request,
    RequestRevision,
)
from .services import change_status, db_now, new_id

CODE_VALID = timedelta(minutes=30)
RESEND_AFTER = timedelta(minutes=1)
MAX_SENDS = 5
MAX_FAILS = 5
VEHICLE = {"DRY": "일반", "COLD": "냉장"}


def _hash(code_id, code):
    # 번호가 여섯 자리뿐이라 서버의 비밀 키 없이는 DB 값에서 되짚을 수 없게 한다.
    return salted_hmac(code_id, code, algorithm="sha256").hexdigest()


def _lock(assignment, *, arrived=True):
    """요청을 잠근 뒤 도착 시각을 다시 읽는다."""
    request = Request.objects.select_for_update().get(pk=assignment.request_id)
    assignment.refresh_from_db(fields=["arrived_at"])
    if arrived and assignment.arrived_at is None:
        raise Conflict("NOT_ARRIVED", "하차지에 도착한 뒤 진행해 주세요.")
    return request


def _confirmed(assignment):
    return DeliveryConfirmation.objects.filter(assignment=assignment).exists()


def _open(assignment):
    if _confirmed(assignment):
        raise Conflict("ALREADY_CONFIRMED", "이미 인수 확인을 마쳤습니다.")


def _sent(assignment, phone):
    return DeliveryCode.objects.filter(assignment=assignment, sent_to_phone=phone)


def _can_send(request):
    # 실제 문자 발송은 아직 없다. 시연이 아니면 화주 승인으로만 마친다.
    return request.receiver_phone is not None and request.data_mode == settings.DATA_MODE == "DEMO"


def _send(assignment, request, now):
    """새 번호를 보낸다. 이전 번호는 DB가 무효로 바꾼다. 번호 원문은 보낸 메시지에만 남는다."""
    code_id, code = new_id("code"), f"{secrets.randbelow(1_000_000):06d}"
    DeliveryCode.objects.create(
        code_id=code_id,
        assignment=assignment,
        sent_to_phone=request.receiver_phone,
        code_hash=_hash(code_id, code),
        issued_at=now,
        expires_at=now + CODE_VALID,
    )
    order = RequestRevision.objects.select_related("origin_hub", "destination_hub").get(
        request=request, revision=assignment.request_revision
    )
    route = " → ".join(places.area(order, side) for side in places.SIDES)
    DemoMessage.objects.create(
        message_id=new_id("message"),
        request=request,
        to_phone=request.receiver_phone,
        body=(
            f"[이음로] {route} {VEHICLE[order.required_type]} {order.cargo_category} {order.weight_kg:,}kg이 도착했습니다.\n"
            f"화물을 확인한 뒤 기사에게 인수 번호 {code[:3]} {code[3:]}을 알려 주세요.\n"
            "문제가 있으면 번호를 알려 주지 말고 화주에게 연락해 주세요."
        ),
        sent_at=now,
    )


@transaction.atomic
def arrive(assignment):
    """하차지 도착. 받는 사람에게 번호를 보낸다. 다시 눌러도 새 번호를 보내지 않는다."""
    request = _lock(assignment, arrived=False)
    if assignment.arrived_at is not None:
        return
    if request.status != "IN_TRANSIT":
        raise Conflict("NOT_IN_TRANSIT", "운송 중일 때만 도착을 알릴 수 있습니다.")
    trip_progress.guard(assignment, "ARRIVE")
    started = assignment.events.filter(event_type="IN_TRANSIT").values_list("occurred_at", flat=True)
    now = max(db_now(), assignment.assigned_at, *started)
    Assignment.objects.filter(pk=assignment.pk).update(arrived_at=now)
    if _can_send(request):
        _send(assignment, request, now)


@transaction.atomic
def resend(assignment):
    request = _lock(assignment)
    _open(assignment)
    if request.receiver_phone is None:
        raise Conflict("NO_RECEIVER", "받는 사람의 연락처가 없습니다. 화주에게 입력을 요청하거나 사진으로 승인을 요청해 주세요.")
    if not _can_send(request):
        raise Conflict("SEND_UNAVAILABLE", "지금은 번호를 보낼 수 없습니다. 사진으로 승인을 요청해 주세요.")
    now, sent = db_now(), _sent(assignment, request.receiver_phone)
    if sent.count() >= MAX_SENDS:
        raise Conflict("RESEND_LIMIT", f"번호는 {MAX_SENDS}번까지 보낼 수 있습니다. 사진으로 승인을 요청해 주세요.", status=429)
    last = sent.order_by("-issued_at").first()
    if last and now < last.issued_at + RESEND_AFTER:
        raise Conflict("RESEND_TOO_SOON", "번호를 방금 보냈습니다. 1분 뒤 다시 보내 주세요.", status=429)
    _send(assignment, request, now)


def verify(assignment, code):
    """틀린 횟수는 오류로 답해도 남아야 하므로, 저장을 마친 뒤 예외를 낸다."""
    error = _verify(assignment, code)
    if error is not None:
        raise error


@transaction.atomic
def _verify(assignment, code):
    _lock(assignment)
    if _confirmed(assignment):
        return None  # 답을 받지 못해 다시 보낸 경우
    sent, now = DeliveryCode.objects.filter(assignment=assignment, voided_at=None).first(), db_now()
    if sent is None:
        return Conflict("NO_RECEIVER", "보낸 인수 번호가 없습니다. 사진으로 승인을 요청해 주세요.")
    if sent.failed_count >= MAX_FAILS:
        return Conflict("CODE_LOCKED", "번호를 여러 번 틀렸습니다. 새 번호를 보내 주세요.")
    if now >= sent.expires_at:
        return Conflict("CODE_EXPIRED", "인수 번호의 유효 시간이 지났습니다. 새 번호를 보내 주세요.")
    if not constant_time_compare(sent.code_hash, _hash(sent.code_id, code)):
        sent.failed_count += 1
        sent.save(update_fields=["failed_count"])
        left = MAX_FAILS - sent.failed_count
        message = "인수 번호가 맞지 않습니다." if left else "번호를 5번 틀려 잠겼습니다. 새 번호를 보내 주세요."
        return Conflict("CODE_MISMATCH", message, status=422, remaining_attempts=left)
    _confirm(assignment, method="CODE", code=sent)
    return None


def _confirm(assignment, **by):
    DeliveryConfirmation.objects.create(assignment=assignment, **by)
    change_status(assignment, "COMPLETED")


@transaction.atomic
def ask_shipper(assignment, reason):
    """번호를 받지 못했을 때 사진과 사유로 화주에게 승인을 요청한다."""
    _lock(assignment)
    _open(assignment)
    if DeliveryApproval.objects.filter(assignment=assignment, status="PENDING").exists():
        return
    if not DeliveryProof.objects.filter(assignment=assignment).exists():
        raise Conflict("PROOF_REQUIRED", "사진을 먼저 올려 주세요.")
    DeliveryApproval.objects.create(
        approval_id=new_id("approval"), assignment=assignment, reason=reason, requested_at=db_now()
    )


@transaction.atomic
def decide(assignment, status, reject_reason=None):
    """화주의 승인이나 반려. 같은 결정을 다시 보내면 성공으로 답한다."""
    _lock(assignment)
    row = DeliveryApproval.objects.filter(assignment=assignment).order_by("-requested_at", "-approval_id").first()
    if row is not None and row.status == status:
        return
    _open(assignment)
    if row is None or row.status != "PENDING":
        raise Conflict("NO_PENDING_EXCEPTION", "승인을 기다리는 요청이 없습니다.")
    now = db_now()
    row.status, row.reject_reason, row.decided_at = status, reject_reason, max(now, row.requested_at)
    row.save(update_fields=["status", "reject_reason", "decided_at"])
    if status == "APPROVED":
        _confirm(assignment, method="SHIPPER", approval=row)


@transaction.atomic
def set_receiver(shipper, request_id, name, phone):
    """받는 사람은 화주만 고친다. 도착한 뒤 바뀌면 DB가 이전 인수 번호를 무효로 하므로 새 번호를 보낸다."""
    request = Request.objects.select_for_update().filter(pk=request_id, shipper=shipper).first()
    if request is None:
        raise Conflict("REQUEST_NOT_FOUND", "요청을 찾을 수 없습니다.", status=404)
    if request.status in ("COMPLETED", "CANCELLED"):
        raise Conflict("REQUEST_LOCKED", "이미 끝난 요청입니다.")
    changed = (request.receiver_name, request.receiver_phone) != (name, phone)
    request.receiver_name, request.receiver_phone = name, phone
    request.save(update_fields=["receiver_name", "receiver_phone"])
    assignment = Assignment.objects.filter(request=request).exclude(arrived_at=None).first()
    if assignment is None or not changed:
        return
    if _can_send(request) and _sent(assignment, phone).count() < MAX_SENDS:
        _send(assignment, request, db_now())


def summary(assignment):
    """화면에 보여 줄 인수 상태. 번호는 넣지 않는다."""
    request, done = assignment.request, getattr(assignment, "delivery_confirmation", None)
    # 확인을 마치면 남은 번호와 답하지 않은 승인 요청은 보여 주지 않는다.
    code = next((c for c in assignment.delivery_codes.all() if c.voided_at is None and done is None), None)
    asked = [a for a in assignment.delivery_approvals.all() if a.status != "PENDING" or done is None]
    if code is not None:
        left = MAX_FAILS - code.failed_count
        code = {
            "status": "LOCKED" if left <= 0 else "EXPIRED" if timezone.now() >= code.expires_at else "SENT",
            "expires_at": code.expires_at,
            "remaining_attempts": left,
            "resend_at": code.issued_at + RESEND_AFTER,
        }
    return {
        "receiver_name": request.receiver_name,
        "receiver_phone": request.receiver_phone,
        "arrived_at": assignment.arrived_at,
        "code": code,
        "exception": max(asked, key=lambda a: a.requested_at, default=None),
        "confirmed_at": done and done.confirmed_at,
        "confirmed_by": done and done.method,
    }
