"""최초 배차의 중량·부피·단품 치수 및 수량별 보수적인 배치 판정."""

from decimal import Decimal
from functools import lru_cache
from itertools import combinations_with_replacement

DEFAULT_FILL_RATE = Decimal("0.8")
MAX_STRIPS = 512
MAX_SHELF_BOXES = 256
MAX_GROUPS_FOR_PAIR_PROOF = 64


def _orientations(size, bay):
    length, width, height = size
    box_length, box_width, box_height = bay
    if height > box_height:
        return ()
    # 높이를 유지하고 바닥에서만 90도 회전한다.
    return tuple(sorted({(x, y) for x, y in ((length, width), (width, length))
                         if x <= box_length and y <= box_width}))


def _fits_bay(size, bay):
    return bool(_orientations(size, bay))


def _uniform_strips(size, quantity, bay):
    """동일 규격 화물을 바닥에 놓을 수 있는 구체적인 행 배치를 찾는다.

    한 행 안에는 같은 방향의 화물을 넣고, 행 사이에 다른 방향을 섞을 수 있다.
    길이와 너비 방향을 바꿔 각각 검사한다. 제한을 넘으면 보장하지 않는다.
    """
    length, width, _ = size
    for L, W in (bay[:2], bay[:2][::-1]):
        first = int(L // length)
        second = int(L // width)
        r1, r2 = int(W // width), int(W // length)
        if max(first * r1, second * r2) >= quantity:
            return True
        # 혼합 행의 개수를 두 방향으로 제한해 검사한다. 계산량은 각 513회 이하.
        for a in range(1, min(r1, quantity, MAX_STRIPS) + 1):
            if a * first + int((W - a * width) // length) * second >= quantity:
                return True
        for b in range(1, min(r2, quantity, MAX_STRIPS) + 1):
            if b * second + int((W - b * length) // width) * first >= quantity:
                return True
    return False


def _shelf_fit(groups, bay):
    """혼합 품목은 겹치지 않는 바닥 행에 순서대로 배치해 성공만 증명한다."""
    if sum(n for _, n in groups) > MAX_SHELF_BOXES:
        return False
    sizes = [size for size, n in groups for _ in range(n)]
    sizes.sort(key=lambda s: (s[0] * s[1], max(s[:2]), min(s[:2]), s[2]), reverse=True)
    for L, W in (bay[:2], bay[:2][::-1]):
        shelves = []  # [행의 세로 폭, 남은 가로 길이]
        remaining_width = W
        for size in sizes:
            options = _orientations(size, (L, W, bay[2]))
            placed = False
            for shelf in shelves:
                possible = [(x, y) for x, y in options if x <= shelf[1] and y <= shelf[0]]
                if possible:
                    x, _ = max(possible)
                    shelf[1] -= x
                    placed = True
                    break
            if not placed:
                possible = [(x, y) for x, y in options if y <= remaining_width]
                if not possible:
                    break
                x, y = min(possible, key=lambda xy: (xy[1], -xy[0]))
                shelves.append([y, L - x])
                remaining_width -= y
        else:
            return True
    return False


def _proven_impossible(groups, bay):
    """적층을 허용한다고 가정해도 불가능한 경우만 판정한다.

    높이 합이 차량 높이를 초과하는 두 포장은 수직 분리가 불가능하다.
    두 포장의 가능한 바닥 방향 조합 어느 쪽도 가로 또는 세로로 분리할 수 없으면
    두 포장이 같은 적재함에 들어가는 것은 불가능하다.
    """
    L, W, H = bay
    # 높이 합이 반드시 겹치는 큰 포장들의 바닥 면적은 서로 겹칠 수 없다.
    tall_area = sum(s[0] * s[1] * n for s, n in groups if 2 * s[2] > H)
    if tall_area > L * W:
        return True
    if len(groups) <= MAX_GROUPS_FOR_PAIR_PROOF:
        for (a, na), (b, nb) in combinations_with_replacement(groups, 2):
            if a == b and na < 2:  # 같은 규격 그룹에서 실제 두 개가 있는지 본다.
                continue
            if a[2] + b[2] <= H:
                continue
            if not any(
                ax + bx <= L or ay + by <= W
                for ax, ay in _orientations(a, bay)
                for bx, by in _orientations(b, bay)
            ):
                return True
    return False


@lru_cache(maxsize=2048)
def _placement(groups, bay):
    if all(_fits_bay(size, bay) for size, _ in groups):
        if len(groups) == 1 and _uniform_strips(*groups[0], bay):
            return "FIT"
        if _proven_impossible(groups, bay):
            return "IMPOSSIBLE"
        if _shelf_fit(groups, bay):
            return "FIT"
        # 적층, 복합 배열, 계산 제한 등은 팀의 별도 배치 확인 없이는 자동 승인하지 않는다.
        return "REVIEW"
    return "IMPOSSIBLE"


def placement_state(cargo_sizes_m, cargo_quantities, cargo_bay_m):
    """미터를 소수 문자열을 거친 Decimal로 비교하고 품목 순서에 관계없이 같은 결과를 낸다."""
    if len(cargo_sizes_m) != len(cargo_quantities):
        raise ValueError("치수와 수량의 품목 수가 다릅니다.")
    grouped = {}
    for size, count in zip(cargo_sizes_m, cargo_quantities, strict=True):
        if type(count) is not int or count < 1:
            raise ValueError("화물 수량은 양의 정수여야 합니다.")
        length, width, height = map(lambda n: Decimal(str(n)), size)
        if any(not n.is_finite() or n <= 0 for n in (length, width, height)):
            raise ValueError("치수는 양의 유한수여야 합니다.")
        key = (max(length, width), min(length, width), height)
        grouped[key] = grouped.get(key, 0) + count
    bay = tuple(Decimal(str(n)) for n in cargo_bay_m)
    if any(not n.is_finite() or n <= 0 for n in bay):
        raise ValueError("적재함 치수는 양의 유한수여야 합니다.")
    return _placement(tuple(sorted(grouped.items())), bay)


def load_reasons(*, weight_kg, volume_m3, cargo_sizes_m, capacity_kg, capacity_volume_m3,
                 cargo_bay_m, fill_rate, cargo_quantities=None):
    """총중량·총부피에는 수량이 이미 반영됐다. 별도 수량은 실제 배치 판정에만 쓴다.

    v1 기존 호출자에게 수량이 없으면 종전 단품 검사만 유지한다.
    새 DB·미리보기 연결은 치수 있는 품목의 수량을 항상 전달한다.
    """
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
        elif cargo_quantities is not None and not reasons:
            state = placement_state(cargo_sizes_m, cargo_quantities, cargo_bay_m)
            if state == "IMPOSSIBLE":
                reasons.append("CARGO_DIMENSIONS")
            elif state == "REVIEW":
                reasons.append("CARGO_PLACEMENT_REVIEW")
        if volume_m3 is None:
            missing = True
    if missing:
        reasons.append("MISSING_DATA")
    return reasons
