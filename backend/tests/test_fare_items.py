"""추가 비용: 서명한 배차의 기사가 올리고 그 화주만 처리하며, 승인한 비용만 정산액에 들어간다."""

import pytest
from django.db import connection

from dispatch.models import FareItem

from .test_api import login_as, signup
from .test_dispatch import ACCEPT, confirm_receipt, race

COST = {"item_type": "대기료", "amount_krw": 20000, "reason": "하차지에서 40분 대기"}


@pytest.fixture
def accepted(login):
    d3, shipper = login("d3"), login("shipper")
    return d3, shipper, f"/api/assignments/{d3.post(ACCEPT).data['assignment_id']}"


@pytest.fixture
def signed(accepted):
    d3, shipper, base = accepted
    sha = {"content_sha256": d3.get(f"{base}/contract/").data["content_sha256"]}
    for client in (d3, shipper):
        client.post(f"{base}/contract/sign/", sha)
    return accepted


def add(driver, base, **extra):
    return driver.post(f"{base}/fare-items/", {**COST, **extra})


def decide(client, item, status, **extra):
    return client.post(f"/api/fare-items/{item['fare_item_id']}/decide/", {"status": status, **extra})


def complete(driver, base):
    """하차까지 마치고 정산을 만든다. 하차할 때 정산이 자동으로 생기면 그 정산을 쓴다."""
    for status in ("LOADED", "IN_TRANSIT", "COMPLETED"):
        if status == "COMPLETED":
            confirm_receipt(base)
        assert driver.post(f"{base}/status/", {"status": status}).status_code == 200
    with connection.cursor() as cursor:
        cursor.execute(
            "INSERT INTO settlements(settlement_id,assignment_id,data_mode) VALUES ('test-s',%s,'DEMO')"
            " ON CONFLICT (assignment_id) DO NOTHING",
            [base.split("/")[-1]],
        )


def test_only_approved_cost_is_added_to_settlement(signed, scalar):
    d3, shipper, base = signed
    first = add(d3, base)
    assert first.status_code == 201, first.data
    assert first.data == {**COST, "fare_item_id": first.data["fare_item_id"], "status": "PENDING", "reject_reason": None}
    # 하차 전에 승인한 비용은 정산을 만들 때, 하차 뒤에 승인한 비용은 승인할 때 더한다.
    assert decide(shipper, first.data, "APPROVED").data["status"] == "APPROVED"
    second, third = add(d3, base, amount_krw=5000).data, add(d3, base, amount_krw=700).data
    complete(d3, base)
    assert scalar("SELECT amount_krw FROM settlements") == 130000
    assert decide(shipper, second, "APPROVED").status_code == 200
    rejected = decide(shipper, third, "REJECTED", reject_reason="영수증이 없습니다")
    assert (rejected.data["status"], rejected.data["reject_reason"]) == ("REJECTED", "영수증이 없습니다")
    assert scalar("SELECT amount_krw FROM settlements") == 135000


def test_cost_needs_both_signatures(accepted):
    d3, shipper, base = accepted
    assert add(d3, base).data["code"] == "CONTRACT_NOT_SIGNED"
    sha = {"content_sha256": d3.get(f"{base}/contract/").data["content_sha256"]}
    d3.post(f"{base}/contract/sign/", sha)
    assert (add(d3, base).status_code, FareItem.objects.count()) == (409, 0)
    shipper.post(f"{base}/contract/sign/", sha)
    assert add(d3, base).status_code == 201


@pytest.mark.parametrize(
    ("extra", "field"),
    [({"amount_krw": 0}, "amount_krw"), ({"amount_krw": 10**12}, "amount_krw"), ({"amount_krw": 1.5}, "amount_krw"),
     ({"reason": "  "}, "reason"), ({"item_type": ""}, "item_type"), ({"item_type": "가" * 51}, "item_type")],
)  # fmt: skip
def test_wrong_cost_is_refused(signed, extra, field):
    d3, _, base = signed
    response = add(d3, base, **extra)
    assert (response.status_code, set(response.data["fields"])) == (400, {field})
    assert FareItem.objects.count() == 0


def test_same_submission_is_saved_once(signed):
    d3, _, base = signed
    first = add(d3, base, submission_id="one")
    again = add(d3, base, submission_id="one", amount_krw=99)
    assert (first.status_code, again.status_code) == (201, 200)
    assert again.data == first.data
    assert add(d3, base, submission_id="two").status_code == 201
    assert FareItem.objects.count() == 2


def test_decision_can_be_repeated_but_not_changed(signed):
    d3, shipper, base = signed
    item = add(d3, base).data
    no_reason = decide(shipper, item, "REJECTED")
    assert (no_reason.status_code, set(no_reason.data["fields"])) == (400, {"reject_reason"})
    assert decide(shipper, item, "APPROVED", reject_reason="?").status_code == 400
    assert decide(shipper, item, "PENDING").status_code == 400
    first = decide(shipper, item, "REJECTED", reject_reason="중복입니다")
    again = decide(shipper, item, "REJECTED", reject_reason="다른 사유")
    assert (again.status_code, again.data) == (200, first.data)
    changed = decide(shipper, item, "APPROVED")
    assert (changed.status_code, changed.data["code"]) == (409, "ALREADY_DECIDED")


def test_only_the_parties_of_the_assignment(signed, login):
    d3, shipper, base = signed
    item = add(d3, base).data
    assert add(shipper, base).status_code == 403
    assert decide(d3, item, "APPROVED").status_code == 403
    assert add(login("d1"), base).data["code"] == "ASSIGNMENT_NOT_FOUND"
    assert signup("SHIPPER", "other").status_code == 201
    other = decide(login_as("other"), item, "APPROVED")
    assert (other.status_code, other.data["code"]) == (404, "FARE_ITEM_NOT_FOUND")
    assert FareItem.objects.get().status == "PENDING"


def test_settled_assignment_is_closed(signed):
    d3, shipper, base = signed
    done = add(d3, base).data
    decide(shipper, done, "APPROVED")
    complete(d3, base)
    with connection.cursor() as cursor:
        cursor.execute("UPDATE settlements SET status='COMPLETED',settled_at=clock_timestamp()+interval '1 minute'")
    assert (add(d3, base).status_code, add(d3, base).data["code"]) == (409, "SETTLED")
    # 이미 끝난 결정을 다시 확인하는 것은 막지 않는다.
    assert decide(shipper, done, "APPROVED").status_code == 200


@pytest.mark.parametrize("attempt", range(3))
def test_double_tap_and_opposite_decisions_at_once(signed, attempt):
    d3, shipper, base = signed

    class Post:
        """race()는 주소만 보내므로 본문을 함께 묶는다."""

        def __init__(self, client, body):
            self.client, self.body = client, body

        def post(self, url):
            return self.client.post(url, self.body)

    url = f"{base}/fare-items/"
    taps = race([(Post(d3, {**COST, "submission_id": "tap"}), url)] * 2)
    assert sorted(r.status_code for r in taps) == [200, 201]
    assert FareItem.objects.count() == 1
    url = f"/api/fare-items/{taps[0].data['fare_item_id']}/decide/"
    bodies = {"status": "APPROVED"}, {"status": "REJECTED", "reject_reason": "중복"}
    results = race([(Post(shipper, body), url) for body in bodies])
    assert sorted(r.status_code for r in results) == [200, 409]
    winner = next(r for r in results if r.status_code == 200)
    assert FareItem.objects.get().status == winner.data["status"]
