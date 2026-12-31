"""P0-1: 운임 지원 여부와 별개인 화물 종류·차종 필수 조건 검사."""

import pytest

from dispatch.models import CargoItem, RequestRevision
from .test_dispatch import at, new_request
from .test_fare_compare import body as fare_body
from .test_matching import find
from .test_slots import counts


@pytest.mark.parametrize("mode", ["DIRECT", "AUTO"])
def test_invalid_chilled_dry_registration_does_not_write(login, demo, scalar, mode):
    before = [scalar(f"SELECT count(*) FROM {name}") for name in ("requests", "offers", "assignments")]
    response = new_request(login("shipper"), demo, category_code="CHILLED_FOOD", dispatch_mode=mode)
    assert (response.status_code, response.data.get("code")) == (400, "INVALID_INPUT"), response.data
    assert "required_type" in response.data["fields"]
    assert [scalar(f"SELECT count(*) FROM {name}") for name in ("requests", "offers", "assignments")] == before


def test_invalid_chilled_dry_preview_and_fare_compare(login, demo, scalar):
    shipper = login("shipper")
    payload = fare_body(demo, required_type="DRY", origin_hub_id="YI", destination_hub_id="HS",
                        preferred_at=at(demo, 9).isoformat(), latest_at=at(demo, 9).isoformat(), weight_kg=500)
    before = scalar("SELECT count(*) FROM match_runs")
    results = []
    for endpoint, request in (("/api/requests/slots/preview/", payload["request"]),
                              ("/api/requests/fare/compare/", payload)):
        response = shipper.post(endpoint, request)
        results.append((response.status_code, response.data))
    assert [code for code, _ in results] == [400, 400], results
    assert scalar("SELECT count(*) FROM match_runs") == before


def test_legacy_chilled_dry_direct_cannot_accept(login, demo, scalar):
    rid = new_request(login("shipper"), demo).data["request_id"]
    # 이미 저장된 부적합 요청을 재현한다. 새 등록 검사를 우회하되 공유 DB에는 적용하지 않는다.
    CargoItem.objects.filter(request_id=rid, revision=1).update(category_id="CHILLED_FOOD")
    driver = login("d3")
    call = next(c for c in driver.get("/api/calls/").data if c["request_id"] == rid)
    response = driver.post(f"/api/calls/{rid}/accept/")
    assert (call["can_accept"], response.status_code) == (False, 422), (call["can_accept"], response.status_code, response.data)
    assert "TYPE" in [r["code"] for r in call["reasons"]]
    assert (response.status_code, response.data.get("code")) == (422, "NOT_ELIGIBLE"), response.data
    assert "TYPE" in [r["code"] for r in response.data["reasons"]]
    assert scalar("SELECT count(*) FROM assignments WHERE request_id=%s", rid) == 0
    assert scalar("SELECT reason_codes FROM match_candidates JOIN match_runs USING(run_id) WHERE request_id=%s", rid) == ["TYPE"]


def test_legacy_chilled_dry_saved_preview_and_publish_excluded(login, demo, scalar):
    shipper = login("shipper")
    rid = new_request(shipper, demo).data["request_id"]
    CargoItem.objects.filter(request_id=rid, revision=1).update(category_id="CHILLED_FOOD")
    RequestRevision.objects.filter(request_id=rid, revision=1).update(dispatch_mode="AUTO")
    slots = counts(shipper, rid)
    response = find(shipper, request_id=rid)
    assert (slots, response.data.get("status")) == ([(0, ["TYPE"])], "ON_HOLD"), (slots, response.status_code, response.data)
    assert (response.status_code, response.data["status"]) == (200, "ON_HOLD"), response.data
    assert scalar("SELECT count(*) FROM offers WHERE request_id=%s", rid) == 0
    assert scalar("SELECT count(*) FROM match_candidates JOIN match_runs USING(run_id) WHERE request_id=%s AND eligible", rid) == 0


def test_correct_chilled_and_legacy_normal_registration(login, demo, scalar):
    shipper = login("shipper")
    body = fare_body(demo)["request"] | {"preferred_at": at(demo, 11).isoformat(),
                                       "latest_at": at(demo, 11).isoformat()}
    preview = shipper.post("/api/requests/slots/preview/", body)
    assert preview.status_code == 200 and preview.data["slots"][0]["eligible_count"] == 2
    registered = shipper.post("/api/requests/", body)
    assert registered.status_code == 201 and registered.data["status"] == "OFFERING"
    assert scalar("SELECT count(*) FROM offers WHERE request_id=%s", registered.data["request_id"]) == 2
    # 표시 품명에는 의존하지 않는다. 기존의 미분류 요청 역시 기존 차량 선택을 지킨다.
    legacy = new_request(shipper, demo, cargo_category="CHILLED_FOOD")
    assert legacy.status_code == 201 and legacy.data["category_code"] is None



def test_old_pending_offer_is_rechecked_at_acceptance(login, demo, scalar):
    from unittest.mock import patch

    shipper = login("shipper")
    # 과거 버전이 이미 발송한 추천 콜을 모의한다. 등록 검사와 모델의 기존 차종 일치 검사만 사용한다.
    with (patch("dispatch.serializers.vehicle_type_matches", return_value=True),
          patch("model.recommendation.vehicle_type_matches",
                side_effect=lambda required_type, codes, *, vehicle_type: required_type == vehicle_type)):
        old = new_request(shipper, demo, category_code="CHILLED_FOOD", dispatch_mode="AUTO")
    assert (old.status_code, old.data["status"]) == (201, "OFFERING"), old.data
    rid = old.data["request_id"]
    oid = scalar("SELECT offer_id FROM offers WHERE request_id=%s AND driver_id='D3'", rid)
    driver = login("d3")
    # 이미 화면에 떠 있던 콜에 곧바로 응답한다. 목록을 갱신해 먼저 숨기는 경우와 구분한다.
    result = driver.post(f"/api/offers/{oid}/respond/", {"response": "ACCEPTED"})
    assert (result.status_code, result.data.get("code")) == (409, "INELIGIBLE"), result.data
    assert scalar("SELECT count(*) FROM assignments WHERE request_id=%s", rid) == 0
    assert scalar("SELECT response FROM offers WHERE offer_id=%s", oid) == "CANCELLED"
    assert scalar("SELECT cancel_reason FROM offers WHERE offer_id=%s", oid) == "INELIGIBLE"


def test_fare_unavailability_is_not_a_type_mismatch(login, demo):
    shipper = login("shipper")
    quote = {
        "origin_hub_id": "YI", "destination_hub_id": "HS", "required_type": "DRY",
        "weight_kg": 500, "body_type": "BOX", "tonnage_class": "T3_5",
    }
    response = shipper.post("/api/requests/fare/preview/", quote | {"category_code": "CHILLED_FOOD"})
    assert response.status_code == 200
    assert (response.data["status"], response.data["estimate_krw"]) == ("CARGO_VEHICLE_MISMATCH", None)
    for code in ("FROZEN_FOOD", "HAZARDOUS", "CHEMICAL"):
        response = shipper.post("/api/requests/fare/preview/", quote | {"category_code": code})
        assert response.status_code == 200
        assert (response.data["status"], response.data["estimate_krw"]) == ("UNSUPPORTED_CARGO", None)
