"""#31 검토용 적재 판정. 배차·수락·DB 저장에는 연결하지 않는다."""

from decimal import Decimal, InvalidOperation

EMPTY_DIMENSIONS = (None, None, None)


def _positive(value):
    if value is None:
        return None
    try:
        number = Decimal(str(value))
    except InvalidOperation as exc:
        raise ValueError("적재 수치는 양의 유한 숫자여야 합니다.") from exc
    if not number.is_finite() or number <= 0:
        raise ValueError("적재 수치는 양의 유한 숫자여야 합니다.")
    return number


def dimension_limits(item, bay, *, door=None, rotate_floor=False):
    """장변·단변은 바닥에서만 회전 가능. 출입구에는 같은 방향으로 통과한다."""
    length, width, height = map(_positive, item)
    bay_length, bay_width, bay_height = map(_positive, bay)
    door_width, door_height = map(_positive, door) if door is not None else (None, None)
    orientations = [(length, width)]
    if rotate_floor:
        orientations.append((width, length))
    comparisons = []
    for l, w in orientations:
        pairs = [(l, bay_length), (w, bay_width), (height, bay_height)]
        if door is not None:
            pairs.extend([(w, door_width), (height, door_height)])
        comparisons.append(pairs)
    missing = any(a is None or b is None for a, b in comparisons[0])
    exceeds = all(any(a > b for a, b in pairs if a is not None and b is not None)
                  for pairs in comparisons)
    return missing, exceeds


def fit_reasons(volume, capacity, items, bay=EMPTY_DIMENSIONS, *,
                utilization, rotate_floor, door=None):
    """단위: m, m³. 항목 치수는 1개 기준, volume은 수량을 반영한 합계."""
    limit_ratio = _positive(utilization)
    if limit_ratio is None or limit_ratio > 1:
        raise ValueError("적재율은 0보다 크고 1 이하여야 합니다.")
    volume, capacity = _positive(volume), _positive(capacity)
    reasons = []
    missing = volume is not None and capacity is None
    if volume is not None and capacity is not None and volume > capacity * limit_ratio:
        reasons.append("CAPACITY")

    exceeds = False
    for dims in items:
        if all(d is None for d in dims):
            continue  # #34: 부피만 직접 입력하는 기존 경로 허용.
        incomplete, over = dimension_limits(dims, bay, door=door, rotate_floor=rotate_floor)
        missing |= incomplete
        exceeds |= over
    if exceeds:
        reasons.append("CARGO_DIMENSIONS")
    if missing:
        reasons.append("MISSING_DATA")
    return reasons
