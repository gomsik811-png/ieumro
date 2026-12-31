"""저장소 루트에서 python -B docs/evidence/cargo-placement-20261231/build.py 실행."""

from pathlib import Path
import csv
import sys
from itertools import product
from decimal import Decimal

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2]))
from model.initial_load import load_reasons, placement_state  # noqa: E402


def compare():
    bay = [Decimal("2.5"), Decimal("1.5"), Decimal("1.6")]
    rows = []
    cases = [
        ("승민 반례", ("1.6", ".9", "1"), 2, "CARGO_DIMENSIONS"),
        ("같은 크기 한 개", ("1.6", ".9", "1"), 1, "FIT"),
        ("기존 운임 비교 양성: 적층 미확인", ("2.5", "1", ".5"), 2, "CARGO_PLACEMENT_REVIEW"),
        ("바닥에 두 개", ("2.5", ".75", ".5"), 2, "FIT"),
        ("1mm 너비 초과", ("2.5", ".751", ".5"), 2, "CARGO_PLACEMENT_REVIEW"),
        ("1mm 길이 초과", ("2.501", ".75", ".5"), 1, "CARGO_DIMENSIONS"),
        ("적재율 정확히 80%", ("1", "1.5", "1.6"), 2, "FIT"),
        ("적재율 초과", ("1", "1.5", "1.6"), 3, "CAPACITY"),
        ("수량 1만", (".001", ".001", ".001"), 10_000, "FIT"),
    ]
    for name, dimensions, count, expected in cases:
        size = list(map(Decimal, dimensions))
        volume = size[0] * size[1] * size[2] * count
        args = dict(weight_kg=800, volume_m3=volume, cargo_sizes_m=[size],
                    capacity_kg=1000, capacity_volume_m3=6, cargo_bay_m=bay, fill_rate=.8)
        previous = load_reasons(**args)
        current = load_reasons(**args, cargo_quantities=[count])
        actual = current[0] if current else "FIT"
        assert actual == expected, (name, actual, expected)
        rows.append({"case": name, "size_m": "×".join(dimensions), "quantity": count,
                     "volume_m3": str(volume), "legacy": "|".join(previous) or "FIT",
                     "new": "|".join(current) or "FIT", "expected": expected, "passed": True})
    with (HERE / "comparison.csv").open("w", encoding="utf-8-sig", newline="") as out:
        writer = csv.DictWriter(out, rows[0].keys(), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    print("model cases:", len(rows), "passed")
    assert placement_state([[3, 2, 1]], [3], [5, 5, 1]) == "FIT"


def exact_floor(L, W, a, b, n):
    """작은 정수 격자에서만 쓰는 독립 완전탐색 오라클. 실제 서비스에는 사용하지 않는다."""
    if a * b * n > L * W:
        return False
    masks = sorted({
        sum(1 << (x + dx + L * (y + dy)) for dx in range(dxlen) for dy in range(dylen))
        for dxlen, dylen in {(a, b), (b, a)}
        for x in range(L - dxlen + 1)
        for y in range(W - dylen + 1)
    })

    def search(occupied, remaining, start):
        if remaining == 0:
            return True
        for i in range(start, len(masks)):
            if not occupied & masks[i] and search(occupied | masks[i], remaining - 1, i + 1):
                return True
        return False
    return search(0, n, 0)


def benchmark():
    # 높이=적재함 높이여서 적층할 수 없다. 1~5 정수 바닥, 동일 규격, 포장 1~4개만 비교한다.
    results = []
    totals = {name: dict(tp=0, fp=0, tn=0, fn=0, reviews=0) for name in
              ("legacy_one_box", "uniform_grid", "bounded_floor_proof")}
    for L, W, a, b, n in product(range(1, 6), range(1, 6), range(1, 6), range(1, 6), range(1, 5)):
        oracle = exact_floor(L, W, a, b, n)
        legacy = (a <= L and b <= W) or (b <= L and a <= W)
        grid = max((L // a) * (W // b), (L // b) * (W // a)) >= n
        current = placement_state([[a, b, 1]], [n], [L, W, 1])
        assert not (current == "FIT" and not oracle), (L, W, a, b, n, current)
        assert not (current == "IMPOSSIBLE" and oracle), (L, W, a, b, n, current)
        for name, ok in (("legacy_one_box", legacy), ("uniform_grid", grid),
                         ("bounded_floor_proof", current == "FIT")):
            key = ("tp" if oracle else "fp") if ok else ("fn" if oracle else "tn")
            totals[name][key] += 1
        totals["bounded_floor_proof"]["reviews"] += int(current == "REVIEW")
        results.append({"bay_l": L, "bay_w": W, "item_l": a, "item_w": b, "n": n,
                        "exact": oracle, "legacy": legacy, "uniform_grid": grid, "new": current})
    with (HERE / "small_floor_summary.csv").open("w", encoding="utf-8", newline="") as out:
        writer = csv.DictWriter(out, ["method", "tp", "fp", "tn", "fn", "reviews"], lineterminator="\n")
        writer.writeheader()
        writer.writerows({"method": k, **v} for k, v in totals.items())
    with (HERE / "small_floor_cases.csv").open("w", encoding="utf-8", newline="") as out:
        writer = csv.DictWriter(out, results[0].keys(), lineterminator="\n")
        writer.writeheader()
        writer.writerows(results)
    print("small floor cases:", len(results), totals)


if __name__ == "__main__":
    compare()
    benchmark()
