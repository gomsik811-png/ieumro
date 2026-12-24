"""화물 종류 목록을 보여 주고, 등록할 때 고른 종류를 저장한다(이슈 #32)."""

import pytest
from rest_framework.test import APIClient

from dispatch.models import CargoCategory, CargoItem

from .test_dispatch import at, new_request

URL = "/api/cargo-categories/"


@pytest.fixture
def hidden():
    category = CargoCategory.objects.create(code="HIDDEN", name="숨긴 종류", sort_order=0, active=False)
    yield category
    category.delete()


def test_list_is_in_order_without_hidden_ones(login, hidden):
    rows = login("shipper").get(URL).data
    assert len(rows) == 14
    assert rows[0] == {"code": "AMBIENT_FOOD", "name": "상온 식품", "group_name": "식품"}
    assert rows[-1]["code"] == "OTHER"
    assert login("d3").get(URL).data == rows
    assert APIClient().get(URL).status_code == 401


def test_chosen_code_is_saved_and_shown_everywhere(login, demo):
    shipper, d3 = login("shipper"), login("d3")
    created = new_request(shipper, demo, category_code="PRODUCE", cargo_category="사과")
    assert created.status_code == 201, created.data
    rid = created.data["request_id"]
    assert (created.data["category_code"], created.data["cargo_category"]) == ("PRODUCE", "사과")
    assert CargoItem.objects.get(request_id=rid).category_id == "PRODUCE"
    assert shipper.get(f"/api/requests/{rid}/").data["category_code"] == "PRODUCE"
    # 종류를 고르지 않은 시연 요청은 null이다.
    codes = {r["request_id"]: r["category_code"] for r in shipper.get("/api/requests/").data}
    assert (codes[rid], codes["1041"]) == ("PRODUCE", None)
    calls = {c["request_id"]: c["category_code"] for c in d3.get("/api/calls/").data}
    assert (calls[rid], calls["1041"]) == ("PRODUCE", None)
    assert d3.post(f"/api/calls/{rid}/accept/").data["request"]["category_code"] == "PRODUCE"


@pytest.mark.parametrize("extra", [{}, {"category_code": None}, {"category_code": ""}])
def test_code_is_optional(login, demo, extra):
    response = new_request(login("shipper"), demo, **extra)
    assert (response.status_code, response.data["category_code"]) == (201, None)


@pytest.mark.parametrize("code", ["APPLE", "HIDDEN", 3, ["PRODUCE"], "PRO\0DUCE"])
def test_code_must_be_in_the_list(login, demo, scalar, hidden, code):
    shipper = login("shipper")
    before = scalar("SELECT count(*) FROM requests")
    response = new_request(shipper, demo, category_code=code)
    assert (response.status_code, response.data["code"]) == (400, "INVALID_INPUT")
    assert set(response.data["fields"]) == {"category_code"}
    assert scalar("SELECT count(*) FROM requests") == before


def test_auto_request_keeps_the_code_in_offers_and_new_times(login, demo):
    shipper = login("shipper")
    body = {
        "origin_hub_id": "DJ", "destination_hub_id": "BS", "required_type": "COLD", "weight_kg": 800,
        "cargo_category": "우유", "category_code": "CHILLED_FOOD", "fare_krw": 312000, "dispatch_mode": "AUTO",
        "preferred_at": at(demo, 10).isoformat(), "latest_at": at(demo, 11).isoformat(),
    }  # fmt: skip
    preview = shipper.post("/api/requests/slots/preview/", body)
    assert preview.status_code == 200, preview.data
    rid = shipper.post("/api/requests/", body).data["request_id"]
    moved = shipper.post(
        f"/api/requests/{rid}/matchings/",
        {"expected_revision": 1, "pickup_at": at(demo, 10, 30).isoformat(), "submission_id": "category"},
    )
    assert (moved.data["status"], moved.data["revision"]) == ("OFFERING", 2)
    assert moved.data["category_code"] == "CHILLED_FOOD"
    offers = {o["request_id"]: o["category_code"] for o in login("a").get("/api/offers/").data}
    assert offers[rid] == "CHILLED_FOOD"
