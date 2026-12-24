"""추가 비용의 등록과 승인·반려. 정산을 마친 배차와 이미 처리한 비용은 SQL 트리거도 막는다."""

import hashlib

from django.db import transaction

from .errors import Conflict
from .models import Assignment, Contract, FareItem
from .services import db_now, new_id


@transaction.atomic
def add(assignment, registered_by, submission_id=None, **data):
    """(비용, 새로 만들었는지)를 돌려준다. submission_id가 같으면 처음 올린 비용을 돌려준다."""
    # 비용과 정산은 배차를 먼저 잠가 차례로 처리한다.
    Assignment.objects.select_for_update().get(pk=assignment.pk)
    fare_item_id = new_id("fare")
    if submission_id:
        key = f"{assignment.pk}\n{submission_id}".encode()
        fare_item_id = f"fare-{hashlib.sha256(key).hexdigest()[:32]}"
        if done := FareItem.objects.filter(pk=fare_item_id).first():
            return done, False
    if not Contract.objects.filter(assignment=assignment, status="SIGNED").exists():
        raise Conflict("CONTRACT_NOT_SIGNED", "화주와 기사가 모두 서명한 뒤 추가 비용을 올릴 수 있습니다.")
    item = FareItem.objects.create(
        fare_item_id=fare_item_id, assignment=assignment, registered_by=registered_by, **data
    )
    return item, True


@transaction.atomic
def decide(shipper, fare_item_id, status, reject_reason=None):
    """승인하거나 반려한다. 같은 결정을 다시 보내면 처음 결과를 돌려준다."""
    found = FareItem.objects.filter(pk=fare_item_id, assignment__request__shipper=shipper)
    item = found.first()
    if item is None:
        raise Conflict("FARE_ITEM_NOT_FOUND", "추가 비용을 찾을 수 없습니다.", status=404)
    Assignment.objects.select_for_update().get(pk=item.assignment_id)
    item = found.get()
    if item.status == status:
        return item
    if item.status != "PENDING":
        raise Conflict("ALREADY_DECIDED", "이미 처리한 비용입니다.")
    item.status, item.reject_reason, item.decided_at = status, reject_reason, db_now()
    item.save(update_fields=["status", "reject_reason", "decided_at"])  # 승인하면 정산액은 트리거가 고친다
    return item
