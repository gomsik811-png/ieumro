"""동일한 요청 9개와 운임 3개의 서버 실측 CSV로 README용 SVG를 만든다."""
import csv
from html import escape
from pathlib import Path

DEST = Path(__file__).parent
INK, MUTED, GREEN, RED = "#102f42", "#486372", "#006854", "#ad361f"


def read(name):
    with (DEST / name).open(encoding="utf-8-sig") as fp:
        _, *rows = csv.reader(fp)
    data = {}
    for case, source, amount, expected, actual, code, reason, ok in rows:
        key = (case, source, int(amount))
        assert key not in data and int(ok) == ((expected, code) == (actual, reason))
        data[key] = (expected, actual, code, reason, int(ok))
    return data


def chart(before, after):
    assert before.keys() == after.keys() and len(before) == 27
    names = list(dict.fromkeys(k[0] for k in before))
    prices = list(dict.fromkeys(k[1:] for k in before))
    assert len(names) == 9 and len(prices) == 3
    for key, (expected, _, code, _, _) in before.items():
        assert (expected, code) == (after[key][0], after[key][2])
    svg = ['<svg xmlns="http://www.w3.org/2000/svg" width="1080" height="828" viewBox="0 0 1080 828" role="img">',
           '<title>운임 비교 API의 적재 판정 전후 비교</title>',
           '<desc>부피 4.8001세제곱미터, 길이 250.1센티미터, 높이 161센티미터에서 세 운임 모두 후보가 두 명에서 영 명으로 바뀌었다.</desc>',
           '<rect width="1080" height="828" fill="#f6f9fb"/>',
           '<g font-family="Malgun Gothic, Apple SD Gothic Neo, Noto Sans CJK KR, sans-serif">']

    def label(x, y, text, size=19, color=INK, weight=500, anchor="start"):
        svg.append(f'<text x="{x}" y="{y}" fill="{color}" font-size="{size}" font-weight="{weight}" '
                   f'text-anchor="{anchor}">{escape(str(text))}</text>')

    def rect(x, y, w, h, fill):
        svg.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" fill="{fill}" rx="9"/>')

    label(38, 41, "이음로  /  1042  ·  대전 → 부산  ·  11시 상차  ·  냉장 800kg", 18, GREEN, 700)
    label(38, 92, "운임을 올려도 실을 수 없는 화물은 제외합니다", 34, INK, 700)
    for x, data, title, color in [(38, before, "통합 전   #70", MUTED), (552, after, "통합 후   #70 + 혼적 + #79", GREEN)]:
        rect(x, 117, 490, 77, color)
        total = sum(item[-1] for item in data.values())
        label(x+21, 163, title, 20, "white", 700)
        label(x+468, 164, f"{total} / 27 일치", 24, "white", 700, "end")
    label(40, 235, "시험 입력", 18, MUTED, 700)
    for i, (_, price) in enumerate(prices):
        label(390+i*147, 235, f"{price:,}원", 18, MUTED, 700, "middle")
    label(797, 235, "통합 후 판정", 18, MUTED, 700)
    for j, case in enumerate(names):
        y = 250 + 51*j
        changed = any(before[case, *p][1] != after[case, *p][1] for p in prices)
        rect(32, y, 1016, 47, "#dff4ee" if changed else "#ffffff")
        label(47, y+31, case, 19, INK, 700 if changed else 500)
        for i, p in enumerate(prices):
            a, b = before[case, *p][1], after[case, *p][1]
            label(390+i*147, y+31, f"{a} → {b}명", 19, GREEN if a != b else INK, 700 if a != b else 500, "middle")
        reasons = {after[case, *p][3] for p in prices}
        assert len(reasons) == 1
        reason = reasons.pop()
        label(797, y+31, {"CAPACITY": "총부피 초과", "CARGO_DIMENSIONS": "한 변 초과", "": "통과"}[reason],
              18, RED if reason else GREEN, 700)
    label(39, 750, "각 칸은 통합 전 → 후의 적격 기사 수입니다.  판정은 후보 수와 제외 사유가 모두 맞아야 일치합니다.", 17, MUTED)
    label(39, 781, "적재함 250 × 150 × 160cm  ·  6m³의 80%까지 허용  ·  가상 기사 A와 B  ·  각 버전 9회 조회 × 운임 3개", 17, MUTED)
    svg.append("</g></svg>")
    (DEST / "fare-load.svg").write_text("\n".join(svg)+"\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    chart(read("before.csv"), read("after.csv"))
