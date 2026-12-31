"""자동 배차의 내부 함수. 호출 한 번은 한 요청·한 차수·한 상차 시각이다."""

from collections import defaultdict
from datetime import timedelta
from decimal import Decimal, ROUND_HALF_UP

from pydantic import MISSING, ValidationError

from . import scoring
from .initial_load import load_reasons
from .io_types import Availability, Candidate, Evaluation, Result, RuleViolation, Run, Snapshot


class ContractError(ValueError):
    """잘못된 요청 전체를 중단한다. 원본 값이나 개인정보를 오류에 싣지 않는다."""

    def __init__(self, code, fields, details=()):
        self.code = code
        self.fields = fields
        self.details = list(details)
        super().__init__(f"{code} ({', '.join(fields)})")

    def as_dict(self):
        return {"error": {"code": self.code, "fields": self.fields, "details": self.details}}


def _minutes(delta):
    # 경계는 초까지 비교하고 점수·저장용으로만 소수 분을 내린다.
    return delta // timedelta(minutes=1)


def _check(batch: Evaluation, item: Availability, finish) -> Candidate:
    r, c = batch.request, item
    reasons = []
    if not c.accepting_calls:
        reasons.append("OFF_DUTY")
    if (c.origin_hub_id, c.destination_hub_id) != (r.origin_hub_id, r.destination_hub_id):
        reasons.append("ROUTE")
    if c.vehicle_type != r.required_type:
        reasons.append("TYPE")
    reasons.extend(load_reasons(
        weight_kg=r.weight_kg, volume_m3=r.volume_m3, cargo_sizes_m=r.cargo_sizes_m,
        capacity_kg=c.capacity_kg, capacity_volume_m3=c.capacity_volume_m3,
        cargo_bay_m=c.cargo_bay_m, fill_rate=c.volume_fill_rate,
    ))
    if c.deadhead_km is not None and c.deadhead_km > 30:
        reasons.append("DISTANCE_LIMIT")

    missing = (
        c.deadhead_km is None or c.approach_min is None or c.has_overlap is None
        or (c.driver_state == "DRIVING" and c.current_unload_at is None)
    )
    # 운송 중이면 접근 출발점은 마지막 하차지다. 이동 분은 서버가 그 지점에서 산출한다.
    ready = max(batch.evaluated_at, c.available_from, c.current_unload_at or c.available_from)
    if c.approach_min is not None and ready + timedelta(minutes=c.approach_min) > batch.pickup_at:
        reasons.append("TOO_EARLY")

    remaining = _minutes(c.available_to - finish)
    if not -(2**31) <= remaining < 2**31:
        raise OverflowError
    limit = min(c.available_to, r.delivery_deadline_at or c.available_to)
    if finish > limit:
        reasons.append("TOO_LATE")

    # 다음 상차까지의 이동 분을 모르면 예약 운행에 끼워 넣지 않는다.
    slack = _minutes(limit - finish)
    overlap = c.has_overlap
    if c.driver_state == "RESERVED" or c.next_pickup_at is not None:
        if c.next_pickup_at is None or c.transfer_min is None:
            missing = True
            slack = None
        else:
            depart = c.next_pickup_at - timedelta(minutes=c.transfer_min)
            overlap = overlap or finish > depart
            slack = min(slack, _minutes(depart - finish))
    if overlap:
        reasons.append("OVERLAP")
    if missing and "MISSING_DATA" not in reasons:
        reasons.append("MISSING_DATA")

    ratio = (Decimal(r.weight_kg) / c.capacity_kg).quantize(
        Decimal("0.000001"), rounding=ROUND_HALF_UP
    )
    return Candidate(
        run_id=batch.run_id, driver_id=c.driver_id, availability_id=c.availability_id,
        vehicle_id=c.vehicle_id, eligible=not reasons, reason_codes=reasons,
        driver_state=c.driver_state, deadhead_km=c.deadhead_km, approach_min=c.approach_min,
        remaining_min=remaining, load_ratio=float(ratio) if ratio < 1_000_000 else None,
        prefers_origin=c.prefers_origin, prefers_destination=c.prefers_destination,
        feature_snapshot=Snapshot(
            schema_version=batch.schema_version, purpose=batch.purpose, weight_kg=r.weight_kg,
            capacity_kg=c.capacity_kg, slack_min=slack, by_availability={},
        ),
        rank=None, score=None, grade=None, score_parts=None, recommend_reasons=[],
    )


def _choose_one(rows):
    """한 기사당 적격 근무 한 건. 모두 제외된 경우에도 사유를 덮어쓰지 않는다."""
    rows.sort(key=lambda row: row.availability_id)
    available = [row for row in rows if row.eligible]
    chosen = min(available, key=lambda row: (row.approach_min, row.availability_id)) if available else rows[0]
    chosen.feature_snapshot.by_availability = {r.availability_id: r.reason_codes for r in rows}
    if not available:
        chosen.reason_codes = list(dict.fromkeys(code for row in rows for code in row.reason_codes))
    return chosen


def _score(row):
    features = row.feature_snapshot
    result = scoring.score_candidate(
        driver_id=row.driver_id, state=row.driver_state, distance_km=row.deadhead_km,
        slack_min=features.slack_min, weight_kg=features.weight_kg,
        capacity_kg=features.capacity_kg, preference=row.prefers_destination,
        **({"prefers_origin": row.prefers_origin} if row.prefers_origin is not MISSING else {}),
    )
    if not result["eligible"]:
        # 두 단계의 조건 불일치를 장애로 간주해 거리순으로 되살리면 안 된다.
        raise RuntimeError("조건 검사와 점수 계산의 적격 여부 불일치")
    return Candidate.model_validate({
        **row.model_dump(),
        **{k: result[k] for k in ("score", "grade", "score_parts", "recommend_reasons")},
    })


def validate_input(schema, payload):
    """단건과 시간대 비교에서 입력 오류를 같은 형식으로 반환한다."""
    try:
        return schema.model_validate(payload)
    except ValidationError as exc:
        paths, details = [], []
        for error in exc.errors(include_input=False):
            loc = error["loc"]
            if error["type"] == "extra_forbidden":
                loc = (*loc[:-1], "<unknown>")
            paths.append(".".join(map(str, loc)) or "$")
            # 사용자 제공 값(예: 잘못된 날짜 문자열)을 메시지에 포함하지 않는다.
            cause = error.get("ctx", {}).get("error")
            details.append(str(cause) if isinstance(cause, RuleViolation) else error["type"])
        raise ContractError("INVALID_INPUT", paths, details) from None


def expected_unload_at(r, pickup_at):
    # SQL의 make_interval(mins => load_min + drive_min + unload_min)은 int4 합이다.
    duration = r.load_min + r.drive_min + r.unload_min
    if duration > 2_147_483_647:
        raise ContractError("TIME_RANGE", ["request.load_min", "request.drive_min", "request.unload_min"])
    try:
        return pickup_at + timedelta(minutes=duration)
    except OverflowError:
        raise ContractError("TIME_RANGE", ["request.latest_at"]) from None


def recommend(payload: dict) -> dict:
    """부작용 없는 내부 인터페이스. 정상 0명도 조회 한 건이다."""
    batch = validate_input(Evaluation, payload)
    r = batch.request
    groups = defaultdict(list)
    finish = expected_unload_at(r, batch.pickup_at)
    try:
        for item in batch.candidates:
            groups[item.driver_id].append(_check(batch, item, finish))
    except OverflowError:
        raise ContractError("TIME_RANGE", ["$"]) from None

    rows = [_choose_one(groups[key]) for key in sorted(groups)]
    valid = [row for row in rows if row.eligible]
    rejected = [row for row in rows if not row.eligible]
    regional = bool(rows) and rows[0].prefers_origin is not MISSING
    policy, version, fallback = "SCORE", scoring.REGION_VERSION if regional else scoring.MODEL_VERSION, None
    try:
        scored = [_score(row) for row in valid]
    except ArithmeticError:
        # 적격성은 이미 검증했다. 계산 중 실패 시 부분 점수는 전부 폐기한다.
        policy, version, fallback = "DISTANCE", None, "SCORE_UNAVAILABLE"
        scored = valid
    scored.sort(key=lambda row: (-(row.score or 0), row.deadhead_km, row.driver_id))
    for rank, row in enumerate(scored, 1):
        row.rank = rank

    run = Run(
        run_id=batch.run_id, request_id=r.request_id, revision=r.revision,
        pickup_at=batch.pickup_at, evaluated_at=batch.evaluated_at, match_mode=batch.match_mode,
        data_mode=batch.data_mode, policy=policy, model_version=version, fallback_reason=fallback,
        max_deadhead_km=30, eligible_count=len(scored),
    )
    return Result(
        schema_version=batch.schema_version, purpose=batch.purpose, expected_unload_at=finish,
        run=run, candidates=scored + rejected,
    ).model_dump(mode="json")


def to_db_rows(result: dict):
    """recommend 결과에서 SQL v0.5의 match_runs, match_candidates 열만 복사한다."""
    rows = []
    for item in result["candidates"]:
        row = item.copy()
        row["model_score"] = row.pop("score")
        rows.append(row)
    return result["run"].copy(), rows
