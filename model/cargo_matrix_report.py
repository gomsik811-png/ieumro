"""CARGO-v1 시연 규칙과 모델의 양방향 판정을 비교한다. python -m model.cargo_matrix_report"""

from collections import Counter
import csv
from itertools import combinations_with_replacement, product
from pathlib import Path
from xml.sax.saxutils import escape

from .cargo_examples import load_seed, pair_batch
from .consolidation import evaluate_add_ons


OUT = Path(__file__).parent / "fixtures" / "cargo_v1"
# 색상과 함께 판정명을 써서 흑백으로도 읽을 수 있게 한다.
STYLE = {
    "ALLOW": ("허용", "#D7F2EA", "#005947"),
    "REVIEW": ("확인", "#FFF0C5", "#744300"),
    "DENY": ("금지", "#883A55", "#FFFFFF"),
}


def compare(labels, rules):
    expected = {tuple(sorted((r["cargo_category_a"], r["cargo_category_b"]))): r["decision"]
                for r in rules}
    pairs = set(combinations_with_replacement(sorted(labels), 2))
    if len(labels) != 14 or len(rules) != len(pairs) or expected.keys() != pairs:
        raise ValueError("CARGO-v1의 14개 종류와 중복 없는 105쌍을 확인하세요.")
    results = {}
    for a, b in product(labels, repeat=2):
        row = evaluate_add_ons(pair_batch(a, b, rules))["candidates"][0]
        decision = expected[tuple(sorted((a, b)))]
        reasons = row["reason_codes"]
        if row["eligible"] and not reasons:
            actual = "ALLOW"
        elif not row["eligible"] and "CARGO_INCOMPATIBLE" in reasons:
            actual = "DENY"
        elif not row["eligible"] and reasons == ["REVIEW_REQUIRED"]:
            actual = "REVIEW"
        else:
            raise ValueError(f"{a} / {b} 조합 이외의 조건 확인 필요 {reasons}")
        if actual != decision:
            raise ValueError(f"{a} / {b} 규칙 {decision}, 모델 {actual}")
        results[a, b] = (decision, actual, " | ".join(reasons))
    return results


def render(labels, results):
    counts = Counter(results[pair][1] for pair in combinations_with_replacement(labels, 2))
    total = sum(counts.values())
    title = "어떤 화물을 함께 실을 수 있을까?"
    summary = f"기존 화물과 추가 화물의 순서를 바꿔 검사한 {len(results)}건 모두 규칙과 일치했습니다."
    parts = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="1304" height="994" viewBox="0 0 1304 994" '
        'role="img" aria-labelledby="title desc">',
        f'<title id="title">{title}</title><desc id="desc">{summary} 행은 기존 화물, 열은 추가 화물입니다.</desc>',
        '<rect width="100%" height="100%" fill="#FFFFFF"/>',
        '<g font-family="Malgun Gothic, Apple SD Gothic Neo, sans-serif">',
    ]

    def text(x, y, value, size=17, color="#16342F", bold=False, anchor="start"):
        weight = 700 if bold else 500
        parts.append(f'<text x="{x}" y="{y}" text-anchor="{anchor}" font-size="{size}" '
                     f'font-weight="{weight}" fill="{color}">{escape(value)}</text>')

    def box(x, y, w, h, fill):
        parts.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="5" fill="{fill}"/>')

    text(34, 40, "이음로   /   혼적 추천 검증   /   CARGO-v1", 16, "#006B56", True)
    text(34, 85, title, 32, bold=True)
    text(1270, 84, f"종류 {len(labels)}개   ·   순서와 무관한 조합 {total}쌍", 19, anchor="end")
    x = 34
    for code, (label, bg, ink) in STYLE.items():
        width = round(1224 * counts[code] / total)
        box(x, 110, width, 50, bg)
        text(x + width / 2, 143, f"{'확인 필요' if code == 'REVIEW' else label}   {counts[code]}쌍",
             20, ink, True, "middle")
        x += width + 6

    text(34, 207, "기존 화물 ↓", 17, bold=True)
    text(210, 207, "추가 화물 →", 17, bold=True)
    text(1270, 207, summary, 17, "#44645C", anchor="end")
    for n, name in enumerate(labels.values()):
        # 짧은 열 너비에 맞춰 이름의 의미 단위에서 나눈다.
        lines = name.replace(" ", "").split("·")
        if len(lines) == 1 and " " in name:
            lines = name.split(" ", 1)
        for i, line in enumerate(lines):
            text(246 + n * 76, 249 + i * 21 - (len(lines) - 1) * 10, line, 16, bold=True, anchor="middle")
        text(34, 301 + n * 45, name, 17, bold=True)
    for i, a in enumerate(labels):
        for j, b in enumerate(labels):
            label, bg, ink = STYLE[results[a, b][1]]
            x, y = 210 + j * 76, 274 + i * 45
            box(x, y, 72, 41, bg)
            text(x + 36, y + 27, label, 17, ink, True, "middle")

    text(34, 939, "한 구간이라도 함께 실리는 주문은 모든 품목 조합이 허용일 때만 자동 추천 대상이 됩니다.", 17, bold=True)
    text(34, 971, "기존 주문 1051과 추가 요청 1061의 종류 코드만 바꿔 비교했으며 차량·시간·적재 조건은 별도로 검사합니다.", 16, "#44645C")
    return "\n".join(parts + ["</g>", "</svg>", ""])


def main():
    labels, rules = load_seed()
    results = compare(labels, rules)
    OUT.mkdir(parents=True, exist_ok=True)
    with (OUT / "pairs.csv").open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(["규칙 버전", "기존 종류 코드", "기존 종류", "추가 종류 코드", "추가 종류",
                         "SQL 기대 판정", "모델 판정", "제외 사유"])
        for (a, b), result in results.items():
            writer.writerow(["CARGO-v1", a, labels[a], b, labels[b], *result])
    (OUT / "matrix.svg").write_text(render(labels, results), encoding="utf-8", newline="\n")
    print(f"CARGO-v1 규칙 {len(rules)}쌍, 방향별 판정 {len(results)}건 일치")


if __name__ == "__main__":
    main()
