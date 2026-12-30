"""받는 사람, 인수 번호, 화주 승인, 인수 확인의 저장 규칙(이슈 #72)."""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path
from threading import Barrier

import pytest
from django.db import DatabaseError, IntegrityError, connection, transaction

from dispatch.management.commands import seed_demo
from dispatch.models import Assignment, DeliveryApproval, DeliveryCode, DeliveryConfirmation, DemoMessage, Request
from dispatch.services import db_now

from .test_cargo_volume_db import execute
from .test_payments import delivered, move, signed  # noqa: F401

SQL = Path(seed_demo.__file__).resolve().parents[2] / "sql" / "0022_delivery_codes.sql"
HASH = "x" * 64


def refuse(match, action, *args, **kwargs):
    with pytest.raises(DatabaseError, match=match), transaction.atomic():
        action(*args, **kwargs)


def set_receiver(name="김받음", phone="010-1111-2222"):
    Request.objects.filter(pk="1041").update(receiver_name=name, receiver_phone=phone)


def arrive():
    Assignment.objects.update(arrived_at=db_now())


def issue(code_id, minutes=10):
    now = db_now()
    return DeliveryCode.objects.create(
        code_id=code_id,
        assignment=Assignment.objects.get(),
        code_hash=HASH,
        issued_at=now,
        expires_at=now + timedelta(minutes=minutes),
    )


def ask(approval_id):
    return DeliveryApproval.objects.create(
        approval_id=approval_id, assignment=Assignment.objects.get(), reason="받는 사람 부재"
    )


def decide(approval_id, status, reject_reason=None):
    DeliveryApproval.objects.filter(pk=approval_id).update(
        status=status, decided_at=db_now(), reject_reason=reject_reason
    )


def confirm(**by):
    method = "CODE" if "code_id" in by else "SHIPPER"
    return DeliveryConfirmation.objects.create(assignment=Assignment.objects.get(), method=method, **by)


@pytest.fixture
def moving(signed):  # noqa: F811
    d3, shipper, base = signed
    move(d3, base, "LOADED", "IN_TRANSIT")
    return d3, shipper, base


@pytest.fixture
def arrived(moving):
    set_receiver()
    arrive()
    return moving


def test_receiver_needs_both_name_and_phone(demo):
    for name, phone in (("김받음", None), (None, "010-1111-2222"), (" ", "010-1111-2222"), ("김받음", "")):
        refuse("requests_receiver_check", set_receiver, name, phone)
    set_receiver()
    set_receiver(None, None)


def test_code_is_issued_only_after_arrival_to_shippers_contact(moving):
    set_receiver()
    refuse("NOT_ARRIVED", issue, "c1")
    refuse("NOT_ARRIVED", ask, "p1")
    arrive()
    # 다른 연락처를 넣어도 화주가 적은 연락처로 바꾼다.
    code = issue("c1")
    DeliveryCode.objects.filter(pk="c1").update(failed_count=1)
    code.refresh_from_db()
    assert (code.sent_to_phone, code.failed_count) == ("010-1111-2222", 1)


def test_request_without_receiver_can_only_use_approval(moving):
    arrive()
    refuse("NO_RECEIVER", issue, "c1")
    ask("p1")
    refuse("NOT_APPROVED", confirm, approval_id="p1")
    decide("p1", "APPROVED")
    assert confirm(approval_id="p1").method == "SHIPPER"


def test_plain_number_is_not_stored(arrived):
    now = db_now()
    refuse(
        "code_hash",
        DeliveryCode.objects.create,
        code_id="c1", assignment=Assignment.objects.get(), code_hash="482913", expires_at=now + timedelta(minutes=5),
    )  # fmt: skip


def test_resend_voids_previous_code(arrived):
    issue("c1")
    issue("c2")
    assert list(DeliveryCode.objects.filter(voided_at=None).values_list("pk", flat=True)) == ["c2"]
    refuse("CODE_VOIDED", confirm, code_id="c1")
    refuse("CODE_IMMUTABLE", DeliveryCode.objects.filter(pk="c1").update, voided_at=None)
    assert confirm(code_id="c2").method == "CODE"


def test_changed_contact_voids_code_and_is_locked_after_confirmation(arrived):
    issue("c1")
    Request.objects.get(pk="1041").save()  # 연락처가 그대로면 번호도 그대로다.
    assert DeliveryCode.objects.get(pk="c1").voided_at is None
    set_receiver(phone="010-3333-4444")
    refuse("CODE_VOIDED", confirm, code_id="c1")
    issue("c2")
    assert DeliveryCode.objects.get(pk="c2").sent_to_phone == "010-3333-4444"
    confirm(code_id="c2")
    refuse("ALREADY_CONFIRMED", set_receiver, phone="010-5555-6666")
    refuse("ALREADY_CONFIRMED", issue, "c3")
    refuse("ALREADY_CONFIRMED", ask, "p1")


def test_locked_and_expired_codes_are_refused(arrived):
    issue("c1")
    codes = DeliveryCode.objects.filter(pk="c1")
    codes.update(failed_count=5)
    refuse("CODE_LOCKED", confirm, code_id="c1")
    refuse("CODE_IMMUTABLE", codes.update, failed_count=0)
    refuse("failed_count", codes.update, failed_count=6)
    refuse("CODE_IMMUTABLE", codes.update, expires_at=db_now() + timedelta(days=1))
    past = db_now() - timedelta(minutes=10)
    DeliveryCode.objects.create(
        code_id="c2", assignment=Assignment.objects.get(), code_hash=HASH,
        issued_at=past, expires_at=past + timedelta(minutes=5),
    )  # fmt: skip
    refuse("CODE_EXPIRED", confirm, code_id="c2")


def test_approval_can_be_asked_again_only_after_rejection(arrived):
    ask("p1")
    refuse("uq_live_delivery_approval", ask, "p2")
    refuse("delivery_approvals", decide, "p1", "REJECTED")  # 반려 사유 없음
    decide("p1", "REJECTED", "사진이 흐림")
    refuse("APPROVAL_IMMUTABLE", decide, "p1", "APPROVED")
    refuse("NOT_APPROVED", confirm, approval_id="p1")
    ask("p2")
    decide("p2", "APPROVED")
    confirm(approval_id="p2")


def test_records_cannot_be_changed_or_deleted(arrived):
    issue("c1")
    ask("p1")
    confirm(code_id="c1")
    refuse("CONFIRMATION_IMMUTABLE", execute, "UPDATE delivery_confirmations SET confirmed_at=now()")
    refuse("CONFIRMATION_IMMUTABLE", execute, "DELETE FROM delivery_confirmations")
    refuse("CODE_IMMUTABLE", execute, "DELETE FROM delivery_codes")
    refuse("APPROVAL_IMMUTABLE", execute, "DELETE FROM delivery_approvals")


def test_method_must_match_its_evidence(arrived):
    issue("c1")
    with pytest.raises(IntegrityError), transaction.atomic():
        DeliveryConfirmation.objects.create(assignment=Assignment.objects.get(), method="SHIPPER", code_id="c1")
    with pytest.raises(IntegrityError), transaction.atomic():
        DeliveryConfirmation.objects.create(assignment=Assignment.objects.get(), method="CODE")


def test_mock_message_is_stored_only_for_demo_requests(demo):
    Request.objects.filter(pk="1043").update(data_mode="REAL")
    send = DemoMessage.objects.create
    send(message_id="m1", request_id="1041", to_phone="010-1111-2222", body="인수 번호 482913")
    refuse("demo_messages", send, message_id="m2", request_id="1043", to_phone="010-1", body="x")
    refuse("demo_messages", send, message_id="m3", request_id="1043", to_phone="010-1", body="x", data_mode="REAL")
    # 실제 데이터가 남아 있으면 다음 시험이 시연 자료를 다시 넣지 못한다.
    Request.objects.filter(pk="1043").update(data_mode="DEMO")


def test_only_one_of_two_simultaneous_confirmations_is_stored(arrived):
    issue("c1")
    ready = Barrier(2)

    def run(_):
        try:
            ready.wait(5)
            confirm(code_id="c1")
            return "ok"
        except DatabaseError as error:
            return "ALREADY_CONFIRMED" if "ALREADY_CONFIRMED" in str(error) else str(error)
        finally:
            connection.close()

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(run, range(2))) == ["ALREADY_CONFIRMED", "ok"]


def test_unloading_is_not_blocked_yet_and_sql_can_run_again(delivered, scalar):  # noqa: F811
    """확인 없이 하차 완료를 막는 검사는 인수 번호 API와 함께 넣는다. 그 전에는 지금처럼 끝난다."""
    assert scalar("SELECT status FROM requests WHERE request_id='1041'") == "COMPLETED"
    execute(SQL.read_text(encoding="utf-8").replace("%", "%%"))  # %ROWTYPE을 인자 자리로 읽지 않게 한다.
    assert DeliveryConfirmation.objects.count() == 0
