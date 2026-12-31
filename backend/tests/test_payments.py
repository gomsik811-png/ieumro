"""정산과 모의 결제: 거절되면 정산을 끝내지 않고, 몇 번을 보내도 승인은 한 건만 남는다."""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier

import pytest
from django.db import DatabaseError, connection, transaction
from django.utils import timezone

from dispatch import mock_pg, payments

from .test_api import login_as, signup
from .test_dispatch import ACCEPT, confirm_receipt
from .test_matching import answer, at, cards, find

# 1041의 계약 운임 110,000원, 수수료 5%
FARE, FEE, TOTAL = 110_000, 5_500, 115_500


def execute(sql, *params):
    with connection.cursor() as cursor:
        cursor.execute(sql, params or None)


def add_cost(item_id, amount=20_000):
    execute(
        "INSERT INTO fare_items(fare_item_id,assignment_id,item_type,amount_krw,reason,registered_by)"
        " SELECT %s,assignment_id,'대기료',%s,'하차지에서 40분 대기','D3' FROM assignments",
        item_id, amount,
    )


def decide(item_id, status, reason=None):
    execute(
        "UPDATE fare_items SET status=%s,decided_at=clock_timestamp(),reject_reason=%s WHERE fare_item_id=%s",
        status, reason, item_id,
    )


def body(key="k1", card="APPROVE", total=TOTAL):
    return {"payment_key": key, "card": card, "total_krw": total}


def move(d3, base, *statuses):
    for status in statuses:
        if status == "COMPLETED":
            confirm_receipt(base)
        assert d3.post(f"{base}/status/", {"status": status}).status_code == 200


@pytest.fixture
def signed(login):
    d3, shipper = login("d3"), login("shipper")
    base = f"/api/assignments/{d3.post(ACCEPT).data['assignment_id']}"
    sha = {"content_sha256": d3.get(f"{base}/contract/").data["content_sha256"]}
    for client in (d3, shipper):
        assert client.post(f"{base}/contract/sign/", sha).status_code == 200
    return d3, shipper, base


@pytest.fixture
def delivered(signed):
    d3, shipper, base = signed
    move(d3, base, "LOADED", "IN_TRANSIT", "COMPLETED")
    return d3, shipper, base


def test_estimate_before_unloading_then_settlement(signed, scalar):
    d3, shipper, base = signed
    move(d3, base, "LOADED")
    add_cost("fi-1")
    add_cost("fi-2", 7_000)
    decide("fi-1", "APPROVED")
    decide("fi-2", "REJECTED", "증빙 없음")
    before = shipper.get(f"{base}/settlement/").data
    assert (before["status"], before["settlement_krw"], before["shipper"]["payments"]) == (None, 130_000, [])
    response = shipper.post(f"{base}/payments/", body(total=136_500))
    assert (response.status_code, response.data["code"]) == (409, "NOT_COMPLETED")

    move(d3, base, "IN_TRANSIT", "COMPLETED", "COMPLETED")  # 두 번 눌러도 정산은 하나
    after = shipper.get(f"{base}/settlement/").data
    assert (after["status"], after["contract_fare_krw"], after["approved_extra_krw"], after["settlement_krw"]) == (
        "PENDING", FARE, 20_000, 130_000)
    assert (after["shipper"]["fee_rate"], after["shipper"]["fee_krw"], after["shipper"]["total_krw"]) == (
        0.05, 6_500, 136_500)
    assert [(i["status"], i["reject_reason"]) for i in after["fare_items"]] == [
        ("APPROVED", None), ("REJECTED", "증빙 없음")]
    assert scalar("SELECT count(*) FROM settlements") == 1


def test_cost_api_and_payment_api_work_together(delivered):
    """기사가 비용을 올리고 화주가 승인한 뒤 결제한다. 화면이 부르는 주소만 쓴다."""
    d3, shipper, base = delivered
    cost = {"item_type": "대기료", "amount_krw": 20_000, "reason": "하차지에서 40분 대기"}
    item = d3.post(f"{base}/fare-items/", cost).data
    assert shipper.get(f"{base}/settlement/").data["fare_items"] == [item]
    assert shipper.post(f"{base}/payments/", body()).data["code"] == "FARE_ITEM_PENDING"
    decided = shipper.post(f"/api/fare-items/{item['fare_item_id']}/decide/", {"status": "APPROVED"})
    assert decided.status_code == 200
    assert shipper.post(f"{base}/payments/", body()).data["code"] == "AMOUNT_CHANGED"

    waiting = body("k2", "NO_RESPONSE", total=136_500)
    assert shipper.post(f"{base}/payments/", waiting).status_code == 202
    blocked = d3.post(f"{base}/fare-items/", cost)
    assert (blocked.status_code, blocked.data["code"]) == (409, "PAYMENT_IN_PROGRESS")
    assert shipper.post(f"{base}/payments/", waiting).data["status"] == "APPROVED"
    closed = d3.post(f"{base}/fare-items/", cost)
    assert (closed.status_code, closed.data["code"]) == (409, "SETTLED")
    bill = d3.get(f"{base}/settlement/").data
    assert (bill["status"], bill["settlement_krw"], len(bill["fare_items"])) == ("COMPLETED", 130_000, 1)


def test_1042_settles_332000(login, demo):
    """기획서 시나리오 4: 재매칭 → 계약 → 하차 → 대기료 승인 → 정산 332,000원 → 결제."""
    shipper, a = login("shipper"), login("a")
    find(shipper, pickup_at=at(demo, 10, 30).isoformat())
    base = f"/api/assignments/{answer(a, cards(a)[0]).data['assignment_id']}"
    sha = {"content_sha256": a.get(f"{base}/contract/").data["content_sha256"]}
    for client in (a, shipper):
        client.post(f"{base}/contract/sign/", sha)
    move(a, base, "LOADED", "IN_TRANSIT", "COMPLETED")
    add_cost("fi-1")
    decide("fi-1", "APPROVED")
    bill = shipper.get(f"{base}/settlement/").data
    assert (bill["settlement_krw"], bill["shipper"]["fee_krw"], bill["shipper"]["total_krw"]) == (332_000, 16_600, 348_600)
    assert shipper.post(f"{base}/payments/", body(total=348_600)).data["status"] == "APPROVED"
    assert a.get(f"{base}/settlement/").data["status"] == "COMPLETED"


def test_declined_then_paid_leaves_two_records_and_one_settlement(delivered, scalar):
    d3, shipper, base = delivered
    declined = shipper.post(f"{base}/payments/", body("k1", "DECLINE"))
    assert (declined.status_code, declined.data["status"]) == (201, "DECLINED")
    assert declined.data["failure_reason"] and declined.data["mock_transaction_id"]
    assert shipper.get(f"{base}/settlement/").data["status"] == "PENDING"

    # 거절된 번호로 다시 보내면 처음 결과가 온다. 카드를 바꿔 보내도 새로 결제되지 않는다.
    again = shipper.post(f"{base}/payments/", body("k1", "APPROVE"))
    assert (again.status_code, again.data) == (200, declined.data)

    paid = shipper.post(f"{base}/payments/", body("k2"))
    assert (paid.status_code, paid.data["status"], paid.data["total_krw"]) == (201, "APPROVED", TOTAL)
    done = shipper.get(f"{base}/settlement/").data
    assert (done["status"], done["settlement_krw"]) == ("COMPLETED", FARE)
    assert done["settled_at"] is not None
    assert [p["status"] for p in done["shipper"]["payments"]] == ["DECLINED", "APPROVED"]

    late = shipper.post(f"{base}/payments/", body("k3"))
    assert (late.status_code, late.data["code"]) == (409, "SETTLED")
    assert scalar("SELECT count(*) FROM payments") == 2


def test_no_response_is_not_a_failure(delivered, scalar):
    d3, shipper, base = delivered
    waiting = shipper.post(f"{base}/payments/", body(card="NO_RESPONSE"))
    assert (waiting.status_code, waiting.data["status"]) == (202, "REQUESTED")
    other = shipper.post(f"{base}/payments/", body("k2"))
    assert (other.status_code, other.data["code"]) == (409, "PAYMENT_IN_PROGRESS")

    # 새로 고친 화면도 결제 번호를 받아 이어서 확인할 수 있다.
    bill = shipper.get(f"{base}/settlement/").data
    key = bill["shipper"]["payments"][0]["payment_key"]
    assert (bill["status"], key) == ("PENDING", "k1")
    checked = shipper.post(f"{base}/payments/", body(key, "NO_RESPONSE"))
    assert (checked.status_code, checked.data["status"]) == (200, "APPROVED")
    assert checked.data["payment_id"] == waiting.data["payment_id"]
    assert shipper.get(f"{base}/settlement/").data["status"] == "COMPLETED"
    assert scalar("SELECT count(*) FROM payments") == 1


def test_crash_while_waiting_keeps_the_request(delivered, monkeypatch):
    d3, shipper, base = delivered

    def crash(*args):
        raise RuntimeError("서버 중단")

    with monkeypatch.context() as patch:
        patch.setattr(mock_pg, "charge", crash)
        with pytest.raises(RuntimeError):
            shipper.post(f"{base}/payments/", body())
    assert shipper.get(f"{base}/settlement/").data["shipper"]["payments"][0]["status"] == "REQUESTED"
    assert shipper.post(f"{base}/payments/", body()).data["status"] == "APPROVED"


def test_clock_moving_back_does_not_lose_the_result(delivered, monkeypatch):
    d3, shipper, base = delivered
    monkeypatch.setattr(payments, "db_now", lambda: timezone.now() - timedelta(seconds=30))
    assert shipper.post(f"{base}/payments/", body()).data["status"] == "APPROVED"


def test_costs_cannot_change_while_waiting(delivered):
    d3, shipper, base = delivered
    add_cost("fi-0")
    pending = shipper.post(f"{base}/payments/", body())
    assert (pending.status_code, pending.data["code"]) == (409, "FARE_ITEM_PENDING")
    decide("fi-0", "APPROVED")
    # 화면이 보고 있던 금액이 옛 금액이면 접수하지 않는다.
    stale = shipper.post(f"{base}/payments/", body())
    assert (stale.status_code, stale.data["code"]) == (409, "AMOUNT_CHANGED")
    assert shipper.get(f"{base}/settlement/").data["shipper"]["payments"] == []

    assert shipper.post(f"{base}/payments/", body(card="NO_RESPONSE", total=136_500)).status_code == 202
    with pytest.raises(DatabaseError, match="PAYMENT_IN_PROGRESS"), transaction.atomic():
        add_cost("fi-1")
    assert shipper.post(f"{base}/payments/", body(total=136_500)).data["status"] == "APPROVED"
    with pytest.raises(DatabaseError, match="SETTLED"), transaction.atomic():
        add_cost("fi-2")


def test_cost_can_be_added_after_decline(delivered):
    d3, shipper, base = delivered
    shipper.post(f"{base}/payments/", body(card="DECLINE"))
    add_cost("fi-1")
    decide("fi-1", "APPROVED")
    assert shipper.get(f"{base}/settlement/").data["shipper"]["total_krw"] == 136_500
    assert shipper.post(f"{base}/payments/", body("k2", total=136_500)).data["status"] == "APPROVED"


def test_paid_amount_survives_fee_rate_change(delivered, settings):
    d3, shipper, base = delivered
    shipper.post(f"{base}/payments/", body())
    settings.PLATFORM_FEE_RATE *= 2
    bill = shipper.get(f"{base}/settlement/").data["shipper"]
    assert (bill["fee_rate"], bill["fee_krw"], bill["total_krw"]) == (0.05, FEE, TOTAL)


def test_who_can_see_and_pay(delivered, login):
    d3, shipper, base = delivered
    seen = d3.get(f"{base}/settlement/").data
    assert (seen["settlement_krw"], seen["shipper"]) == (FARE, None)
    assert d3.post(f"{base}/payments/", body()).status_code == 403
    signup("SHIPPER", "other")
    other = login_as("other")
    assert other.post(f"{base}/payments/", body()).status_code == 404
    for client in (other, login("d1")):
        assert client.get(f"{base}/settlement/").status_code == 404
    bad = shipper.post(f"{base}/payments/", {**body(), "card": "4111"})
    assert (bad.status_code, list(bad.data["fields"])) == (400, ["card"])


def at_once(calls):
    barrier = Barrier(len(calls))

    def run(call):
        try:
            barrier.wait(timeout=10)
            return call()
        finally:
            connection.close()

    with ThreadPoolExecutor(len(calls)) as pool:
        return list(pool.map(run, calls))


@pytest.mark.parametrize("keys", [("same", "same"), ("one", "two")])
@pytest.mark.parametrize("attempt", range(3))
def test_paying_twice_at_once_charges_once(delivered, login, scalar, keys, attempt):
    d3, shipper, base = delivered
    pairs = zip((shipper, login("shipper")), keys)
    results = at_once([lambda c=c, k=k: c.post(f"{base}/payments/", body(k)) for c, k in pairs])
    codes = sorted(r.status_code for r in results)
    if keys[0] == keys[1]:
        assert codes == [200, 201]
        assert results[0].data["payment_id"] == results[1].data["payment_id"]
    else:
        assert codes == [201, 409]
        assert next(r for r in results if r.status_code == 409).data["code"] in ("PAYMENT_IN_PROGRESS", "SETTLED")
    assert scalar("SELECT count(*) FROM payments") == 1
    assert scalar("SELECT count(*) FROM settlements WHERE status='COMPLETED'") == 1


@pytest.mark.parametrize("attempt", range(3))
def test_cost_and_payment_at_once_never_mix(delivered, scalar, attempt):
    d3, shipper, base = delivered

    def cost():
        try:
            add_cost("fi-1")
            return "ADDED"
        except DatabaseError as exc:
            return str(exc).split()[0]

    added, paid = at_once([cost, lambda: shipper.post(f"{base}/payments/", body())])
    if added == "ADDED":
        assert (paid.status_code, paid.data["code"]) == (409, "FARE_ITEM_PENDING")
    else:
        assert added in ("PAYMENT_IN_PROGRESS", "SETTLED")
        assert paid.data["status"] == "APPROVED"


@pytest.mark.parametrize(
    ("sql", "code"),
    [
        ("DELETE FROM payments", "PAYMENT_IMMUTABLE"),
        ("UPDATE payments SET status='DECLINED',failure_reason='x'", "PAYMENT_IMMUTABLE"),
        ("UPDATE payments SET total_krw=1", "PAYMENT_IMMUTABLE"),
    ],
)
def test_finished_payment_cannot_be_changed(delivered, sql, code):
    d3, shipper, base = delivered
    shipper.post(f"{base}/payments/", body())
    with pytest.raises(DatabaseError, match=code), transaction.atomic():
        execute(sql)


def test_migration_adds_settlement_to_finished_assignment(delivered, scalar):
    """0008보다 먼저 하차를 마친 배차도 결제할 수 있어야 한다. 두 번 적용해도 같다."""
    from importlib import import_module

    sql = import_module("dispatch.migrations.0008_payments").SQL.read_text(encoding="utf-8")
    d3, shipper, base = delivered
    execute("DELETE FROM settlements")
    execute(sql)
    execute(sql)
    assert scalar("SELECT amount_krw FROM settlements") == FARE
    assert shipper.post(f"{base}/payments/", body()).data["status"] == "APPROVED"


def test_request_list_says_what_is_left_to_settle(signed):
    d3, shipper, base = signed

    def summary():
        row = next(r for r in shipper.get("/api/requests/").data if r["request_id"] == "1041")
        assert shipper.get("/api/requests/1041/").data["settlement"] == row["settlement"]
        return row["settlement"] and tuple(row["settlement"].values())

    add_cost("fi-1")
    add_cost("fi-2", 7_000)
    assert summary() is None  # 하차 전에는 비용이 있어도 null
    move(d3, base, "LOADED", "IN_TRANSIT", "COMPLETED")
    assert summary() == ("PENDING", 2, None)
    decide("fi-1", "REJECTED", "증빙 없음")
    decide("fi-2", "REJECTED", "증빙 없음")
    assert summary() == ("PENDING", 0, None)
    shipper.post(f"{base}/payments/", body("k1", "DECLINE"))
    assert summary() == ("PENDING", 0, "DECLINED")
    shipper.post(f"{base}/payments/", body("k2", "NO_RESPONSE"))
    assert summary() == ("PENDING", 0, "REQUESTED")


def test_request_list_shows_finished_settlement(delivered):
    _, shipper, base = delivered
    assert shipper.post(f"{base}/payments/", body()).status_code == 201
    rows = {r["request_id"]: r["settlement"] for r in shipper.get("/api/requests/").data}
    assert dict(rows["1041"]) == {"status": "COMPLETED", "pending_fare_item_count": 0, "last_payment_status": "APPROVED"}
    assert rows["1042"] is None


def set_mode(mode):
    """요청부터 배차까지 모두 REAL로 만드는 대신, 정산 한 건만 바꾼다."""
    execute("ALTER TABLE settlements DISABLE TRIGGER settlement_check")
    execute("UPDATE settlements SET data_mode=%s", mode)
    execute("ALTER TABLE settlements ENABLE TRIGGER settlement_check")


def test_database_refuses_mock_payment_of_real_settlement(delivered, scalar):
    """서버의 PAYMENT_UNAVAILABLE 검사를 거치지 않아도 DB가 막는다."""
    set_mode("REAL")
    try:
        with pytest.raises(DatabaseError, match="payments_mock_demo_only"), transaction.atomic():
            execute(
                "INSERT INTO payments(payment_id,settlement_id,payment_key,method,settlement_krw,fee_rate,fee_krw,total_krw,data_mode)"
                " SELECT 'p1',settlement_id,'k1','APPROVE',amount_krw,0.05,%s,%s,'REAL' FROM settlements",
                FEE, TOTAL,
            )
        assert scalar("SELECT count(*) FROM payments") == 0
        assert scalar("SELECT status FROM settlements") == "PENDING"
    finally:
        set_mode("DEMO")


def test_old_real_payment_does_not_stop_migration_but_cannot_be_approved(delivered, scalar):
    """0028 전에 접수된 실제 거래의 결제가 있어도 이관은 되고, 그 결제는 승인으로 바꿀 수 없다."""
    from importlib import import_module

    sql = import_module("dispatch.migrations.0028_mock_payment_demo_only").SQL.read_text(encoding="utf-8")
    execute("ALTER TABLE payments DROP CONSTRAINT payments_mock_demo_only")
    set_mode("REAL")
    try:
        execute(
            "INSERT INTO payments(payment_id,settlement_id,payment_key,method,settlement_krw,fee_rate,fee_krw,total_krw,data_mode)"
            " SELECT 'p1',settlement_id,'k1','APPROVE',amount_krw,0.05,%s,%s,'REAL' FROM settlements",
            FEE, TOTAL,
        )
        execute(sql)
        execute(sql)
        with pytest.raises(DatabaseError, match="payments_mock_demo_only"), transaction.atomic():
            execute("UPDATE payments SET status='APPROVED',transaction_id='t',responded_at=clock_timestamp()")
        assert scalar("SELECT status FROM settlements") == "PENDING"
    finally:
        execute(sql)
        execute("TRUNCATE payments")
        set_mode("DEMO")
