"""Final presentation regression: receipt codes and settlement are scoped by cargo."""

import re
from types import SimpleNamespace

from dispatch import receipts
from dispatch.models import Assignment, DeliveryConfirmation, Trip

from .test_transport import shared_trip  # noqa: F401


def test_mixed_cargo_receipt_code_cannot_complete_another_request(
    shared_trip, login, monkeypatch, scalar
):
    """Same trip and same receiver; completion of 1051 must not authorize 1053."""
    driver, trip_id, (first, second) = shared_trip
    shipper = login("shipper")
    assignment = {
        row.request_id: row.pk
        for row in Assignment.objects.filter(trip_id=trip_id)
    }
    # Generate distinct and reproducible codes without altering production randomness.
    values = iter((123456, 654321))
    monkeypatch.setattr(receipts, "secrets", SimpleNamespace(randbelow=lambda _: next(values)))

    def register_and_arrive(request_id, base):
        contact = {"receiver_name": "테스트 수신자", "receiver_phone": "01012345678"}
        assert shipper.put(f"/api/requests/{request_id}/receiver/", contact).status_code == 200
        response = driver.post(f"{base}/arrive/")
        assert response.status_code == 200, response.data
        message = shipper.get(f"/api/requests/{request_id}/receiver-messages/").data[0]["body"]
        return "".join(re.search(r"인수 번호 (\d{3}) (\d{3})", message).groups())

    first_code = register_and_arrive("1051", first)
    assert first_code == "123456"
    # Correct code for the first cargo does not complete any other cargo.
    done = driver.post(f"{first}/receipt-code/verify/", {"code": first_code})
    assert (done.status_code, done.data["status"]) == (200, "COMPLETED")
    second_code = register_and_arrive("1053", second)
    assert second_code == "654321"
    before = scalar("SELECT count(*) FROM settlements")
    wrong = driver.post(f"{second}/receipt-code/verify/", {"code": first_code})
    assert (wrong.status_code, wrong.data["code"], wrong.data["remaining_attempts"]) == (
        422, "CODE_MISMATCH", 4
    )
    assert driver.get(f"{second}/").data["status"] == "IN_TRANSIT"
    assert not DeliveryConfirmation.objects.filter(assignment_id=assignment["1053"]).exists()
    assert scalar("SELECT count(*) FROM settlements") == before
    # Even with a valid settlement estimate, payment must wait for this cargo's receipt.
    total = shipper.get(f"{second}/settlement/").data["shipper"]["total_krw"]
    blocked = shipper.post(
        f"{second}/payments/",
        {"payment_key": "final-demo-receipt", "card": "APPROVE", "total_krw": total},
    )
    assert (blocked.status_code, blocked.data["code"]) == (409, "NOT_COMPLETED")
    for _ in range(2):
        completed = driver.post(f"{second}/receipt-code/verify/", {"code": second_code})
        assert (completed.status_code, completed.data["status"]) == (200, "COMPLETED")
    assert DeliveryConfirmation.objects.filter(assignment_id=assignment["1053"]).count() == 1
    assert scalar("SELECT count(*) FROM settlements") == before + 1
    assert Trip.objects.get(pk=trip_id).status == "COMPLETED"
