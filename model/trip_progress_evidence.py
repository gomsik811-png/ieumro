"""1061의 모델 경로를 표·SVG로 저장하는 시연용 증거 생성기.

실제 운송 또는 실시간 위치를 나타내지 않는다.
"""

import csv
from html import escape
from pathlib import Path

from model.consolidation import evaluate_add_ons
from model.consolidation_examples import scenario_input

OUT = Path(__file__).resolve().parents[1] / "docs" / "evidence" / "trip-progress-20261231"


def main():
    row = next(c for c in evaluate_add_ons(scenario_input())["candidates"] if c["request_id"] == "1061")
    assert row["eligible"]
    stops = row["proposed_stops"]
    OUT.mkdir(parents=True, exist_ok=True)
    with (OUT / "route.csv").open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(["stop_seq", "hub_id", "action_seq", "request_id", "action_type", "started_at", "finished_at"])
        for stop in stops:
            for action in stop["actions"]:
                writer.writerow([stop["stop_seq"], stop["hub_id"], action["action_seq"], action["request_id"],
                                 action["action_type"], action["started_at"], action["finished_at"]])
    width, height = 980, 408
    nodes = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
        '<rect width="980" height="408" rx="16" fill="#eef8fd"/>',
        '<g font-family="Malgun Gothic, Noto Sans CJK KR, sans-serif" fill="#20384d">',
        '<text x="30" y="42" font-size="27" font-weight="bold">1061 혼적 추가 후 확정 경로와 작업 순서</text>',
        '<text x="30" y="69" font-size="14">모델 시연 입력 · 실제 GPS/실시간 ETA 아님 · 왼쪽부터 순서대로 진행</text>',
        '<path d="M 106 132 H 874" stroke="#3e7799" stroke-width="4" stroke-linecap="round"/>',
    ]
    for i, stop in enumerate(stops):
        x = 106 + i * 192
        arrival = stop["planned_arrival_at"][11:16]
        departure = stop["planned_departure_at"][11:16]
        nodes += [
            f'<circle cx="{x}" cy="132" r="18" fill="#2574a0"/>',
            f'<text x="{x}" y="138" text-anchor="middle" fill="white" font-size="16" font-weight="bold">{stop["stop_seq"]}</text>',
            f'<text x="{x}" y="176" text-anchor="middle" font-size="23" font-weight="bold">{escape(stop["hub_id"])}</text>',
            f'<text x="{x}" y="199" text-anchor="middle" font-size="15">{arrival}~{departure}</text>',
            f'<rect x="{x-83}" y="215" width="166" height="124" rx="10" fill="white" stroke="#b3d5e8"/>',
        ]
        for j, action in enumerate(stop["actions"]):
            y = 241 + j * 52
            kind = "상차" if action["action_type"] == "PICKUP" else "하차"
            color = "#166f5b" if kind == "상차" else "#9a5a12"
            nodes += [
                f'<text x="{x}" y="{y}" text-anchor="middle" fill="{color}" font-size="18" font-weight="bold">{escape(action["request_id"])} {kind}</text>',
                f'<text x="{x}" y="{y+19}" text-anchor="middle" font-size="13">{action["started_at"][11:16]}~{action["finished_at"][11:16]}</text>',
            ]
    nodes.extend([
        '<text x="30" y="374" font-size="15" font-weight="bold">서울 출발 직후: 부산 1051 하차가 아니라 천안 1052 → 1061 상차</text>',
        '<text x="30" y="396" font-size="13">모든 화물 인수 완료 후 운행 종료 · 계약·정산은 화물별로 유지</text>',
        '</g></svg>',
    ])
    (OUT / "route.svg").write_text("\n".join(nodes) + "\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
