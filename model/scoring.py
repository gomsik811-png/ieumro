"""score-v1.1 및 score-v1.2. 승인·콜 받기·구간·차종·도착 가능 여부 등을 통과한 후보만 입력한다.

운행 기록에서 상태와 여유 시간을 구하는 일은 호출자가 맡는다. 혼적의 weight_kg는
추가 적재 후 가장 무거운 구간의 중량이다. DB 접근과 실제 수락 처리는 여기서 하지 않는다.
"""

from decimal import Decimal, InvalidOperation, ROUND_HALF_UP, localcontext


MODEL_VERSION = "score-v1.1"
REGION_VERSION = "score-v1.2"
_UNSET = object()
STATES = {
    "EMPTY": (40, "빈 차"),
    "RESERVED": (25, "예약 있음"),
    "CONSOLIDATION": (20, "혼적"),
    "DRIVING": (10, "운송 중"),
}
# 같은 비율이면 이 순서로 추천 이유를 고른다.
WEIGHTS = {"state": 40, "distance": 25, "slack": 20, "load": 5, "preference": 10}
GRADE_SECONDS = {"A": 60, "B": 120, "C": 0}


def _number(value):
    try:
        result = Decimal(str(value))
    except InvalidOperation:
        return None
    return result if result.is_finite() else None


def _preference(origin, destination):
    if origin is _UNSET:
        return (5 if destination is None else 10 if destination else 0), "선호 도착지"
    if origin is None:
        return 5, ""
    if origin and destination:
        return 10, "선호 상·하차지"
    if origin or destination:
        return Decimal("7.5"), "선호 상차지" if origin else "선호 하차지"
    return 0, ""


def score_candidate(driver_id=None, state=None, distance_km=None, slack_min=None,
                    weight_kg=None, capacity_kg=None, preference=None, *, prefers_origin=_UNSET):
    """preference는 하차지 선호다. 상차지 선호를 명시한 호출만 지역 점수식을 쓴다."""
    regional = prefers_origin is not _UNSET
    result = {
        "driver_id": driver_id, "eligible": False, "reason_codes": [],
        "driver_state": state, "score": None, "grade": None, "rank": None,
        "score_parts": {}, "recommend_reasons": [],
        "model_version": REGION_VERSION if regional else MODEL_VERSION,
    }
    errors = result["reason_codes"]
    if regional and not (
        (prefers_origin is None and preference is None)
        or (isinstance(prefers_origin, bool) and isinstance(preference, bool))
    ):
        errors.append("INVALID_INPUT")
        return result
    distance, slack, weight, capacity = map(
        _number, (distance_km, slack_min, weight_kg, capacity_kg)
    )
    if (driver_id is None or not str(driver_id).strip() or state not in STATES
            or None in (distance, slack, weight, capacity)
            or distance < 0 or weight <= 0 or capacity <= 0
            or (preference is not None and not isinstance(preference, bool))):
        errors.append("MISSING_DATA")
        return result
    if distance > 30 and state != "CONSOLIDATION":
        errors.append("DISTANCE_LIMIT")
    if slack < 0:
        errors.append("TOO_LATE")
    if weight > capacity:
        errors.append("SEGMENT_CAPACITY" if state == "CONSOLIDATION" else "CAPACITY")
    if errors:
        return result

    state_points, state_label = STATES[state]
    preference_points, preference_label = _preference(prefers_origin, preference)
    with localcontext() as ctx:
        ctx.prec = 40
        # 30, 120, 적재 한도의 공통 분모를 쓰면 1/3 같은 항목을 더하기 전에
        # 자르지 않아 69.95처럼 반올림 경계에 정확히 놓인 합계를 보존할 수 있다.
        denominator = 120 * capacity
        ratios = {
            "state": state_points * denominator / 40,
            "distance": max(0, 30 - distance) * 4 * capacity,
            "slack": min(slack, 120) * capacity,
            "load": weight * 120,
            "preference": preference_points * denominator / 10,
        }
        points = {key: ratios[key] * maximum for key, maximum in WEIGHTS.items()}
        total = (sum(points.values()) / denominator).quantize(
            Decimal("0.1"), rounding=ROUND_HALF_UP
        )
        labels = {
            "state": state_label,
            "distance": f"상차지 {distance.normalize():f}km",
            "slack": f"운송 후 여유 {slack.normalize():f}분",
            "load": f"적재율 {(100 * weight / capacity).quantize(Decimal('0.1'), rounding=ROUND_HALF_UP).normalize():f}%",
            "preference": preference_label,
        }
        reasons = [
            labels[key] for key in sorted(WEIGHTS, key=ratios.get, reverse=True)
            if ratios[key] * 10 >= denominator * 7
        ]
        result.update(
            eligible=True, score=float(total),
            grade="A" if total >= 70 else "B" if total >= 40 else "C",
            score_parts={key: float(value / denominator) for key, value in points.items()},
            recommend_reasons=reasons[:2],
        )
    return result


def rank_candidates(candidates):
    """입력 사전 목록에서 기사당 최선의 방식만 고른다. 제외자는 끝에 순위 없이 둔다."""
    best = {}
    excluded = {}
    version = None
    for candidate in candidates:
        row = score_candidate(**candidate)
        if version is not None and version != row["model_version"]:
            raise ValueError("INVALID_INPUT: 같은 순위에 서로 다른 점수식을 섞을 수 없음")
        version = row["model_version"]
        driver_id = row["driver_id"]
        if not row["eligible"]:
            excluded[driver_id] = row
            continue
        # 예약 운행과 혼적이 동점이면 별도 운행을 우선한다.
        priority = (row["score"], row["driver_state"] != "CONSOLIDATION")
        if driver_id not in best or priority > best[driver_id][0]:
            best[driver_id] = (priority, _number(candidate["distance_km"]), row)

    def order(item):
        _, distance, row = item
        return -row["score"], distance, row["driver_id"]

    ranked = []
    for rank, (_, _, row) in enumerate(sorted(best.values(), key=order), start=1):
        ranked.append({**row, "rank": rank})
    return ranked + [row for key, row in excluded.items() if key not in best]


def opening_offsets(grades):
    """첫 공개부터 경과한 초. 비어 있는 등급에 배정한 대기 시간은 건너뛴다."""
    present = set(grades)
    offsets = {}
    elapsed = 0
    for grade, seconds in GRADE_SECONDS.items():
        if grade in present:
            offsets[grade] = elapsed
            elapsed += seconds
    return offsets


def advance_after_rejections(offsets, elapsed_sec):
    """공개된 기사가 모두 거절했을 때 다음 등급과 그 이후 일정을 함께 앞당긴다."""
    pending = [start for start in offsets.values() if start > elapsed_sec]
    advance = min(pending) - elapsed_sec if pending else 0
    return {grade: start - advance if start > elapsed_sec else start
            for grade, start in offsets.items()}


def offer_block_reason(elapsed_sec, open_sec, expiry_sec=600):
    """공개 시간만 검사한다. 첫 공개 기준 10분의 공통 만료는 설계 초안의 제안값이다."""
    if elapsed_sec >= expiry_sec:
        return "EXPIRED"
    if elapsed_sec < open_sec:
        return "NOT_OPEN"
    return None
