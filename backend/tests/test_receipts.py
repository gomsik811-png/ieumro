"""인수 번호 확인: 받는 사람의 번호나 화주의 승인 없이는 기사가 하차를 완료하지 못한다."""

import json
import re
from concurrent.futures import ThreadPoolExecutor

import pytest
from django.db import connection

from dispatch.models import DeliveryCode, DemoMessage, TransportEvent

from .test_api import login_as, signup
from .test_dispatch import ACCEPT, new_request
from .test_fare_compare import SLOTS, URL, body
from .test_proofs import media, send  # noqa: F401
from .test_transport import move, sign

RECEIVER = {"receiver_name": "김인수", "receiver_phone": "01012345678"}
PHONE = "010-1234-5678"


def execute(sql):
    with connection.cursor() as cursor:
        cursor.execute(sql)


def latest_code():
    body = DemoMessage.objects.order_by("-sent_at").first().body
    return "".join(re.search(r"인수 번호 (\d{3}) (\d{3})", body).groups())


def wrong(code):
    return f"{(int(code) + 1) % 1_000_000:06d}"


def later(minutes=2):
    """보낸 지 시간이 지난 것처럼 옮긴다."""
    execute(
        "ALTER TABLE delivery_codes DISABLE TRIGGER delivery_code_guard;"
        f"UPDATE delivery_codes SET issued_at=issued_at-interval '{minutes} min', expires_at=expires_at-interval '{minutes} min';"
        "ALTER TABLE delivery_codes ENABLE TRIGGER delivery_code_guard"
    )


def result(response):
    return response.status_code, response.data.get("code")


@pytest.fixture
def riding(login):
    d3, shipper = login("d3"), login("shipper")
    assert shipper.put("/api/requests/1041/receiver/", RECEIVER).status_code == 200
    base = sign(d3, shipper, d3.post(ACCEPT).data["assignment_id"])
    move(d3, base, "LOADED", "IN_TRANSIT")
    return d3, shipper, base


@pytest.fixture
def arrived(riding):
    d3, shipper, base = riding
    response = d3.post(f"{base}/arrive/")
    assert response.status_code == 200, response.data
    return d3, shipper, base


def test_right_code_completes_the_delivery(arrived, scalar):
    d3, shipper, base = arrived
    receipt = d3.get(f"{base}/").data["receipt"]
    assert (receipt["receiver_name"], receipt["receiver_phone"]) == ("김인수", PHONE)
    assert (receipt["code"]["status"], receipt["code"]["remaining_attempts"], receipt["confirmed_at"]) == ("SENT", 5, None)
    body = {"code": latest_code()}
    done = d3.post(f"{base}/receipt-code/verify/", body)
    assert done.status_code == 200, done.data
    assert (done.data["status"], done.data["receipt"]["confirmed_by"], done.data["receipt"]["code"]) == ("COMPLETED", "CODE", None)
    # 답을 받지 못해 다시 보내도 성공이고 기록은 하나다.
    assert d3.post(f"{base}/receipt-code/verify/", body).status_code == 200
    assert TransportEvent.objects.filter(event_type="COMPLETED").count() == 1
    assert scalar("SELECT count(*) FROM settlements") == 1
    row = shipper.get("/api/requests/1041/").data
    assert (row["status"], row["assignment"]["receipt"]["confirmed_by"]) == ("COMPLETED", "CODE")


def test_code_never_reaches_the_driver(arrived):
    d3, shipper, base = arrived
    code = latest_code()
    seen = [d3.get(url) for url in (f"{base}/", "/api/assignments/", f"{base}/contract/", f"{base}/location/")]
    seen += [d3.post(f"{base}/arrive/"), d3.post(f"{base}/receipt-code/send/"), d3.post(f"{base}/receipt-code/verify/", {"code": wrong(code)})]
    for response in seen:
        text = json.dumps(response.data, default=str, ensure_ascii=False)
        assert code not in text and f"{code[:3]} {code[3:]}" not in text and "hash" not in text
    assert DeliveryCode.objects.get().code_hash != code
    messages = "/api/requests/1041/receiver-messages/"
    assert d3.get(messages).status_code == 403
    shown = shipper.get(messages).data
    assert len(shown) == 1 and f"{code[:3]} {code[3:]}" in shown[0]["body"] and shown[0]["receiver_phone"] == PHONE


def test_messages_are_for_the_demo_and_the_owner_only(arrived, settings):
    _, shipper, base = arrived
    signup("SHIPPER", "other")
    other, url = login_as("other"), "/api/requests/1041/receiver-messages/"
    assert result(other.get(url)) == (404, "REQUEST_NOT_FOUND")
    assert result(other.put("/api/requests/1041/receiver/", RECEIVER)) == (404, "REQUEST_NOT_FOUND")
    assert result(other.post(f"{base}/receipt-code/send/")) == (404, "ASSIGNMENT_NOT_FOUND")
    settings.DATA_MODE = "REAL"
    assert shipper.get(url).status_code == 404


def test_driver_cannot_complete_alone_after_arrival(arrived):
    d3, shipper, base = arrived
    assert result(d3.post(f"{base}/status/", {"status": "COMPLETED"})) == (409, "RECEIPT_REQUIRED")
    assert d3.put("/api/requests/1041/receiver/", RECEIVER).status_code == 403
    assert d3.post(f"{base}/receipt-exception/decide/", {"status": "APPROVED"}).status_code == 403
    assert shipper.post(f"{base}/receipt-code/verify/", {"code": latest_code()}).status_code == 403
    assert d3.get(f"{base}/").data["status"] == "IN_TRANSIT"


def test_five_wrong_codes_lock_until_a_new_one(arrived):
    d3, _, base = arrived
    url, old = f"{base}/receipt-code/verify/", latest_code()
    for left in (4, 3, 2, 1, 0):
        response = d3.post(url, {"code": wrong(old)})
        assert (*result(response), response.data["remaining_attempts"]) == (422, "CODE_MISMATCH", left)
    assert result(d3.post(url, {"code": old})) == (409, "CODE_LOCKED")  # 맞는 번호도 막는다
    assert d3.get(f"{base}/").data["receipt"]["code"]["status"] == "LOCKED"
    later()
    assert d3.post(f"{base}/receipt-code/send/").data["receipt"]["code"]["remaining_attempts"] == 5
    if old != latest_code():
        assert result(d3.post(url, {"code": old})) == (422, "CODE_MISMATCH")
    assert d3.post(url, {"code": latest_code()}).status_code == 200


def test_expired_code_is_refused(arrived):
    d3, _, base = arrived
    later(31)
    assert d3.get(f"{base}/").data["receipt"]["code"]["status"] == "EXPIRED"
    assert result(d3.post(f"{base}/receipt-code/verify/", {"code": latest_code()})) == (409, "CODE_EXPIRED")


def test_resend_waits_a_minute_and_stops_at_five(arrived):
    d3, shipper, base = arrived
    url = f"{base}/receipt-code/send/"
    assert result(d3.post(url)) == (429, "RESEND_TOO_SOON")
    for client in (d3, shipper, d3, shipper):
        later()
        assert client.post(url).status_code == 200
    later()
    assert result(d3.post(url)) == (429, "RESEND_LIMIT")
    assert DeliveryCode.objects.filter(voided_at=None).count() == 1


@pytest.mark.parametrize("code", ["", "12345", "1234567", "12345a", "１２３４５６", "123456\n1"])
def test_malformed_code_is_not_counted(arrived, code):
    d3, _, base = arrived
    assert result(d3.post(f"{base}/receipt-code/verify/", {"code": code})) == (400, "INVALID_INPUT")
    assert DeliveryCode.objects.get().failed_count == 0


def test_new_receiver_voids_the_old_code(arrived):
    d3, shipper, base = arrived
    old = latest_code()
    url = "/api/requests/1041/receiver/"
    shipper.put(url, RECEIVER | {"receiver_name": "이름만"})
    shipper.put(url, RECEIVER | {"receiver_name": "이름만"})
    assert DeliveryCode.objects.count() == 2  # 이름만 고쳐도 DB가 이전 번호를 무효로 한다. 그대로면 보내지 않는다
    changed = shipper.put(url, {"receiver_name": "박대신", "receiver_phone": "010-9999-0000"})
    assert changed.data["receiver_phone"] == "010-9999-0000"
    assert DemoMessage.objects.order_by("-sent_at").first().to_phone == "010-9999-0000"
    if old != latest_code():
        assert result(d3.post(f"{base}/receipt-code/verify/", {"code": old})) == (422, "CODE_MISMATCH")
    assert d3.post(f"{base}/receipt-code/verify/", {"code": latest_code()}).status_code == 200
    assert result(shipper.put(url, RECEIVER)) == (409, "REQUEST_LOCKED")


def test_shipper_approves_when_there_is_no_code(arrived):
    d3, shipper, base = arrived
    ask, decide = f"{base}/receipt-exception/", f"{base}/receipt-exception/decide/"
    reason = {"reason": "받는 사람이 전화를 받지 않습니다."}
    assert result(shipper.post(decide, {"status": "APPROVED"})) == (409, "NO_PENDING_EXCEPTION")
    assert result(d3.post(ask, reason)) == (409, "PROOF_REQUIRED")
    assert send(d3, f"{base}/proofs/").status_code == 201
    for _ in range(2):  # 두 번 눌러도 요청은 하나
        assert d3.post(ask, reason).data["receipt"]["exception"]["status"] == "PENDING"
    assert d3.get(f"{base}/").data["status"] == "IN_TRANSIT"
    assert result(shipper.post(decide, {"status": "REJECTED"})) == (400, "INVALID_INPUT")
    refused = shipper.post(decide, {"status": "REJECTED", "reject_reason": "다시 연락해 주세요."}).data
    assert (refused["status"], refused["receipt"]["exception"]["reject_reason"]) == ("IN_TRANSIT", "다시 연락해 주세요.")
    d3.post(ask, reason)
    for _ in range(2):
        done = shipper.post(decide, {"status": "APPROVED"})
        assert (done.status_code, done.data["status"], done.data["receipt"]["confirmed_by"]) == (200, "COMPLETED", "SHIPPER")
    assert result(d3.post(ask, reason)) == (409, "ALREADY_CONFIRMED")
    assert result(d3.post(f"{base}/receipt-code/send/")) == (409, "ALREADY_CONFIRMED")


def test_code_still_works_while_waiting_for_the_shipper(arrived):
    d3, shipper, base = arrived
    send(d3, f"{base}/proofs/")
    d3.post(f"{base}/receipt-exception/", {"reason": "연락 안 됨"})
    done = d3.post(f"{base}/receipt-code/verify/", {"code": latest_code()}).data
    assert (done["receipt"]["confirmed_by"], done["receipt"]["exception"]) == ("CODE", None)
    decide = f"{base}/receipt-exception/decide/"
    assert result(shipper.post(decide, {"status": "APPROVED"})) == (409, "ALREADY_CONFIRMED")


def test_without_a_receiver_only_the_shipper_can_finish(login):
    d3, shipper = login("d3"), login("shipper")
    base = sign(d3, shipper, d3.post(ACCEPT).data["assignment_id"])
    assert result(d3.post(f"{base}/arrive/")) == (409, "NOT_IN_TRANSIT")
    move(d3, base, "LOADED", "IN_TRANSIT")
    for path, body in (("receipt-code/send", {}), ("receipt-code/verify", {"code": "123456"}), ("receipt-exception", {"reason": "x"})):
        assert result(d3.post(f"{base}/{path}/", body)) == (409, "NOT_ARRIVED")
    assert result(send(d3, f"{base}/proofs/")) == (409, "NOT_ARRIVED")
    assert d3.post(f"{base}/arrive/").data["receipt"]["code"] is None
    assert result(d3.post(f"{base}/receipt-code/send/")) == (409, "NO_RECEIVER")
    assert result(d3.post(f"{base}/receipt-code/verify/", {"code": "123456"})) == (409, "NO_RECEIVER")
    # 화주가 뒤늦게 입력하면 바로 번호를 보낸다.
    shipper.put("/api/requests/1041/receiver/", RECEIVER)
    assert d3.post(f"{base}/receipt-code/verify/", {"code": latest_code()}).data["status"] == "COMPLETED"


def test_arriving_twice_sends_one_code(arrived):
    d3, _, base = arrived
    first = d3.get(f"{base}/").data["receipt"]
    assert d3.post(f"{base}/arrive/").data["receipt"] == first
    assert DeliveryCode.objects.count() == DemoMessage.objects.count() == 1


def test_guesses_at_the_same_time_are_all_counted(arrived, login):
    _, _, base = arrived
    clients, bad = [login("d3") for _ in range(8)], wrong(latest_code())

    def guess(client):
        try:
            return result(client.post(f"{base}/receipt-code/verify/", {"code": bad}))
        finally:
            connection.close()

    with ThreadPoolExecutor(8) as pool:
        answers = list(pool.map(guess, clients))
    assert sorted(answers) == sorted([(422, "CODE_MISMATCH")] * 5 + [(409, "CODE_LOCKED")] * 3)


@pytest.mark.parametrize("bad", [{"receiver_name": "김인수"}, {"receiver_phone": PHONE}, {**RECEIVER, "receiver_phone": "02-123-4567"}])
def test_receiver_needs_a_name_and_a_mobile(login, bad):
    shipper = login("shipper")
    assert result(shipper.put("/api/requests/1041/receiver/", bad)) == (400, "INVALID_INPUT")


def test_register_with_a_receiver(login, demo):
    shipper = login("shipper")
    made = new_request(shipper, demo, **RECEIVER)
    assert made.status_code == 201, made.data
    assert (made.data["receiver_name"], made.data["receiver_phone"]) == ("김인수", PHONE)
    assert result(new_request(shipper, demo, receiver_name="김인수")) == (400, "INVALID_INPUT")
    assert all("receiver_phone" not in call for call in login("d3").get("/api/calls/").data)


def test_previews_accept_the_receiver_the_form_sends(login, demo):
    """등록 화면은 후보 수 확인과 운임 비교에도 같은 입력을 보낸다."""
    shipper, form = login("shipper"), body(demo, **RECEIVER)
    slots = shipper.post(SLOTS, form["request"])
    assert slots.status_code == 200, slots.data
    compared = shipper.post(URL, form)
    assert compared.status_code == 200, compared.data
    assert PHONE not in str(slots.data) + str(compared.data)


@pytest.mark.parametrize("by", ["CODE", "SHIPPER"])
def test_clock_moved_back_after_arrival_does_not_block_completion(arrived, scalar, by):
    """도착을 누른 뒤 서버 시계가 뒤로 보정된 상황. 완료 시각이 도착 시각보다 빨라지면 DB가 저장을 막는다."""
    d3, shipper, base = arrived
    code = latest_code()
    execute("UPDATE assignments SET arrived_at=clock_timestamp()+interval '5 sec'")
    if by == "CODE":
        done = d3.post(f"{base}/receipt-code/verify/", {"code": code})
    else:
        send(d3, f"{base}/proofs/")
        d3.post(f"{base}/receipt-exception/", {"reason": "연락 안 됨"})
        done = shipper.post(f"{base}/receipt-exception/decide/", {"status": "APPROVED"})
    assert (done.status_code, done.data["status"]) == (200, "COMPLETED")
    assert scalar("SELECT completed_at>=arrived_at FROM assignments")


def test_driver_cannot_skip_the_arrival(riding):
    d3, _, base = riding
    assert result(d3.post(f"{base}/status/", {"status": "COMPLETED"})) == (409, "RECEIPT_REQUIRED")
    assert d3.get(f"{base}/").data["status"] == "IN_TRANSIT"
