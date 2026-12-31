"""python model/driver_chart.py · 같은 등급 후보 평가에서 기존 점수식 대비 변화."""
import csv
from pathlib import Path

ROOT = Path(__file__).parent / "reports"
LABELS = (
    ("pooled_training", "기존 평가 요청"),
    ("fresh_holdout", "새 시드로 만든 요청"),
    ("deadline_sensitive", "예약 마감에 민감"),
    ("shift_only", "근무 종료에만 반응"),
    ("missing_pref", "선호 정보 10% 누락"),
    ("state_sensitive", "빈 차의 수락 의지가 높음"),
)


def write_chart():
    with (ROOT / "driver_comparison.csv").open(encoding="utf-8") as f:
        rows = {(r["scenario"], r["method"]): r for r in csv.DictReader(f)}
    svg = ['''<svg xmlns="http://www.w3.org/2000/svg" width="1080" height="588" viewBox="0 0 1080 588"
role="img" aria-labelledby="title desc">
<title id="title">합성 1순위 수락 비율의 차이</title>
<desc id="desc">같은 등급 내 기사 순위에 모델을 적용한 경우와 기존 점수식을 비교한다.
각 가정에서 같은 요청과 같은 가상 응답을 사용한다.</desc>
<style>
text{font-family:"Pretendard","Malgun Gothic","Apple SD Gothic Neo","Noto Sans KR",sans-serif;
fill:#132e3b;font-size:21px;font-variant-numeric:tabular-nums}
.caption{font-size:18px;fill:#465d6e}.strong{font-weight:700}
.gain{fill:#006a61}.loss{fill:#ad391d}
</style>
<rect width="1080" height="588" fill="#ffffff"/>
<text x="36" y="52" style="font-size:31px" class="strong">기사 응답 가정에 따른 1순위 수락 비율 변화</text>
<text x="36" y="90" class="caption">같은 등급 안에서 모델로 다시 정렬한 결과를 기존 점수식과 비교했습니다.</text>
<rect x="22" y="116" width="1036" height="48" fill="#eaf1f5" rx="7"/>
<text x="36" y="148" class="caption strong">합성 실험</text>
<text x="376" y="148" class="caption strong" text-anchor="end">요청 수</text>
<text x="502" y="148" class="caption strong" text-anchor="end">점수식</text>
<text x="627" y="148" class="caption strong" text-anchor="end">등급 내 모델</text>
<text x="850" y="148" class="caption strong" text-anchor="middle">변화폭 (%p)</text>
<path d="M850 173V516" stroke="#677e8e" stroke-width="1.5"/>''']
    for i, (scenario, label) in enumerate(LABELS):
        base, trial = rows[scenario, "score"], rows[scenario, "grade_first"]
        n = int(trial["requests"])
        assert n == int(base["requests"])
        delta = float(trial["delta_score_pp"])
        assert round((int(trial["hits"]) - int(base["hits"])) * 100 / n, 3) == delta
        assert abs(delta) <= 4, "변화폭의 범위를 확인하세요."
        y = 198 + i * 58
        width = round(abs(delta) * 34, 2)
        start = 850 if delta >= 0 else 850 - width
        end = 860 + width if delta >= 0 else start - 10
        anchor = "start" if delta >= 0 else "end"
        color = "gain" if delta >= 0 else "loss"
        svg.append(f'''<g transform="translate(0 {y})">
<text x="36" y="7">{label}</text>
<text x="376" y="7" text-anchor="end">{n:,}</text>
<text x="502" y="7" text-anchor="end">{float(base["top1_pct"]):.3f}%</text>
<text x="627" y="7" text-anchor="end" class="strong">{float(trial["top1_pct"]):.3f}%</text>
<rect x="{start}" y="-10" width="{width}" height="20" rx="3" class="{color}"/>
<text x="{end}" y="7" text-anchor="{anchor}" class="strong {color}">{delta:+.3f}</text>
<path d="M25 29H1055" stroke="#dfe7eb"/>
</g>''')
    svg.append('''<text x="36" y="559" class="caption">가상 응답 실험입니다. 변화폭은 반올림 전 건수로 계산했습니다. 실제 배차 성공률은 별도 검증이 필요합니다.</text>
</svg>''')
    (ROOT / "driver_comparison.svg").write_text("\n".join(svg) + "\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    write_chart()
