"""1061의 확정 순서와 모든 상태 조합 비교. 외부 서비스나 DB에 접속하지 않는다."""
import argparse
import csv
from itertools import product
from pathlib import Path
import sys
from xml.etree import ElementTree as ET

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2]))

from model.consolidation import evaluate_add_ons
from model.consolidation_examples import scenario_input
from model.trip_progress import OrderProgress, ProgressError, project_progress, require_action

# 모델이 산출한 계획을 그대로 정답으로 삼지 않는다. 시연 계약의 8개 작업을 고정한다.
IDS = ("1051", "1052", "1061", "1053")
OPS = ("LOADED", "IN_TRANSIT", "ARRIVE", "COMPLETED")
SEQUENCE = [(rid, i) for rid in IDS for i in (0, 1)] + [
    (rid, i) for rid in ("1052", "1061", "1051", "1053") for i in (2, 3)
]
STATES = (
    OrderProgress("ASSIGNED", True), OrderProgress("LOADED", True),
    OrderProgress("IN_TRANSIT", True), OrderProgress("IN_TRANSIT", True, True),
    OrderProgress("COMPLETED", True, True),
)
LABELS = {
    "SKIP": "1061 먼저 상차", "LOAD": "1052 상차", "START": "1052 출발",
    "ARRIVE": "하차지 도착", "VERIFY": "인수 번호 확인", "APPROVE": "화주 승인",
}


def check_route():
    route = next(c["proposed_stops"] for c in evaluate_add_ons(scenario_input())["candidates"]
                 if c["request_id"] == "1061" and c["eligible"])
    rows = []
    for state in product(range(5), repeat=4):
        by_id = dict(zip(IDS, state))
        done = [by_id[rid] > i for rid, i in SEQUENCE]
        # 정상 이력은 완료된 작업이 처음부터 끊김 없이 이어진다.
        continuous = done == sorted(done, reverse=True)
        remaining = [op for op, used in zip(SEQUENCE, done) if not used]
        expected = [remaining[0]] if remaining else []
        result = []
        for recover in (False, True):
            try:
                p = project_progress(trip_id="T6", route_revision=4, stops=route,
                                     orders={rid: STATES[n] for rid, n in by_id.items()},
                                     recover_history=recover)
            except ProgressError as exc:
                assert not continuous and not recover and exc.code == "ROUTE_INCONSISTENT", state
                result.append("BLOCK")
                continue
            assert continuous or recover, state
            allowed = []
            for rid, i in SEQUENCE:
                try:
                    require_action(p, request_id=rid, command=OPS[i], expected_route_revision=4)
                except ProgressError as exc:
                    assert exc.code == "WRONG_ROUTE_ACTION"
                else:
                    allowed.append((rid, i))
            assert allowed == expected, (state, allowed, expected)
            if allowed:
                rid, i = allowed[0]
                result.append(f"{rid}.{OPS[i]}")
            else:
                result.append("END")
        rows.append((*state, int(continuous), *result))
    assert len(rows) == 625 and sum(r[4] for r in rows) == 17
    return rows


def read_xml(path, baseline):
    data = {}
    for case in ET.parse(path).iter("testcase"):
        name = case.attrib["name"]
        if not name.startswith("test_route_failure_and_recovery["):
            continue
        key = name.split("[")[1].rstrip("]")
        assert key not in data and case.find("error") is None and case.find("skipped") is None
        assert (case.find("failure") is not None) == baseline
        attrs = {prop.get("name"): int(prop.get("value")) for prop in case.findall("properties/property")}
        data[key] = (attrs["http"], attrs["changed"])
    assert data.keys() == LABELS.keys()
    return data


def save(filename, header, rows):
    with (HERE / filename).open("w", encoding="utf-8", newline="") as out:
        csv.writer(out, lineterminator="\n").writerows([header, *rows])


def draw(before, after, states):
    svg = ['<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1160 780" width="1160" height="780" role="img">',
           '<title>혼적 운송 순서 검증 · 경로 판정 실패 시 변경된 기록 수와 복구 결과</title>',
           '<g font-family="Malgun Gothic, Apple SD Gothic Neo, Noto Sans CJK KR, sans-serif">']

    def box(x, y, w, h, color, radius=12):
        svg.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" fill="{color}" rx="{radius}"/>')

    def label(x, y, value, size=20, color="#17324a", weight=500):
        svg.append(f'<text x="{x}" y="{y}" font-size="{size}" fill="{color}" font-weight="{weight}">{value}</text>')

    box(0, 0, 1160, 780, "#f1f5f8", 0)
    box(0, 0, 1160, 151, "#102f43", 0)
    label(44, 43, "이음로   /   혼적 1061     •     2026.12.31", 18, "#84e8d2", 700)
    label(42, 93, "경로를 확인할 수 없을 때도 운송 기록이 바뀌었나?", 34, "#ffffff", 700)
    label(44, 129, "격리된 시연 DB에서 같은 판정 오류를 6가지 요청에 주입했습니다.", 19, "#d2e5ec")
    box(32, 174, 1096, 366, "#ffffff")
    for x, title in [(58, "요청"), (310, "#91 기존 동작"), (551, "수정 후"), (822, "정상 조회 복구 후")]:
        label(x, 213, title, 19, "#466577", 700)
    for i, (key, name) in enumerate(LABELS.items()):
        y = 260 + 48 * i
        box(56, y - 31, 1045, 1, "#e5ecf1", 0)
        label(58, y, name, 20, weight=700)
        for x, (status, changed) in ((310, before[key]), (551, after[key])):
            label(x, y, f"{status}    " + ("기록 변경" if changed else "변경 없음"),
                  20, "#ad3924" if changed else "#04715f", 700)
        label(822, y, "1052 우선 안내" if key == "SKIP" else "1회 처리 · 중복 없음", 19)
    for i, (title, number, fg) in enumerate([
        ("기존  /  기록 변경", f"{sum(v[1] for v in before.values())} / 6건", "#ad3924"),
        ("수정 후  /  기록 변경", f"{sum(v[1] for v in after.values())} / 6건", "#04715f"),
        ("모델  /  기대 순서 일치", f"{len(states)} / 625개", "#17324a"),
    ]):
        x = 32 + 370 * i
        box(x, 560, 356, 124, "#ffffff")
        label(x + 26, 601, title, 19, "#466577", 700)
        label(x + 26, 655, number, 36, fg, 700)
    label(44, 726, "625개는 서명된 화물 4건의 진행 상태 조합입니다.  17개는 정상 이력이고 608개는 순서가 어긋난 이력입니다.", 17)
    label(44, 757, "인위적으로 주입한 오류 시험입니다. 실제 운송 중 발생 빈도를 나타내지 않습니다.", 17, "#466577")
    svg.append("</g></svg>")
    (HERE / "comparison.svg").write_text("\n".join(svg) + "\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("before", type=Path)
    parser.add_argument("after", type=Path)
    args = parser.parse_args()
    before, after = read_xml(args.before, True), read_xml(args.after, False)
    states = check_route()
    save("states.csv", (*IDS, "continuous", "default", "reviewed"), states)
    save("faults.csv", ("case", "before_http", "before_changed", "after_http", "after_changed"),
         [(key, *before[key], *after[key]) for key in LABELS])
    draw(before, after, states)
    print(len(states), "states checked;", len(before), "paired API cases")
