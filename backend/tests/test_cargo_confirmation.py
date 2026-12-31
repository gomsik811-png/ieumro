"""혼적 조회부터 수락·경로 확정까지 같은 종류 코드와 허용 규칙을 사용한다."""

import pytest
from django.db import DatabaseError, connection, transaction

from dispatch import add_ons
from dispatch.models import Assignment, CargoCategory, CargoItem, Contract, Offer, Request

from .test_add_ons import g, offers_of, respond, scenario, search  # noqa: F401
from .test_dispatch import at, new_request
from .test_slots import sql


@pytest.fixture(autouse=True)
def isolate_catalog(scenario):
    # seed_demo는 코드표와 규칙을 초기화하지 않는다. 검사용 변경이 다음 시험으로 넘어가지 않게 한다.
    with transaction.atomic():
        yield
        transaction.set_rollback(True)


def first_offer(g, scenario):
    result = search(g, scenario)
    assert result.status_code == 200, result.data
    return offers_of(g, scenario)["1061"]["offer_id"]


def snapshot(trip):
    """수락 실패 시 기존 계약과 경로, 예약 시간, 화주 요청이 함께 보존되어야 한다."""
    trip.refresh_from_db()
    return (
        trip.current_route_revision,
        trip.reserved_to,
        list(Assignment.objects.filter(trip=trip).order_by("pk").values_list("pk", "reserved_from", "reserved_to")),
        list(Contract.objects.order_by("pk").values_list("pk", "content_sha256")),
        Request.objects.get(pk="1061").status,
    )


def assert_rejected(g, scenario, offer_id, scalar):
    before = snapshot(scenario)
    revisions = scalar("SELECT count(*) FROM route_revisions")
    for _ in range(2):
        result = respond(g, offer_id)
        assert (result.status_code, result.data.get("code")) == (409, "INELIGIBLE"), result.data
    assert snapshot(scenario) == before
    assert scalar("SELECT count(*) FROM route_revisions") == revisions
    assert not Assignment.objects.filter(request_id="1061").exists()
    offer = Offer.objects.get(pk=offer_id)
    assert (offer.response, offer.cancel_reason) == ("CANCELLED", "INELIGIBLE")
    assert "1061" not in offers_of(g, scenario)


def test_named_code_is_separate_from_display_text(g, scenario):
    CargoItem.objects.filter(request_id="1061").update(cargo_category="CHEMICAL")
    item = add_ons._orders([("1061", 1)])[0]["items"][0]
    assert item["category_code"] == "AMBIENT_FOOD"
    assert "cargo_category" not in item
    assert respond(g, first_offer(g, scenario)).status_code == 201


def test_registered_product_goes_through_offer_and_signed_terms(g, scenario, login, demo):
    """같은 품명으로 등록한 세 주문을 종류 코드만 바꿔 대조한다."""
    shipper = login("shipper2")
    ids = {}
    for code in ("PRODUCE", "CHILLED_FOOD", "CHEMICAL"):
        result = new_request(
            shipper, demo, origin_hub_id="DJ", destination_hub_id="BS", allow_consolidation=True,
            preferred_at=at(demo, 10, 30).isoformat(), latest_at=at(demo, 12).isoformat(),
            delivery_deadline_at=at(demo, 19).isoformat(), weight_kg=100, cargo_category="동일 품명",
            length_cm=100, width_cm=100, height_cm=50, quantity=1, category_code=code,
            required_type="COLD" if code == "CHILLED_FOOD" else "DRY",
        )
        assert result.status_code == 201, result.data
        ids[code] = result.data["request_id"]
    assert search(g, scenario).status_code == 200
    proposals = offers_of(g, scenario)
    assert set(proposals) & set(ids.values()) == {ids["PRODUCE"]}
    offer_id = proposals[ids["PRODUCE"]]["offer_id"]
    result = respond(g, offer_id)
    assert result.status_code == 201, result.data
    assignment = result.data["assignment_id"]
    url = f"/api/assignments/{assignment}/contract/"
    contract = shipper.get(url).data
    item = contract["terms"]["cargo"][0]
    assert (item["category"], item["category_name"]) == ("동일 품명", "상온 농산물")
    for signer in (shipper, g):
        assert signer.post(url + "sign/", {"content_sha256": contract["content_sha256"]}).status_code == 200
    assert g.get(url).data["status"] == "SIGNED"
    assert respond(g, offer_id).data["assignment_id"] == assignment
    assert Contract.objects.filter(assignment_id=assignment).count() == 1


def test_expiration_during_recheck_wins(g, scenario, monkeypatch):
    offer_id = first_offer(g, scenario)
    offer = Offer.objects.get(pk=offer_id)
    original = add_ons._recheck

    def just_expired(*args):
        row = original(*args)
        monkeypatch.setattr(add_ons, "now", lambda: offer.expires_at)
        return row

    monkeypatch.setattr(add_ons, "_recheck", just_expired)
    before = snapshot(scenario)
    result = respond(g, offer_id)
    assert (result.status_code, result.data["code"]) == (409, "EXPIRED")
    assert snapshot(scenario) == before
    offer.refresh_from_db()
    assert offer.response == "EXPIRED"


def test_rule_and_category_remain_stable_until_commit(g, scenario):
    """두 번째 DB 연결은 확정 중인 코드와 규칙을 변경할 수 없다."""
    offer_id = first_offer(g, scenario)
    other = connection.copy()
    try:
        with other.cursor() as cursor:
            locks = (
                "SELECT code FROM cargo_categories WHERE code='AMBIENT_FOOD'",
                "SELECT decision FROM cargo_compatibility WHERE rule_version='CARGO-v1' "
                "AND cargo_category_a='AMBIENT_FOOD' AND cargo_category_b='AMBIENT_FOOD'",
            )
            for query in locks:
                cursor.execute(query + " FOR NO KEY UPDATE NOWAIT")
                assert cursor.fetchone()
            assert respond(g, offer_id).status_code == 201
            for query in locks:
                with pytest.raises(DatabaseError) as caught:
                    cursor.execute(query + " FOR NO KEY UPDATE NOWAIT")
                assert caught.value.__cause__.sqlstate == "55P03"  # lock_not_available
    finally:
        other.close()


@pytest.mark.parametrize("code, reason", [
    (None, "REVIEW_REQUIRED"),
    ("CHILLED_FOOD", "REVIEW_REQUIRED"),
    ("CHEMICAL", "CARGO_INCOMPATIBLE"),
    ("HAZARDOUS", "CARGO_INCOMPATIBLE"),
])
def test_no_offer_on_bad_code_even_with_valid_looking_name(g, scenario, scalar, code, reason):
    CargoItem.objects.filter(request_id="1061").update(category_id=code, cargo_category="AMBIENT_FOOD")
    assert search(g, scenario).data["offer_count"] == 1
    assert set(offers_of(g, scenario)) == {"1062"}
    assert reason in scalar(
        "SELECT c.reason_codes FROM match_candidates c JOIN match_runs m USING(run_id) "
        "WHERE m.request_id='1061' AND m.match_mode='ADD_ON'"
    )


def test_later_item_matters_even_when_first_item_is_allowed(g, scenario, scalar):
    item = CargoItem.objects.get(request_id="1061")
    with transaction.atomic():
        item.quantity, item.weight_kg, item.volume_m3 = 3, 300, 1.5
        item.save()
        item.pk = "zz-second"
        item.quantity, item.weight_kg, item.volume_m3 = 2, 200, 1
        item.category_id = "CHEMICAL"
        item.save(force_insert=True)
    assert search(g, scenario).data["offer_count"] == 1
    assert set(offers_of(g, scenario)) == {"1062"}
    assert scalar("SELECT count(*) FROM offers WHERE request_id='1061'") == 0


@pytest.mark.parametrize("change", ["DENY", "REVIEW", "missing", "inactive", "existing_inactive", "settings", "saved"])
def test_change_after_offer_does_not_leave_a_booking(g, scenario, scalar, settings, change):
    CargoItem.objects.filter(request_id="1061").update(category_id="PRODUCE")
    offer_id = first_offer(g, scenario)
    pair = "WHERE rule_version='CARGO-v1' AND cargo_category_a='AMBIENT_FOOD' AND cargo_category_b='PRODUCE'"
    if change == "missing":
        sql("DELETE FROM cargo_compatibility " + pair)
    elif change in ("DENY", "REVIEW"):
        sql("UPDATE cargo_compatibility SET decision=%s " + pair, change)
    elif change in ("inactive", "existing_inactive"):
        code = "PRODUCE" if change == "inactive" else "AMBIENT_FOOD"
        CargoCategory.objects.filter(pk=code).update(active=False)
    elif change == "settings":
        settings.CARGO_RULE_VERSION = "CARGO-v2"
    else:
        sql("UPDATE route_candidates SET rule_version='CARGO-v0' WHERE run_id=%s", offer_id)
    assert_rejected(g, scenario, offer_id, scalar)
    if change == "existing_inactive":
        assert search(g, scenario).data["code"] == "REVIEW_REQUIRED"


def test_cannot_rewrite_cargo_under_a_pending_offer(g, scenario):
    offer = first_offer(g, scenario)
    with pytest.raises(DatabaseError, match="REVISION_IN_USE"), transaction.atomic():
        CargoItem.objects.filter(request_id="1061").update(category_id="CHEMICAL")
    assert respond(g, offer).status_code == 201


@pytest.mark.parametrize("change", ["missing_code", "inactive", "unknown", "hazard", "deny", "review", "missing_pair"])
def test_database_vetoes_even_a_false_positive_from_the_server(g, scenario, monkeypatch, scalar, change):
    """오류 주입은 모델 입력에만 한다. DB에는 실제 품목을 두고 최종 제약을 그대로 실행한다."""
    code = {"missing_code": None, "inactive": "PRODUCE", "unknown": "UNKNOWN", "hazard": "HAZARDOUS",
            "deny": "CHEMICAL", "review": "CHILLED_FOOD", "missing_pair": "PRODUCE"}[change]
    if change == "unknown":
        CargoCategory.objects.create(code=code, name="추가된 미검증 품목", sort_order=999)
    CargoItem.objects.filter(request_id="1061").update(category_id=code, cargo_category="AMBIENT_FOOD")
    if change == "inactive":
        CargoCategory.objects.filter(pk=code).update(active=False)
    if change in ("unknown", "hazard"):
        sql("INSERT INTO cargo_compatibility VALUES ('AMBIENT_FOOD',%s,'CARGO-v1','ALLOW') "
            "ON CONFLICT (cargo_category_a,cargo_category_b,rule_version) DO UPDATE SET decision='ALLOW'", code)
    if change == "missing_pair":
        sql("DELETE FROM cargo_compatibility WHERE rule_version='CARGO-v1' AND cargo_category_b='PRODUCE'")
    original = add_ons._batch

    def incorrect_input(*args):
        data = original(*args)
        for order in data["requests"]:
            if order["request_id"] == "1061":
                item = order["items"][0]
                item["category_code" if "category_code" in item else "cargo_category"] = "AMBIENT_FOOD"
        return data

    monkeypatch.setattr(add_ons, "_batch", incorrect_input)
    offer_id = first_offer(g, scenario)
    assert_rejected(g, scenario, offer_id, scalar)
    # 실패한 수락과 한 트랜잭션에서 취소될 뻔한 다른 제안도 살아 있어야 한다.
    assert set(offers_of(g, scenario)) == {"1062"}


def test_rule_change_between_recheck_and_confirm_rolls_back(g, scenario, scalar, monkeypatch):
    offer_id = first_offer(g, scenario)
    original = add_ons._confirm

    def change_before_save(*args):
        sql("UPDATE cargo_compatibility SET decision='DENY' WHERE rule_version='CARGO-v1' "
            "AND cargo_category_a='AMBIENT_FOOD' AND cargo_category_b='AMBIENT_FOOD'")
        return original(*args)

    monkeypatch.setattr(add_ons, "_confirm", change_before_save)
    assert_rejected(g, scenario, offer_id, scalar)
    monkeypatch.setattr(add_ons, "_confirm", original)
    # 주입한 변경까지 되돌린 뒤 새 검색과 새 수락이 가능하다.
    assert respond(g, first_offer(g, scenario)).status_code == 201
