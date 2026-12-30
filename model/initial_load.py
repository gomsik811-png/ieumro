"""최초 배차 전용 적재 판정. 혼적은 구간별 적재량과 문 크기를 별도로 검사한다."""

from decimal import Decimal

DEFAULT_FILL_RATE = Decimal("0.8")


def _fits_bay(size, bay):
    # 높이는 유지하고 바닥에서만 회전한다. 길이와 너비를 서로 다른 방향으로 따로 맞출 수 없다.
    length, width, height = size
    box_length, box_width, box_height = bay
    return height <= box_height and (
        (length <= box_length and width <= box_width)
        or (length <= box_width and width <= box_length)
    )


def load_reasons(*, weight_kg, volume_m3, cargo_sizes_m, capacity_kg, capacity_volume_m3,
                 cargo_bay_m, fill_rate):
    """총중량·총부피는 수량이 이미 반영된 값이다. 치수는 품목마다 한 개의 세 변(m)이다."""
    rate = Decimal(str(fill_rate))
    if not rate.is_finite() or not 0 < rate <= 1:
        raise ValueError("적재율은 0보다 크고 1 이하여야 합니다.")
    too_big = volume_m3 is not None and capacity_volume_m3 is not None and (
        Decimal(str(volume_m3)) > Decimal(str(capacity_volume_m3)) * rate
    )
    reasons = []
    if weight_kg > capacity_kg or too_big:
        reasons.append("CAPACITY")
    missing = volume_m3 is not None and capacity_volume_m3 is None
    if cargo_sizes_m:
        if cargo_bay_m is None or None in cargo_bay_m:
            missing = True
        elif not all(_fits_bay(item, cargo_bay_m) for item in cargo_sizes_m):
            reasons.append("CARGO_DIMENSIONS")
        if volume_m3 is None:
            missing = True
    if missing:
        reasons.append("MISSING_DATA")
    return reasons
