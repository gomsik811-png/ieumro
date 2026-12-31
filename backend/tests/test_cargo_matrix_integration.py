"""#32·#53 기존 14종 × 추가 14종을 제안, 수락, 경로 확정까지 대조한다."""

from collections import Counter

from django.db import connection, transaction

from dispatch import add_ons
from dispatch.management.commands import seed_demo
from dispatch.models import Assignment, Contract, Offer, Trip
from model.consolidation import CARGO_V1_CODES

from .test_add_ons import offers_of, respond, search
from .test_model_cargo_codes import rule_rows

EXPECTED = {
    "ALLOW": (True, [], True),
    "REVIEW": (False, ["REVIEW_REQUIRED"], None),
    "DENY": (False, ["CARGO_INCOMPATIBLE"], False),
}


def _check_search(client, trip, existing, requests, rules):
    decisions = {rid: rules[frozenset((existing, code))] for rid, code in requests.items()}
    allowed = {rid for rid, decision in decisions.items() if decision == "ALLOW"}
    result = search(client, trip, submission_id="matrix")
    assert result.status_code == 200, (existing, result.data)
    assert result.data["offer_count"] == len(allowed), existing

    # 제안에서 빠진 주문도 후보와 경로 양쪽에 사유가 남아야 한다.
    with connection.cursor() as cursor:
        cursor.execute(
            """SELECT m.request_id, c.eligible, c.reason_codes, r.eligible, r.reason_codes,
                      r.cargo_compatible, r.rule_version
                 FROM match_runs m JOIN match_candidates c USING (run_id)
                 JOIN route_candidates r USING (run_id, driver_id)
                WHERE r.trip_id = %s AND m.match_mode = 'ADD_ON' ORDER BY m.request_id""",
            [trip.pk],
        )
        rows = cursor.fetchall()
    assert [row[0] for row in rows] == sorted(requests), existing
    for rid, *values in rows:
        eligible, reasons, compatible = EXPECTED[decisions[rid]]
        assert values == [eligible, reasons, eligible, reasons, compatible, "CARGO-v1"], (existing, requests[rid])

    offers = offers_of(client, trip)
    stored = Offer.objects.filter(trip_id=trip.pk, match_mode="ADD_ON")
    assert sorted(stored.values_list("request_id", flat=True)) == sorted(allowed), existing
    assert set(offers) == allowed, existing
    return offers, decisions


def _check_confirmation(client, trip, rid, offer_id, pair, scalar):
    # 같은 조회의 다른 제안을 수락해도 항상 첫 차수에서 출발하도록 한 건씩 되돌린다.
    with transaction.atomic():
        answer = respond(client, offer_id)
        assert answer.status_code == 201, (pair, answer.data)
        assert (answer.data["trip_id"], answer.data["request_id"]) == (trip.pk, rid), pair
        with connection.cursor() as cursor:
            cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
        assignment = Assignment.objects.get(pk=answer.data["assignment_id"])
        assert (assignment.offer_id, assignment.request_id, assignment.trip_id, assignment.joined_revision) == (
            offer_id, rid, trip.pk, 2
        ), pair
        assert Offer.objects.get(pk=offer_id).response == "ACCEPTED", pair
        assert Contract.objects.filter(assignment=assignment).count() == 1, pair
        assert Assignment.objects.filter(trip=trip).count() == 2, pair
        assert scalar(
            """SELECT r.confirmed FROM trips t JOIN route_revisions r ON r.trip_id = t.trip_id
                WHERE t.trip_id = %s AND t.current_route_revision = r.route_revision AND r.route_revision = 2""",
            trip.pk,
        ) is True, pair
        transaction.set_rollback(True)


def test_all_cargo_pairs_through_add_on_api(demo, login, scalar, monkeypatch):
    rules = {frozenset((r["cargo_category_a"], r["cargo_category_b"])): r["decision"] for r in rule_rows()}
    assert len(rules) == 105
    codes = sorted(CARGO_V1_CODES)
    requests = {str(1061 + n): code for n, code in enumerate(codes)}
    # 기존 1051과 추가 1061의 종류만 바꾼다. 1052·1053의 간섭과 시간·적재 조건 차이를 없앤다.
    first, extra = seed_demo.ADD_ON_ORDERS[0], seed_demo.ADD_ON_REQUESTS[0]
    monkeypatch.setattr(seed_demo, "ADD_ON_REQUESTS", [(rid, *extra[1:-1], code) for rid, code in requests.items()])
    command = seed_demo.Command()
    command.shift = demo - seed_demo.CSV_DATE
    counts = Counter()
    for existing in codes:
        with transaction.atomic():
            monkeypatch.setattr(seed_demo, "ADD_ON_ORDERS", [(*first[:-1], existing)])
            # 차량 적합성 검사를 끄지 않고 모든 조합을 냉장 차량으로 명시한다.
            # 화물 쌍 규칙 자체의 차이만 측정한다. 냉장·일반 불일치는 별도 회귀 시험에서 검증한다.
            command.seed_add_ons(vehicle_type="COLD")
            client = login("g")
            trip = Trip.objects.get(driver_id="G")
            offers, decisions = _check_search(client, trip, existing, requests, rules)
            for rid, offer in offers.items():
                _check_confirmation(client, trip, rid, offer["offer_id"], (existing, requests[rid]), scalar)
            # 허용 조합이 없는 경우까지 포함해 조회가 남긴 기록의 지연 제약을 검사한다.
            with connection.cursor() as cursor:
                cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
            assert Assignment.objects.filter(trip=trip).count() == 1, existing
            assert Offer.objects.filter(trip_id=trip.pk, response="PENDING").count() == len(offers), existing
            counts.update(decisions.values())
            transaction.set_rollback(True)
    assert counts == {"ALLOW": 54, "REVIEW": 75, "DENY": 67}


def test_unload_then_reload_at_the_same_stop_is_not_a_shared_leg(demo, login, monkeypatch):
    # 1052 농산물은 대구에서 내린다. 화학제품을 대구까지 싣는 1061만 구간이 겹친다.
    orders = [(*o[:-1], "PRODUCE" if o[0] == "1052" else "GENERAL") for o in seed_demo.ADD_ON_ORDERS]
    extras = [(*o[:-1], "CHEMICAL") for o in seed_demo.ADD_ON_REQUESTS[:2]]
    monkeypatch.setattr(seed_demo, "ADD_ON_ORDERS", orders)
    monkeypatch.setattr(seed_demo, "ADD_ON_REQUESTS", extras)
    command = seed_demo.Command()
    command.shift = demo - seed_demo.CSV_DATE
    with transaction.atomic():
        command.seed_add_ons()
    client = login("g")
    trip = Trip.objects.get(driver_id="G")
    assert search(client, trip).data["offer_count"] == 1
    offers = offers_of(client, trip)
    assert set(offers) == {"1062"}
    assert respond(client, offers["1062"]["offer_id"]).status_code == 201


def test_final_db_check_rejects_all_142_unsafe_pairs(demo, login, monkeypatch):
    """비허용 조합만 모은다. 모델에만 상온 식품끼리로 보이게 하고 DB 원본은 보존한다."""
    rules = {frozenset((r["cargo_category_a"], r["cargo_category_b"])): r["decision"] for r in rule_rows()}
    batch = add_ons._batch
    translate = add_ons.from_database
    vetoes = Counter()

    def wrong_codes(*args):
        data = batch(*args)
        for order in data["trip"]["orders"] + data["requests"]:
            for item in order["items"]:
                item["category_code"] = "AMBIENT_FOOD"
        return data

    def observe_db_error(exc):
        conflict = translate(exc)
        if conflict:
            vetoes[conflict.payload["code"]] += 1
        return conflict

    monkeypatch.setattr(add_ons, "_batch", wrong_codes)
    monkeypatch.setattr(add_ons, "from_database", observe_db_error)
    command = seed_demo.Command()
    command.shift = demo - seed_demo.CSV_DATE
    first, extra = seed_demo.ADD_ON_ORDERS[0], seed_demo.ADD_ON_REQUESTS[0]
    counts = Counter()
    for existing in sorted(CARGO_V1_CODES):
        with transaction.atomic():
            requests = {str(1061 + n): code for n, code in enumerate(sorted(CARGO_V1_CODES))
                        if rules[frozenset((existing, code))] != "ALLOW"}
            monkeypatch.setattr(seed_demo, "ADD_ON_ORDERS", [(*first[:-1], existing)])
            monkeypatch.setattr(seed_demo, "ADD_ON_REQUESTS", [
                (rid, *extra[1:-1], code) for rid, code in requests.items()
            ])
            # 실제 차량·요청 차종은 모두 냉장으로 일치시켜 DB 품목 쌍 거부만 시험한다.
            command.seed_add_ons(vehicle_type="COLD")
            client = login("g")
            trip = Trip.objects.get(driver_id="G")
            assert search(client, trip).data["offer_count"] == len(requests)
            offers = offers_of(client, trip)
            assert set(offers) == set(requests)
            for rid, added in requests.items():
                result = respond(client, offers[rid]["offer_id"])
                assert (result.status_code, result.data.get("code")) == (409, "INELIGIBLE"), (existing, added)
                counts[rules[frozenset((existing, added))]] += 1
            with connection.cursor() as cursor:
                cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
            trip.refresh_from_db()
            assert trip.current_route_revision == 1
            assert Assignment.objects.filter(trip=trip).count() == 1
            assert Contract.objects.filter(assignment__trip=trip).count() == 1
            assert not offers_of(client, trip)
            transaction.set_rollback(True)
    assert counts == {"REVIEW": 75, "DENY": 67}
    assert vetoes == {"CARGO_INCOMPATIBLE": 142}
