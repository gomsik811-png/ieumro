"""저장소 루트에서 python -m model.profit_evidence 실행. 합성 시나리오만 읽는다."""

import csv
from pathlib import Path
from xml.sax.saxutils import escape

from .consolidation import evaluate_add_ons
from .consolidation_examples import scenario_input

OUT = Path(__file__).parent / "reports"
LABEL = {
    "SEGMENT_CAPACITY": "구간 중량 초과",
    "REVERSE_DIRECTION": "역방향",
    "CARGO_INCOMPATIBLE": "품목 충돌",
}


def run():
    data = scenario_input()
    rows = evaluate_add_ons(data)["candidates"]
    with (OUT / "profit-cases.csv").open("w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(["case", "request_id", "fare_krw", "cost_krw", "profit_krw", "empty_delta_min",
                         "detour_min", "slack_min", "rank", "excluded"])
        for row in rows:
            record(writer, "scenario6", row)
        # 천안 → 대구 한 건만 싣는 별도 운행에서 순수익 차이를 1원씩 바꿔 동률을 확인한다.
        data["trip"]["orders"] = data["trip"]["orders"][1:2]
        data["requests"] = data["requests"][:2]
        data["requests"][0]["unload_min"] -= 1
        pairs = []
        for fare in (77999, 78000, 78001):
            data["requests"][1]["fare_krw"] = fare
            pair = evaluate_add_ons(data)["candidates"]
            pairs.append(pair)
            for row in pair:
                record(writer, f"tie_{fare}", row)
    draw(rows, pairs)


def record(writer, case, row):
    writer.writerow([case, row["request_id"], row["additional_fare_krw"], row["additional_cost_krw"],
                     row["additional_profit_krw"], row["empty_delta_min"], row["detour_min"],
                     row["delivery_slack_min"], row["rank"], "|".join(row["reason_codes"])])


def draw(rows, pairs):
    ink, teal, red = "#153143", "#006b5a", "#9b3527"
    svg = ['<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 960 628" width="960" height="628">',
           '<title>혼적 판정과 순수익 동률 실험</title>',
           '<rect width="960" height="628" rx="20" fill="#f4f7f8"/>',
           '<g font-family="Malgun Gothic, Apple SD Gothic Neo, sans-serif">']

    def label(x, y, text, size=18, color=ink, weight=500):
        svg.append(f'<text x="{x}" y="{y}" font-size="{size}" font-weight="{weight}" '
                   f'fill="{color}">{escape(str(text))}</text>')

    label(36, 51, "5건 중 2건만 기사에게 제안", 29, ink, 700)
    label(698, 49, "시나리오 6 · 가상 운행비", 17)
    for x, title in [(36, "요청"), (136, "예상 추가 순수익"), (522, "운임 − 운행비"), (760, "판정")]:
        label(x, 98, title, 16, "#506473")
    for i, r in enumerate(rows):
        y, profit = 140 + i * 46, r["additional_profit_krw"]
        color = teal if r["eligible"] else red
        decision = f'{r["rank"]}순위' if r["eligible"] else LABEL[r["reason_codes"][0]]
        label(36, y, r["request_id"], 19, ink, 700)
        svg.append(f'<rect x="136" y="{y-18}" width="{profit / 310:.2f}" height="20" rx="4" '
                   f'fill="{teal if r["eligible"] else "#cfaca6"}"/>')
        label(402, y, f"{profit:,}원", 18, color, 700)
        label(522, y, f'{r["additional_fare_krw"]:,} − {r["additional_cost_krw"]:,}원')
        label(760, y, decision, 18, color, 700)
    svg.append('<rect x="22" y="360" width="916" height="246" rx="14" fill="#e0efed"/>')
    label(42, 399, "순수익이 같을 때 공차 주행 90분을 줄이는 화물이 앞선다", 23, teal, 700)
    label(42, 433, "별도 실험  ·  기존 화물은 1052번 한 건으로 고정", 16)
    for x, title in [(42, "1061번  /  공차 변동 없음"), (386, "1062번  /  공차 90분 감소"), (746, "1순위")]:
        label(x, 475, title, 17)
    for i, pair in enumerate(pairs):
        y = 511 + i * 36
        for x, row in zip((42, 386), pair):
            label(x, y, f'{row["additional_profit_krw"]:,}원', 19)
        label(746, y, next(r["request_id"] for r in pair if r["rank"] == 1) + "번", 19, teal, 700)
    svg.append("</g></svg>")
    (OUT / "profit-cases.svg").write_text("\n".join(svg) + "\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    run()
