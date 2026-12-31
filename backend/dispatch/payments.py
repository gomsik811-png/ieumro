"""정산 조회와 모의 결제. 결제 가능 여부와 정산 완료는 SQL 트리거가 마지막으로 지킨다."""

from decimal import ROUND_HALF_UP, Decimal

from django.conf import settings
from django.db import transaction
from django.db.models import Count, F, OuterRef, Q, Subquery

from . import mock_pg
from .errors import Conflict
from .models import Assignment, Contract, FareItem, Payment, Settlement
from .services import db_now, new_id


def fee_of(settlement_krw):
    return int((settlement_krw * settings.PLATFORM_FEE_RATE).quantize(Decimal(1), ROUND_HALF_UP))


@transaction.atomic
def summary(assignment, role):
    """화면의 정산 정보. 결제가 끼어들어도 금액과 결제 기록이 어긋나지 않게 배차를 잠그고 읽는다."""
    Assignment.objects.select_for_update().get(pk=assignment.pk)
    settlement = Settlement.objects.filter(assignment=assignment).first()
    fare = Contract.objects.exclude(status="SUPERSEDED").get(assignment=assignment).contract_fare_krw
    items = list(FareItem.objects.filter(assignment=assignment).order_by("created_at", "fare_item_id"))
    extra = sum(i.amount_krw for i in items if i.status == "APPROVED")
    total = settlement.amount_krw if settlement else fare + extra
    return {
        "status": settlement and settlement.status,
        "contract_fare_krw": fare,
        "approved_extra_krw": extra,
        "settlement_krw": total,
        "settled_at": settlement and settlement.settled_at,
        "fare_items": items,
        "shipper": _bill(settlement, total) if role == "SHIPPER" else None,
    }


def request_summary(request_ids):
    """요청 목록에 붙일 정산 상태. 화면이 화주가 할 일을 고르는 재료이며 금액은 넣지 않는다."""
    last = Payment.objects.filter(settlement=OuterRef("pk")).order_by("-requested_at", "-payment_id")
    rows = Settlement.objects.filter(assignment__request_id__in=request_ids).annotate(
        request_id=F("assignment__request_id"),
        pending_fare_item_count=Count("assignment__fare_items", filter=Q(assignment__fare_items__status="PENDING")),
        last_payment_status=Subquery(last.values("status")[:1]),
    )
    return {row.request_id: row for row in rows}


def _bill(settlement, settlement_krw):
    rows = list(settlement.payments.order_by("requested_at", "payment_id")) if settlement else []
    # 접수했거나 승인된 결제가 있으면 그때의 요율과 금액을 보여 준다.
    live = next((p for p in rows if p.status != "DECLINED"), None)
    if live:
        rate, fee, total = live.fee_rate, live.fee_krw, live.total_krw
    else:
        rate, fee = settings.PLATFORM_FEE_RATE, fee_of(settlement_krw)
        total = settlement_krw + fee
    return {"fee_rate": rate, "fee_krw": fee, "total_krw": total, "payments": rows}


def pay(assignment, payment_key, total_krw, card):
    """(결제, 새로 접수했는지)를 돌려준다.

    접수를 먼저 확정하고 PG를 부른다. PG의 답을 못 받거나 서버가 멈춰도 REQUESTED 기록이 남아
    같은 결제 번호로 결과를 확인할 수 있다. PG를 기다리는 동안 DB를 잠그지 않는다.
    """
    if assignment.request.data_mode != "DEMO":
        # 모의 결제의 승인으로 실제 정산이 끝나면 안 된다.
        raise Conflict("PAYMENT_UNAVAILABLE", "실제 결제는 아직 연결되지 않았습니다.", status=503)
    payment, created = _request(assignment, payment_key, total_krw, card)
    if payment.status != "REQUESTED":
        return payment, created
    ask = mock_pg.charge if created else mock_pg.lookup
    try:
        result = ask(payment.payment_id, payment.total_krw, payment.method)
    except mock_pg.NoResponse:
        return payment, created
    return _finish(assignment, payment, result), created


@transaction.atomic
def _request(assignment, payment_key, total_krw, card):
    # 추가 비용 등록·승인도 이 행을 잠그므로 접수한 뒤에는 금액이 바뀌지 않는다.
    Assignment.objects.select_for_update().get(pk=assignment.pk)
    settlement = Settlement.objects.filter(assignment=assignment).first()
    if settlement is None:
        raise Conflict("NOT_COMPLETED", "하차를 완료한 뒤 결제할 수 있습니다.")
    if done := settlement.payments.filter(payment_key=payment_key).first():
        return done, False
    fee = fee_of(settlement.amount_krw)
    # 정산 완료, 진행 중인 결제, 대기 비용은 금액보다 먼저 알려야 하므로 SQL 트리거가 검사하게 둔다.
    payment = Payment.objects.create(
        payment_id=new_id("pay"),
        settlement=settlement,
        payment_key=payment_key,
        method=card,
        settlement_krw=settlement.amount_krw,
        fee_rate=settings.PLATFORM_FEE_RATE,
        fee_krw=fee,
        total_krw=settlement.amount_krw + fee,
        data_mode=settlement.data_mode,
    )
    if payment.total_krw != total_krw:
        raise Conflict("AMOUNT_CHANGED", "금액이 바뀌었습니다. 다시 확인해 주세요.")  # 접수도 함께 되돌린다
    return payment, True


@transaction.atomic
def _finish(assignment, payment, result):
    Assignment.objects.select_for_update().get(pk=assignment.pk)
    payment = Payment.objects.select_for_update().get(pk=payment.pk)
    if payment.status == "REQUESTED":  # 같은 번호를 동시에 확인했으면 먼저 저장한 결과를 쓴다
        payment.status = "APPROVED" if result.approved else "DECLINED"
        payment.transaction_id = result.transaction_id
        payment.failure_reason = result.failure_reason
        # 서버 시계가 뒤로 보정돼도 접수와 정산 생성보다 앞선 시각을 남기지 않는다.
        payment.responded_at = max(db_now(), payment.requested_at, payment.settlement.created_at)
        payment.save(update_fields=["status", "transaction_id", "failure_reason", "responded_at"])
    return payment
