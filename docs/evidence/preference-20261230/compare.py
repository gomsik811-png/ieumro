"""1042의 동일 차량과 #70의 실제 시연용 학습 가중치로 점수·등급·복귀 사유를 기록한다."""
import csv
import sys
from pathlib import Path

import model

# 별도 작업 트리에서 #70을 시험할 때만 해당 model 디렉터리를 보충한다.
if len(sys.argv) == 2:
    model.__path__.append(str(Path(sys.argv[1]).resolve() / "model"))

from model.io_examples import scenario_1042
from model.recommendation import recommend
from model.service_ranking import rank_for_service


def evaluate(origin, destination, *, amount=312000, blocked_missing=False):
    payload = scenario_1042()
    payload["candidates"] = [c for c in payload["candidates"] if c["driver_id"] in "ABCDE"]
    for c in payload["candidates"]:
        c["prefers_origin"] = False
        c["prefers_destination"] = c["driver_id"] == "B"
        if c["driver_id"] == "A":
            c.update(prefers_origin=origin, prefers_destination=destination)
        if blocked_missing and c["driver_id"] == "C":
            c.update(prefers_origin=None, prefers_destination=None)
    result = recommend(payload)
    before = {r["driver_id"]: (r["score"], r["grade"]) for r in result["candidates"]}
    rank_for_service(result, route_km=260, fare_krw=amount, enabled=True)
    assert before == {r["driver_id"]: (r["score"], r["grade"]) for r in result["candidates"]}
    valid = {r["driver_id"]: r for r in result["candidates"] if r["eligible"]}
    assert set(valid) == {"A", "B"} and before["B"] == (89.0, "A")
    return valid


def run():
    data = []
    for label, origin, dest, amount, missing, expected, fallback in [
        ("A 두 곳 모두 불일치", False, False, 312000, False, 67.3, None),
        ("A 상차지만 일치", True, False, 312000, False, 74.8, None),
        ("A 하차지만 일치", False, True, 312000, False, 74.8, None),
        ("A 두 곳 모두 일치", True, True, 312000, False, 77.3, None),
        ("A 미등록", None, None, 312000, False, 72.3, "MISSING_FEATURE"),
        ("부적격 C만 미등록", False, False, 312000, True, 67.3, None),
        ("단가 하한 직전", False, False, 233999, False, 67.3, "OUT_OF_DOMAIN"),
        ("단가 하한", False, False, 234000, False, 67.3, None),
        ("단가 상한", False, False, 572000, False, 67.3, None),
        ("단가 상한 직후", False, False, 572001, False, 67.3, "OUT_OF_DOMAIN"),
    ]:
        rows = evaluate(origin, dest, amount=amount, blocked_missing=missing)
        assert rows["A"]["score"] == expected
        assert rows["A"]["grade"] == ("A" if expected >= 70 else "B")
        for name, row in rows.items():
            decision = row["feature_snapshot"]["ranking"]
            assert decision["fallback_reason"] == fallback
            assert decision["source"] == ("SCORE" if fallback else "MODEL")
            data.append([label, amount, name, row["score_parts"]["preference"], row["score"],
                         row["grade"], decision["source"], decision["score"] if not fallback else "",
                         decision["baseline_rank"], row["rank"], fallback or ""])
    with Path(__file__).with_name("cases.csv").open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(["조건", "운임(원)", "기사", "선호 점수", "기본 점수", "등급", "순위 산정",
                         "합성 모델 점수", "기본 순위", "표시 순위", "대체 사유"])
        writer.writerows(data)
    print(len(data), "rows")


if __name__ == "__main__":
    run()
