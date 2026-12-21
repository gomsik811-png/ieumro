"""uv run --python 3.12 --with pillow==11.3.0 model/figures.py

Windows 맑은 고딕을 사용한다. 다른 환경에서는 KOREAN_FONT와 KOREAN_FONT_BOLD에
각각 한글 글꼴 파일의 경로를 지정한다.
"""

import csv
import json
import os
from datetime import datetime, timedelta
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


ROOT = Path(__file__).resolve().parent
OUT = ROOT / "images"
FONTS = [os.getenv("KOREAN_FONT", "C:/Windows/Fonts/malgun.ttf"),
         os.getenv("KOREAN_FONT_BOLD", "C:/Windows/Fonts/malgunbd.ttf")]
NAVY, SLATE, GRID = "#122943", "#48617A", "#D6E1EB"
TEAL, BLUE, PAPER = "#007366", "#295ABC", "#F1F5FA"
S = 2
WIDTH, HEIGHT = 1536, 1000


@lru_cache(None)
def font(size, bold):
    return ImageFont.truetype(FONTS[bold], size * S)


class Page:
    def __init__(self, section, title, subtitle):
        self.image = Image.new("RGB", (WIDTH * S, HEIGHT * S), PAPER)
        self.draw = ImageDraw.Draw(self.image)
        self.line([(76, 62), (92, 62), (107, 45), (125, 45)], TEAL, 6)
        self.dot(76, 62, 7, TEAL)
        self.dot(125, 45, 7, TEAL)
        self.text(150, 53, "이음로", 30, TEAL)
        self.text(1460, 53, section, 25, SLATE, "rm")
        self.text(72, 126, title, 54)
        self.text(76, 199, subtitle, 30, SLATE, bold=False)
        self.box(58, 255, 1478, 825, "white", 26)

    def text(self, x, y, value, size, color=NAVY, anchor="lm", bold=True):
        self.draw.text((x*S, y*S), str(value), fill=color, anchor=anchor, font=font(size, bold))

    def box(self, x0, y0, x1, y1, color, radius=0):
        self.draw.rounded_rectangle((x0*S, y0*S, x1*S, y1*S), radius*S, color)

    def line(self, points, color=GRID, width=2):
        self.draw.line([(x*S, y*S) for x, y in points], fill=color, width=width*S, joint="curve")

    def dot(self, x, y, radius, color):
        self.draw.ellipse(((x-radius)*S, (y-radius)*S, (x+radius)*S, (y+radius)*S), fill=color)

    def footer(self, headline, detail, filename):
        self.box(58, 847, 1478, 971, NAVY, 24)
        self.text(100, 882, headline, 32, "white")
        self.text(101, 934, detail, 26, "#CAE0F3", bold=False)
        OUT.mkdir(exist_ok=True)
        self.image.resize((WIDTH, HEIGHT), Image.Resampling.LANCZOS).save(OUT / filename)


def read_csv(name):
    with (ROOT / "results" / name).open(encoding="utf-8-sig", newline="") as file:
        return list(csv.DictReader(file))


def comparison():
    names = {"DISTANCE": "거리순", "score-v1.1": "점수식 v1.1", "LightGBM": "LightGBM",
             "RandomForest": "랜덤 포레스트", "LogisticRegression": "로지스틱 회귀"}
    summary = sorted(read_csv("summary.csv"), key=lambda r: -float(r["top1_pct"]))
    runs = sorted(read_csv("runs.csv"), key=lambda r: int(r["seed"]))
    best = summary[0]
    count, repeats = int(best["requests"]), int(best["repeats"])
    page = Page("01   /   가상 데이터 실험", "추천 방식별 1순위 가상 수락률",
                f"후보가 2명 이상인 요청 {count:,}건에서 각 방식이 첫 번째로 고른 기사의 가상 응답을 비교했습니다.")
    for x, title, anchor in [(98, "추천 방식", "lm"), (515, "전체 수락률", "rm"),
                             (733, "거리순 대비", "rm"), (980, f"회차별 변화  ·  1~{repeats}회", "mm"),
                             (1435, "최저 ~ 최고", "rm")]:
        page.text(x, 301, title, 26, SLATE, anchor)
    page.line([(88, 340), (1448, 340)])

    for i, row in enumerate(summary):
        method = row["method"]
        values = [float(r["top1_pct"]) for r in runs if r["method"] == method]
        assert len(values) == repeats and min(values) == float(row["min_pct"])
        assert max(values) == float(row["max_pct"])
        y = 388 + 93*i
        color = TEAL if i == 0 else BLUE if method == "score-v1.1" else NAVY
        if i == 0 or method == "score-v1.1":
            page.box(75, y-43, 1461, y+43, "#E1F5EE" if i == 0 else "#ECF2FF", 15)
        page.text(98, y, names[method], 31, color)
        page.text(515, y, f"{float(row['top1_pct']):.2f}%", 37, color, "rm")
        delta = "기준" if method == "DISTANCE" else f"{float(row['delta_distance_pp']):+.2f}%p"
        page.text(733, y, delta, 30, color, "rm")
        # 다섯 행 모두 같은 세로 눈금. 옅은 선은 50%다.
        page.line([(800, y+6), (1150, y+6)], "#C3D2E3", 2)
        points = [(800 + j*350/(repeats-1), y+6-(v-50)*3.5) for j, v in enumerate(values)]
        ink = SLATE if color == NAVY else color
        page.line(points, ink, 4)
        for x, py in points:
            page.dot(x, py, 5, ink)
        page.text(1435, y, f"{min(values):.2f}~{max(values):.2f}%", 28, color, "rm")
    page.footer(f"{names[best['method']]}의 가상 수락률이 거리순보다 {float(best['delta_distance_pp']):.2f}%p 높았습니다.",
                "회차별 그래프의 가로 기준선은 50%입니다. 이 실험은 첫 추천에 대한 가상 응답만 비교합니다.",
                "comparison.png")


def timeline():
    data = json.loads((ROOT / "fixtures" / "1042.json").read_text(encoding="utf-8"))
    event, schedule = data["first_acceptance"], data["opening_offsets"]
    start = datetime.fromisoformat(data["as_of"])
    end, winner = event["elapsed_sec"], event["driver_id"]
    rows = data["expected"]
    page = Page(f"02   /   요청 {data['request_id']}  ·  시연 2-1",
                f"콜 공개 {end}초 만에 기사 {winner}에게 배차 확정",
                "점수가 높은 등급부터 콜을 공개합니다. 다음 등급이 열려도 앞선 기사는 계속 수락할 수 있습니다.")
    page.text(100, 310, "기사", 27, SLATE)
    page.text(266, 310, "점수  /  등급", 27, SLATE)
    def x(seconds):
        return 504 + seconds * 860 / max(schedule.values())
    for seconds in sorted({*schedule.values(), end}):
        px = x(seconds)
        color = TEAL if seconds == end else SLATE
        page.text(px, 301, f"{seconds}초", 30, color, "mm")
        page.line([(px, 345), (px, 765)], TEAL if seconds == end else GRID, 3)
    for i, row in enumerate(rows):
        who, grade = row["driver_id"], row["grade"]
        opening, y = schedule[grade], 417 + 142*i
        won, shown = who == winner, who in event["visible_driver_ids"]
        ink = TEAL if won else BLUE if shown else SLATE
        if i:
            page.line([(95, y-71), (1441, y-71)], GRID, 1)
        page.text(100, y, f"기사 {who}", 35, ink)
        page.text(265, y, f"{row['score']:.1f}", 35, NAVY)
        page.box(361, y-26, 427, y+26, ink, 13)
        page.text(394, y-2, grade, 31, "white", "mm")
        if shown:
            page.box(x(opening), y-13, x(end), y+13, ink, 13)
            page.dot(x(opening), y, 14, ink)
            page.dot(x(opening), y, 6, "white")
            page.dot(x(end), y, 17, ink)
            page.text(x(end)+37, y, "수락 · 배차 확정" if won else "미응답 · 마감", 31, ink)
        else:
            for pos in range(int(x(end))+8, int(x(opening))-10, 19):
                page.line([(pos, y), (pos+10, y)], "#AABCCE", 4)
            page.dot(x(opening), y, 13, SLATE)
            page.dot(x(opening), y, 8, "white")
            page.box(x(end)+28, y-32, x(end)+354, y+32, "white")
            page.text(x(end)+37, y, "공개 전 마감", 31, SLATE)
            page.text(x(opening), y+45, "공개 예정", 24, SLATE, "mm")
    page.text(x(end), 791, "마감", 25, TEAL, "mm")
    finish = start + timedelta(seconds=end)
    page.footer(f"{start:%H:%M:%S} 첫 공개     →     {finish:%H:%M:%S} 배차 확정",
                f"제안 {len(rows)}건 중 {len(event['visible_driver_ids'])}건만 공개됐습니다. "
                "기사 H에게는 콜이 보이기 전에 모집이 끝났습니다.", "timeline.png")


def policy():
    rows = read_csv("policy_summary.csv")
    names = {"all": "전원 즉시", "half": "절반 간격", "v0.7": "기획 v0.7"}
    timing = {"all": "0 · 0 · 0초", "half": "0 · 30 · 90초", "v0.7": "0 · 60 · 180초"}
    page = Page("03   /   공개 시간 실험", "먼저 보여 줄수록 배차도 빨라질까?",
                "같은 가상 요청 4,716건에 세 가지 공개 일정을 적용했습니다. 기사별 응답과 반응 시간은 고정했습니다.")
    for x, title in [(100, "공개 순서"), (420, "배차까지 걸린 시간  ·  중앙값"),
                     (985, "평균 공개 인원"), (1250, "평균 적합도")]:
        page.text(x, 312, title, 26, SLATE)
    page.line([(95, 354), (1430, 354)])
    for i, r in enumerate(rows):
        y = 430 + i * 145
        color = (SLATE, BLUE, TEAL)[i]
        page.text(100, y - 16, names[r["policy"]], 34, color)
        page.text(100, y + 34, timing[r["policy"]], 24, SLATE, bold=False)
        seconds = float(r["median_seconds"])
        page.box(420, y - 16, 840, y + 16, PAPER, 14)
        page.box(420, y - 16, 420 + seconds * 6, y + 16, color, 14)
        page.text(935, y, f"{seconds:g}초", 34, color, "rm")
        page.text(1080, y, f"{float(r['mean_shown']):.2f}명", 35, NAVY, "mm")
        page.text(1330, y, f"{float(r['mean_score']):.2f}점", 35, NAVY, "mm")
    page.footer("기획안에서는 전원 즉시 공개보다 중앙값이 23초 늘고, 공개 인원은 평균 1.22명 줄었습니다.",
                "세 방식 모두 3,980건이 배차됐습니다. 수락 의사가 변하지 않고 응답 기한이 충분하다고 가정했습니다.",
                "policy.png")


if __name__ == "__main__":
    comparison()
    timeline()
    policy()
