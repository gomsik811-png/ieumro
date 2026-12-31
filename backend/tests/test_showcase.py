"""발표용 시연 자료. 진행 단계가 고루 있고, 1041~1043의 시연 결과는 바뀌지 않아야 한다."""

import pytest
from django.core.management import CommandError, call_command
from django.utils import timezone

from dispatch.models import Request

from .test_dispatch import ACCEPT
from .test_proofs import media  # noqa: F401


@pytest.fixture
def showcase(demo, media):  # noqa: F811
    call_command("seed_demo", reset=True, date=demo, add_ons=True, showcase=True, verbosity=0)


def test_every_stage_is_ready(showcase, login):
    shipper = login("shipper")
    rows = {r["request_id"]: r for r in shipper.get("/api/requests/").data}
    assert {k: rows[k]["status"] for k in ("1031", "1032", "1033", "1034", "1035", "1036", "1037", "1038", "1039")} == {
        "1031": "COMPLETED", "1032": "COMPLETED", "1033": "COMPLETED", "1034": "IN_TRANSIT", "1035": "IN_TRANSIT",
        "1036": "ASSIGNED", "1037": "CANCELLED", "1038": "OPEN", "1039": "OPEN"}  # fmt: skip
    assert rows["1031"]["settlement"]["status"] == "COMPLETED"
    assert (rows["1032"]["settlement"]["status"], rows["1032"]["settlement"]["pending_fare_item_count"]) == ("PENDING", 0)
    assert rows["1033"]["settlement"]["pending_fare_item_count"] == 1
    assert rows["1034"]["assignment"]["receipt"]["exception"]["status"] == "PENDING"
    assert rows["1036"]["assignment"]["signed_roles"] == ["DRIVER"]
    assert rows["1038"]["by_address"] is True
    assert not Request.objects.filter(receiver_name=None).exists()
    base = f"/api/assignments/{rows['1034']['assignment']['assignment_id']}"
    photo = shipper.get(f"{base}/").data["proofs"][0]["url"]
    assert shipper.get(photo).status_code == 200
    done = shipper.post(f"{base}/receipt-exception/decide/", {"status": "APPROVED"})
    assert done.data["status"] == "COMPLETED"
    moving = shipper.get(f"/api/assignments/{rows['1035']['assignment']['assignment_id']}/location/").data
    assert moving["position"]["simulated"] is True


def test_the_three_scenarios_stay_the_same(showcase, login):
    shipper = login("shipper")
    slots = shipper.get("/api/requests/1042/slots/").data["slots"]
    assert [(s["eligible_count"], s["reason_codes"]) for s in slots] == [(0, ["TOO_EARLY"]), (1, []), (2, [])]
    assert [s["reason_codes"] for s in shipper.get("/api/requests/1043/slots/").data["slots"]] == [["ROUTE"]] * 3
    d1 = next(c for c in login("d1").get("/api/calls/").data if c["request_id"] == "1041")
    assert [r["code"] for r in d1["reasons"]] == ["CAPACITY"]
    assert login("d3").post(ACCEPT).status_code == 201


def test_needs_a_future_date(demo):
    with pytest.raises(CommandError, match="내일 이후"):
        call_command("seed_demo", reset=True, date=timezone.localdate(), showcase=True, verbosity=0)
