"""한 운행의 추가 요청을 한 건씩 독립적으로 계산한다. 배차와 예약은 변경하지 않는다."""

from decimal import Decimal, ROUND_HALF_UP
from itertools import combinations, product

from .cargo_vehicle import vehicle_type_matches
from .consolidation_route import MINUTE, Issues, locate, replay
from .consolidation_types import MAX_WON, Batch, demo_source
from .recommendation import ContractError, validate_input


# 0011의 버전별 코드 범위만 고정한다. 실제 쌍별 판정은 매번 서버가 읽은 규칙을 쓴다.
CARGO_V1_CODES = frozenset({
    "AMBIENT_FOOD", "PRODUCE", "CHILLED_FOOD", "FROZEN_FOOD", "SEAFOOD",
    "GENERAL", "APPLIANCE", "FURNITURE", "MACHINERY", "BUILDING",
    "FEED_FERTILIZER", "CHEMICAL", "HAZARDOUS", "OTHER",
})


class _CargoRules:
    """품목 키를 조회 단위로 정한다. 명시적으로 비운 코드에 품명을 대신 넣지 않는다."""

    def __init__(self, batch):
        self.version = batch.rule_version
        self.decisions = {r.pair: r.decision for r in batch.rules}
        self.explicit = any("category_code" in i.model_fields_set
                            for o in batch.trip.orders + batch.requests for i in o.items)
        self.field = ("category_code" if self.explicit or (self.version or "").startswith("CARGO-")
                      else "cargo_category")

    def key(self, item):
        if self.version == "CARGO-v1":
            # 기존 혼적 API는 모든 품목의 cargo_category 자리에 category_id만 전달한다.
            code = item.category_code if self.explicit else item.cargo_category
            return code if code in CARGO_V1_CODES else None
        # 명시적인 코드가 있는 입력에는 버전 미확인·구버전 품명 규칙을 적용하지 않는다.
        return None if self.field == "category_code" else item.cargo_category

    def decision(self, x, y):
        if x is None or y is None:
            return "REVIEW"
        return self.decisions.get(tuple(sorted((x, y))), "REVIEW")


def _state(batch, issues):
    t = batch.trip
    if t.status != "PLANNED" or t.has_loaded_event or batch.evaluated_at > t.start_at:
        issues.add("TRIP_STARTED", "출발 전 운행에서만 혼적을 조회할 수 있습니다.")
    if t.approval_status != "APPROVED" or not t.accepting_calls:
        issues.add("OFF_DUTY", "기사 승인 상태와 콜 수신 설정을 확인하세요.")
    if any(o.revision != o.current_revision or o.status != "ASSIGNED" for o in t.orders):
        issues.add("STALE_ROUTE", "기존 주문의 상태 또는 차수가 바뀌었습니다.")
    if any(s.segment_min is None for s in t.segments):
        issues.add("ROUTE_UNAVAILABLE", "이동 시간이 없는 구간이 있습니다.")
    if any(s.segment_km is None for s in t.segments):
        issues.review("확정 경로 저장에 필요한 구간 거리를 확인해 주세요.")
    if t.capacity_volume_m3 is None:
        issues.review("차량의 적재 가능 부피를 확인해 주세요.")
    if batch.rule_version is None:
        issues.review("화물 호환 규칙의 버전을 확인해 주세요.")


def _cargo(trip, order, issues, rules):
    rid = order.request_id
    if not order.allow_consolidation:
        issues.add("CONSOLIDATION_NOT_ALLOWED", f"{rid}번 화주의 혼적 동의가 없습니다.", request_id=rid)
    if not vehicle_type_matches(order.required_type, [rules.key(i) for i in order.items],
                                vehicle_type=trip.vehicle_type):
        issues.add("VEHICLE_TYPE", f"{rid}번이 요구하는 차종과 다릅니다.", request_id=rid)
    if not order.items:
        issues.review(f"{rid}번의 품목 확인이 필요합니다.", request_id=rid, field=rules.field)
    elif order.volume_m3 is None or any(i.volume_m3 is None for i in order.items):
        issues.review(f"{rid}번의 품목과 부피 확인이 필요합니다.", request_id=rid)
    for n, i in enumerate(order.items, 1):
        info = dict(request_id=rid, item_seq=n)
        key = rules.key(i)
        if key is None:
            issues.review(f"{rid}번 품목의 종류 코드와 규칙 버전을 확인해 주세요.", field=rules.field, **info)
        elif rules.version == "CARGO-v1" and key == "HAZARDOUS":
            # 독차 조건은 두 주문의 적재 구간이 떨어져 있어도 적용한다.
            issues.add("CARGO_INCOMPATIBLE", f"{rid}번 위험물은 독차 운송만 가능합니다.", **info)
        limits = [(i.length_m, trip.cargo_bay_length_m), (i.width_m, trip.cargo_bay_width_m),
                  (i.height_m, trip.cargo_bay_height_m), (i.width_m, trip.door_width_m),
                  (i.height_m, trip.door_height_m)]
        if any(a is None or b is None for a, b in limits):
            issues.review(f"{rid}번 품목·적재함·출입구의 치수가 불완전합니다.", **info)
        if any(a > b for a, b in limits if a is not None and b is not None):
            issues.add("CARGO_DIMENSIONS", f"{rid}번 품목이 적재함 또는 출입구보다 큽니다.", **info)
        if i.mixing_restriction:
            issues.review(f"{rid}번 품목에 별도의 혼적 제한 문구가 있습니다.", field="mixing_restriction", **info)
        if i.min_temp_c is not None or i.max_temp_c is not None:
            temp = trip.temperature_c
            if temp is None:
                issues.review(f"{rid}번의 운송 온도를 확인해야 합니다.", field="temperature_c", **info)
            elif ((i.min_temp_c is not None and temp < i.min_temp_c)
                  or (i.max_temp_c is not None and temp > i.max_temp_c)):
                issues.add("CARGO_INCOMPATIBLE", f"{rid}번의 허용 온도 범위를 벗어납니다.", **info)


def _compatibility(legs, rules, issues):
    for first, second in combinations(legs, 2):
        if max(first.start, second.start) >= min(first.end, second.end):
            continue  # 같은 방문에서 내리고 싣는 두 주문은 겹치지 않는다.
        a, b = first.order, second.order
        names = f"{a.request_id}번과 {b.request_id}번"
        cat_a = {rules.key(i) for i in a.items} or {None}
        cat_b = {rules.key(i) for i in b.items} or {None}
        decisions = {rules.decision(x, y) for x, y in product(cat_a, cat_b)}
        info = dict(request_ids=[a.request_id, b.request_id],
                    segment_seq=max(first.start, second.start) + 1)
        if "DENY" in decisions:
            issues.add("CARGO_INCOMPATIBLE", f"{names}은 함께 실을 수 없습니다.", **info)
        if "REVIEW" in decisions:
            issues.review(f"{names}의 화물 분류 조합을 확인해 주세요.", field=rules.field, **info)


def _cost(batch, r, issues):
    # 예전 입력의 포괄 비용과 세부 합계는 같은 금액이다. 중개 수수료와 화주 승인 비용은 별도다.
    total = r.additional_cost_krw
    parts = r.operating_costs
    if parts is not None:
        if parts.fuel_krw is None or parts.toll_krw is None or parts.other_krw is None:
            issues.review("추가 유류비·통행료·기타 운행비를 모두 확인해 주세요.", field="operating_costs")
            return None
        subtotal = parts.fuel_krw + parts.toll_krw + parts.other_krw
        if subtotal > MAX_WON:
            issues.review("운행비 합계가 저장할 수 있는 범위를 넘습니다.", field="operating_costs")
            return None
        if total is not None and total != subtotal:
            issues.review("운행비 총액이 항목별 합계와 다릅니다.", field="additional_cost_krw")
            return None
        total = subtotal
    if (total is None or not r.cost_source or r.cost_calculated_at is None
            or r.cost_calculated_at > batch.evaluated_at
            or (r.data_mode == "REAL" and demo_source(r.cost_source))):
        issues.review("추가 운행비와 산정 근거·시각을 확인해 주세요.", field="additional_cost_krw")
        return None
    return total


def _minimum(values):
    values = list(values)
    return None if None in values else min(values)


def _gain(trip, leg):
    if any(s.segment_km is None for s in trip.segments):
        return None
    lengths = [Decimal(str(s.segment_km)) for s in trip.segments]
    if not sum(lengths):
        return None
    kg_km = sum(lengths[leg.start:leg.end]) * leg.order.weight_kg
    ratio = kg_km / (sum(lengths) * trip.capacity_kg)
    rounded = ratio.quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)
    return float(rounded) if rounded < 100 else None  # DB numeric(8,6). 초과 중량은 구간에 남긴다.


def _remaining(segments, field):
    # 이미 한도를 넘은 잘못된 기준 운행은 구간에 진단값을 남기고 DB의 음수 잔여량은 피한다.
    value = _minimum(s[field] for s in segments)
    return value if value is not None and value >= 0 else None


def _db_minutes(value):
    if value is not None and not -(2**31) <= value < 2**31:
        raise OverflowError
    return value


def _candidate(batch, request, legs, baseline, common, rules):
    trip, r = batch.trip, request
    issues = Issues(common)
    if r.status != "OPEN":
        code = "ALREADY_OFFERING" if r.status == "OFFERING" else "STALE_REQUEST"
        issues.add(code, "현재 모집 중인 요청만 추가할 수 있습니다.")
    if r.revision != r.current_revision:
        issues.add("STALE_REQUEST", "요청이 수정되었습니다. 최신 조건으로 다시 조회하세요.")
    if not max(batch.evaluated_at, trip.available_from) <= r.selected_pickup_at <= trip.available_to:
        issues.add("TIME_WINDOW", "선택한 상차 시각이 이미 지났거나 근무 범위 밖입니다.")
    _cargo(trip, r, issues, rules)
    leg = locate(trip, r, issues)
    if r.delivery_deadline_at is None and (not leg or not baseline):
        issues.review(f"{r.request_id}번 배송 마감이 없습니다.", request_id=r.request_id)
    if r.fare_krw is None:
        issues.review("운임이 정해지지 않았습니다.", field="fare_krw")
    cost = _cost(batch, r, issues)
    profit = r.fare_krw - cost if cost is not None and r.fare_krw is not None else None
    run_id = f"add:{batch.batch_id}:{r.request_id}"
    result = dict(
        run_id=run_id, route_candidate_id=f"route:{run_id}", request_id=r.request_id, revision=r.revision,
        driver_id=trip.driver_id, vehicle_id=trip.vehicle_id, trip_id=trip.trip_id,
        base_route_revision=trip.current_route_revision, evaluated_at=batch.evaluated_at.isoformat(),
        route_source=trip.route_source, rule_version=batch.rule_version, pickup_at=r.selected_pickup_at.isoformat(),
        additional_fare_krw=r.fare_krw, additional_cost_krw=cost, additional_profit_krw=profit,
        operating_costs=r.operating_costs.model_dump() if cost is not None and r.operating_costs else None,
        cost_source=r.cost_source, cost_calculated_at=r.cost_calculated_at.isoformat() if r.cost_calculated_at else None,
        match_type=leg.match_type(trip) if leg else ("REVERSE_DIRECTION" if "REVERSE_DIRECTION" in issues.codes else None),
        proposed_stops=[], proposed_segments=[], detour_km=None, detour_min=None, empty_delta_min=None,
        remaining_capacity_kg=None, remaining_volume_m3=None, delivery_slack_min=None,
        cargo_compatible=None, load_factor_gain=None, route_overlap_ratio=None, rank=None,
    )
    if leg and baseline:
        _compatibility(legs + [leg], rules, issues)
        plan = replay(trip, legs + [leg], issues)
        before = baseline.segments[leg.start:leg.end]
        compatible = not {"CARGO_INCOMPATIBLE", "VEHICLE_TYPE", "CARGO_DIMENSIONS"}.intersection(issues.codes)
        if compatible and (batch.rule_version is None or any(
                i.get("field") in {"category_code", "cargo_category", "temperature_c", "mixing_restriction"}
                for i in issues)):
            compatible = None
        extra = plan.finish - baseline.finish
        result.update(
            proposed_stops=plan.stops, proposed_segments=plan.segments, cargo_compatible=compatible,
            detour_km=0, detour_min=_db_minutes(-(-extra // MINUTE)),
            # 방문 순서가 고정이므로 새 화물이 채운 빈 구간만큼 공차 주행이 줄어든다.
            # 상하차·대기 시간이나 마지막 방문 이후의 미정 복귀는 세지 않는다.
            empty_delta_min=_db_minutes(-sum(s["segment_min"] for s in before if not s["request_ids"])),
            remaining_capacity_kg=_remaining(before, "remaining_capacity_kg"),
            remaining_volume_m3=_remaining(before, "remaining_volume_m3"),
            delivery_slack_min=_db_minutes(_minimum(plan.slack[o.request_id] for o in trip.orders)),
            load_factor_gain=_gain(trip, leg),
        )
    issues.sort(key=lambda i: i["code"] == "REVIEW_REQUIRED")
    return dict(result, eligible=not issues, reason_codes=issues.codes, issues=list(issues))


def _evaluate(batch):
    t = batch.trip
    issues = Issues()
    rules = _CargoRules(batch)
    _state(batch, issues)
    legs = []
    for order in t.orders:
        _cargo(t, order, issues, rules)
        leg = locate(t, order, issues)
        if not leg:
            raise ContractError("INVALID_BASE_ROUTE", ["trip.orders", "trip.stops"])
        legs.append(leg)
    baseline = None
    if all(s.segment_min is not None for s in t.segments):
        baseline = replay(t, legs, Issues())
    rows = [_candidate(batch, r, legs, baseline, issues, rules) for r in batch.requests]
    ranked = sorted((row for row in rows if row["eligible"]),
                    key=lambda row: (-row["additional_profit_krw"], row["empty_delta_min"],
                                     row["detour_min"], row["request_id"]))
    for rank, row in enumerate(ranked, 1):
        row["rank"] = rank
    return dict(
        batch_id=batch.batch_id, evaluated_at=batch.evaluated_at.isoformat(), data_mode=t.data_mode,
        match_mode="ADD_ON", policy="ADDITIONAL_PROFIT", trip_id=t.trip_id, driver_id=t.driver_id,
        vehicle_id=t.vehicle_id, base_route_revision=t.current_route_revision,
        baseline=dict(stops=baseline.stops, segments=baseline.segments) if baseline else None,
        ranked_request_ids=[row["request_id"] for row in ranked], candidates=rows,
    )


def evaluate_add_ons(payload: dict) -> dict:
    """서버에서 읽은 동일 시점의 운행·요청·비용을 검사한다. 출력은 내부 검증용이다."""
    batch = validate_input(Batch, payload)
    try:
        return _evaluate(batch)
    except OverflowError:
        raise ContractError("TIME_RANGE", ["trip", "requests"]) from None


def recheck_add_on(payload: dict, *, trip_id: str, base_route_revision: int,
                   request_id: str, revision: int) -> dict:
    """잠금 후 다시 읽은 최신 입력 한 건을 재검사한다. 과거 결과의 eligible은 받지 않는다."""
    current = evaluate_add_ons(payload)
    if (current["trip_id"] != trip_id or type(base_route_revision) is not int
            or current["base_route_revision"] != base_route_revision):
        raise ContractError("STALE_ROUTE", ["trip.current_route_revision"])
    row = next((r for r in current["candidates"] if r["request_id"] == request_id), None)
    if row is None or type(revision) is not int or row["revision"] != revision:
        raise ContractError("STALE_REQUEST", ["requests"])
    return row
