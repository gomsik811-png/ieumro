"""같은 21개 회귀 시험의 변경 전·후 JUnit XML로 결과표와 그림을 만든다."""

import csv
from html import escape
from pathlib import Path
import sys
from xml.etree import ElementTree as ET

HERE = Path(__file__).resolve().parent
# backend/tests/test_initial_load_fit.py의 정답표와 같은 순서. 통과 여부는 XML에서 읽는다.
CASES = [
    ("부피 4.7999 m³", "통과"), ("부피 4.8000 m³", "통과"),
    ("부피 4.8001 m³", "CAPACITY"), ("부피 5.0000 m³", "CAPACITY"),
    ("부피 6.0000 m³", "CAPACITY"), ("부피 6.0001 m³", "CAPACITY"),
    ("100 × 250 × 100 cm 회전", "통과"), ("긴 변 251 cm", "CARGO_DIMENSIONS"),
    ("높이 161 cm", "CARGO_DIMENSIONS"), ("적재함 치수 미등록", "MISSING_DATA"),
    ("접근 거리 30 km", "통과"), ("접근 거리 30.001 km", "DISTANCE_LIMIT"),
    ("단품 크기 없이 부피만 2 m³", "통과"), ("차량 적재 부피 없음", "MISSING_DATA"),
    ("100 × 150 × 160 cm 두 개", "통과"), ("같은 화물 세 개", "CAPACITY"),
    ("부피·높이 동시 초과", "CAPACITY + CARGO_DIMENSIONS"),
    ("재매칭 및 동일 제출 재시도", "B 한 명에게만 제안"),
    ("수락 전 차량 부피 감소", "B 차단 후 A 확정"),
    ("수락 전 적재함 높이 감소", "B 차단 후 A 확정"),
    ("수락 전 적재함 치수 삭제", "B 차단 후 A 확정"),
]


def read(path):
    rows = {}
    for case in ET.parse(path).iter("testcase"):
        if not case.get("classname", "").endswith("test_initial_load_fit"):
            continue
        name = case.get("name")
        if name.startswith("test_same_load_in_preview_publication_and_direct_accept["):
            index = int(name.split("[cargo")[1].split("-")[0])
        elif name == "test_rematch_keeps_dimensions_and_checks_each_vehicle":
            index = 17
        elif name.startswith("test_accept_rechecks_changed_vehicle_and_preserves_other_offer["):
            index = 18 + int(name.split("[change")[1].removesuffix("]"))
        else:
            continue
        if index in rows or case.find("error") is not None or case.find("skipped") is not None:
            raise ValueError(f"중복, 오류 또는 건너뛴 시험 확인 필요 {name}")
        failure = case.find("failure")
        if failure is not None and "assert" not in failure.get("message", "").lower():
            raise ValueError(f"기대값 불일치 외 실패 확인 필요 {name}")
        rows[index] = (name, failure is None)
    if set(rows) != set(range(len(CASES))):
        raise ValueError("두 실행에 비교 대상 21건이 모두 필요합니다.")
    return [rows[i] for i in range(len(CASES))]


def chart(rows):
    parts = ['<svg xmlns="http://www.w3.org/2000/svg" width="1110" height="904" viewBox="0 0 1110 904">',
             '<title>최초 배차 적재 판정의 수정 전후 회귀 시험 21건</title>',
             '<rect width="1110" height="904" fill="#f5f7fa"/>',
             '<g font-family="Pretendard, Malgun Gothic, Noto Sans CJK KR, sans-serif">']

    def label(x, y, text, size=18, color="#152f46", weight=500):
        parts.append(f'<text x="{x}" y="{y}" font-size="{size}" fill="{color}" font-weight="{weight}">'
                     f'{escape(str(text))}</text>')

    label(48, 44, "이음로    /    최초 배차    /    #31 + #64", 17, "#375871", 700)
    label(48, 100, "같은 화물, 같은 차로 두 배차 방식을 확인했습니다", 34, weight=700)
    label(48, 139, "대전 → 부산  ·  냉장 800 kg  ·  차량 6 m³  ·  적재 한도 4.8 m³  ·  적재함 250 × 150 × 160 cm")
    for col, name in enumerate(("통합 전", "통합 후")):
        x = 48 + 516 * col
        passed = sum(r[col + 1] for r in rows)
        label(x, 208, name, 23, weight=700)
        label(x+312, 208, f"{passed} / 21 통과", 23, "#00745e", 700)
        for i, row in enumerate(rows):
            color = "#07846f" if row[col + 1] else "#d76232"
            parts.append(f'<rect x="{x+i*22}" y="226" width="18" height="35" rx="3" fill="{color}"/>')
    label(48, 300, "칸 하나는 독립 시험 한 건입니다.     녹색  기대와 일치     주황  기대와 다름", 17, "#375871")
    for x, text in [(48, "검증한 상황"), (477, "건수"), (612, "통합 전 통과"), (850, "통합 후 통과")]:
        label(x, 372, text, 17, "#375871", 700)
    for i, (start, stop, name) in enumerate([
        (0, 6, "총부피와 80% 경계"), (6, 10, "회전·길이·높이·치수 누락"),
        (10, 12, "기존 30 km 거리 경계"), (12, 17, "부피만 입력·수량·복합 사유"),
        (17, 18, "상차 시각 변경과 중복 전송"), (18, 21, "제안 후 차량 정보 변경과 재수락"),
    ]):
        y = 414 + 58 * i
        parts.append(f'<rect x="36" y="{y-27}" width="1038" height="54" rx="6" fill="white"/>')
        label(48, y+7, name, 19)
        group = rows[start:stop]
        label(477, y+7, len(group))
        for j, x in enumerate((612, 850)):
            ok = sum(r[j+1] for r in group)
            label(x, y+7, f"{ok} / {len(group)}", 20, "#00745e" if ok == len(group) else "#b43b0d", 700)
    label(48, 797, "통과는 예상한 허용과 차단이 모두 맞았다는 뜻입니다.", 21, weight=700)
    label(48, 840, "가상 입력으로 실제 Django API와 PostgreSQL을 시험했습니다. 실제 운송의 배차 성공률을 뜻하지 않습니다.", 17)
    label(48, 874, "김명현  ·  2026.12.30     |     backend/tests/test_initial_load_fit.py     |     상세 결과 cases.csv", 16, "#375871")
    return "\n".join(parts + ["</g></svg>", ""])


def build(before, after):
    pairs = list(zip(read(before), read(after), strict=True))
    if any(a[0] != b[0] for a, b in pairs):
        raise ValueError("비교 대상 시험이 다릅니다.")
    rows = [(a[0], a[1], b[1]) for a, b in pairs]
    with (HERE / "cases.csv").open("w", encoding="utf-8-sig", newline="") as f:
        out = csv.writer(f, lineterminator="\n")
        out.writerow(["순번", "입력과 조건", "기대 결과", "통합 전", "통합 후", "시험 이름"])
        for i, (name, old, new) in enumerate(rows):
            out.writerow([i+1, *CASES[i], "통과" if old else "실패", "통과" if new else "실패", name])
    (HERE / "comparison.svg").write_text(chart(rows), encoding="utf-8", newline="\n")


if __name__ == "__main__":
    build(*sys.argv[1:])
