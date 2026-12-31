"""자동 배차 미리보기. 요청과 기사 상태는 읽기만 하고 제안을 만들지 않는다."""

from collections import Counter
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Literal

from pydantic import MISSING, model_validator

from .io_types import Mode, Record, Request, RunID, ScoreVersion, Time, Version
from .service_ranking import public_ranking, rank_for_service
from .recommendation import ContractError, expected_unload_at, recommend, validate_input


class Preview(Record):
    schema_version: Version
    preview_id: RunID
    match_mode: Literal["INITIAL"]
    data_mode: Mode
    evaluated_at: Time
    request: Request
    score_version: ScoreVersion | MISSING = MISSING

    @model_validator(mode="after")
    def check_window(self):
        self.request.check_selection()
        return self


# 설명을 한 가지로 줄일 때만 적용한다. 근무별 모든 사유와 점수는 그대로 둔다.
REASONS = (
    "ROUTE", "TYPE", "CAPACITY", "CARGO_DIMENSIONS", "CARGO_PLACEMENT_REVIEW", "OFF_DUTY", "DISTANCE_LIMIT",
    "MISSING_DATA", "TOO_EARLY", "TOO_LATE", "OVERLAP",
)


def primary_reason(candidate):
    """가장 많은 단계를 통과한 근무를 기준으로 첫 실패 원인을 표시한다."""
    if candidate["eligible"]:
        return None
    shifts = candidate["feature_snapshot"]["by_availability"].values()
    # 다른 노선과 같은 노선이 섞인 경우 같은 노선의 근무가 항상 우선한다.
    first_failures = (min(codes, key=REASONS.index) for codes in shifts)
    return max(first_failures, key=REASONS.index)


def _summary(result, previous):
    candidates = result["candidates"]
    passed = {c["driver_id"] for c in candidates if c["eligible"]}
    primary = {c["driver_id"]: primary_reason(c) for c in candidates}
    counts = Counter(code for code in primary.values() if code is not None)
    return passed, {
        "result": result,  # 기존 to_db_rows()에 전달 가능한 단건 결과
        "added_ids": sorted(passed - previous) if previous is not None else [],
        "lost_ids": sorted(previous - passed) if previous is not None else [],
        "primary_by_driver": primary,
        "excluded_counts": dict(counts),
    }


MAX_SLOTS = 96
DEFAULT_STEP_MIN = 30


def slot_count(preferred_at, latest_at, step_min=DEFAULT_STEP_MIN):
    """양 끝을 포함해 실제 비교할 상차 시각 수. 간격 밖 끝 시각은 추가하지 않는다."""
    if type(step_min) is not int or step_min < 1:
        raise ValueError("상차 간격은 양의 정수여야 합니다.")
    return (latest_at - preferred_at) // timedelta(minutes=step_min) + 1


def compare_slots(payload: dict, lookup: Callable[[datetime, datetime], list[dict]],
                  *, max_slots: int = MAX_SLOTS, route_km=None, driver_ranking=None) -> dict:
    """같은 기준 시점에서 상차·하차별 근무와 충돌을 조회한다. 조회 실패는 전파한다."""
    preview = validate_input(Preview, payload)
    r = preview.request
    step = timedelta(minutes=r.step_min)
    count = slot_count(r.preferred_at, r.latest_at, r.step_min)
    if type(max_slots) is not int or max_slots < 1:
        raise ValueError("max_slots는 양의 정수여야 합니다.")
    if count > max_slots:
        raise ContractError("TOO_MANY_SLOTS", ["request.latest_at", "request.step_min"])
    # 끝 시각까지 계산 가능한지 조회 전에 확인한다. 간격 밖의 종료 시각은 추가하지 않는다.
    try:
        last = r.preferred_at + (count - 1) * step
    except OverflowError:
        raise ContractError("TIME_RANGE", ["request.latest_at"]) from None
    expected_unload_at(r, last)
    base = preview.model_dump(mode="json", exclude={"preview_id"})
    slots = []
    previous = None
    for index in range(count):
        pickup = r.preferred_at + index * step
        finish = expected_unload_at(r, pickup)
        candidates = lookup(pickup, finish)
        if candidates is None:
            raise ContractError("LOOKUP_UNAVAILABLE", ["candidates"])
        result = recommend({
            **base, "purpose": "PREVIEW", "run_id": f"{preview.preview_id}-{index + 1}",
            "pickup_at": pickup.isoformat(), "candidates": candidates,
        })
        if driver_ranking is not None:
            rank_for_service(result, route_km=route_km, fare_krw=r.fare_krw, enabled=driver_ranking)
        previous, summary = _summary(result, previous)
        slots.append(summary)
    return {
        "preview_id": preview.preview_id, "request_id": r.request_id, "revision": r.revision,
        "selected_pickup_at": base["request"]["selected_pickup_at"],
        "evaluated_at": base["evaluated_at"], "slots": slots,
    }


def _leading_reasons(slot):
    """후보 0명일 때 같은 방향의 기사들 중 최빈 사유를 보여 준다. 동률은 기존 검사 순서로 한 가지만 반환."""
    if slot["result"]["run"]["eligible_count"]:
        return []
    counts = slot["excluded_counts"]
    most = max((n for key, n in counts.items() if key != "ROUTE"), default=0)
    if not most:
        return ["ROUTE"] if counts else []
    return [next(code for code in REASONS if code != "ROUTE" and counts.get(code) == most)]


def shipper_preview(comparison: dict) -> dict:
    """화주용 허용 필드만 복사한다. 조회 결과로 상차 시각을 자동 선택하지 않는다."""
    rows = []
    for slot in comparison["slots"]:
        result = slot["result"]
        rows.append({
            "pickup_at": result["run"]["pickup_at"],
            "expected_unload_at": result["expected_unload_at"],
            "eligible_count": result["run"]["eligible_count"],
            "reason_codes": _leading_reasons(slot),
        })
        ranking = public_ranking(result)
        if ranking is not None:
            rows[-1]["ranking"] = ranking
    return {
        "request_id": comparison["request_id"], "revision": comparison["revision"],
        "evaluated_at": comparison["evaluated_at"],
        "selected_pickup_at": comparison["selected_pickup_at"], "slots": rows,
    }
