"""상차지 선호 저장과 score-v1.2의 선호 점수 검사(이슈 #43, #72). 신규 자동 추천의 실제 score-v1.2 저장과 이전 버전도 검사한다."""

import json
from pathlib import Path

import pytest
from django.db import DatabaseError, connection, transaction

from dispatch.management.commands import seed_demo

from .test_dispatch import at
from .test_matching import find

SQL = Path(seed_demo.__file__).resolve().parents[2] / "sql" / "0023_preference_score.sql"
VALID = [(True, True, 10), (True, False, 7.5), (False, True, 7.5), (False, False, 0), (None, None, 5)]


def execute(sql, *params):
    with connection.cursor() as cursor:
        cursor.execute(sql, params)


@pytest.fixture
def save(login, demo, scalar):
    """실제로 발송한 1042의 평가를 새 조회로 복사하면서 버전, 선호, 점수만 바꾼다."""
    assert find(login("shipper"), pickup_at=at(demo, 11).isoformat()).status_code == 200
    source = scalar("SELECT run_id FROM match_runs WHERE request_id='1042'")

    def _save(origin, destination, points=None, *, driver="B", version="score-v1.2", run="new", **changes):
        with transaction.atomic():
            header = {"run_id": run, "model_version": version, **changes.pop("header", {})}
            execute(
                "INSERT INTO match_runs SELECT (jsonb_populate_record(m,%s::jsonb)).* FROM match_runs m WHERE run_id=%s",
                json.dumps(header), source,
            )  # fmt: skip
            row = {"run_id": run, "prefers_origin": origin, "prefers_destination": destination, **changes}
            if points is not None:
                parts = json.loads(scalar(
                    "SELECT score_parts::text FROM match_candidates WHERE run_id=%s AND driver_id=%s", source, driver
                ))  # fmt: skip
                parts["preference"] = points
                row |= {"score_parts": parts, "model_score": round(sum(parts.values()) + 1e-9, 1)}
            execute(
                "INSERT INTO match_candidates SELECT (jsonb_populate_record(c,%s::jsonb)).* FROM match_candidates c"
                " WHERE run_id=%s AND driver_id=%s",
                json.dumps(row), source, driver,
            )  # fmt: skip
        return scalar(
            "SELECT json_build_array(prefers_origin,prefers_destination,model_score) FROM match_candidates WHERE run_id=%s", run
        )

    return _save


def refuse(match, action, *args, **kwargs):
    with pytest.raises(DatabaseError, match=match):
        action(*args, **kwargs)


@pytest.mark.parametrize(("origin", "destination", "points"), VALID)
def test_each_preference_has_one_score(save, origin, destination, points):
    assert save(origin, destination, points)[:2] == [origin, destination]
    for number, wrong in enumerate({10, 7.5, 5, 0} - {points}):
        refuse("SCORE_V12", save, origin, destination, wrong, run=f"wrong-{number}")


def test_1042_driver_b_scores_89(save):
    # 부산만 선호하는 기사 B는 91.5점에서 89.0점이 된다.
    assert save(False, True, 7.5) == [False, True, 89.0]


@pytest.mark.parametrize(("origin", "destination"), [(None, True), (None, False), (True, None), (False, None)])
@pytest.mark.parametrize("driver", ["B", "D"])  # 적격, 탈락
def test_one_sided_preference_is_refused(save, driver, origin, destination):
    refuse("PREFERENCE_PAIR", save, origin, destination, 5 if driver == "B" else None, driver=driver)


def test_rejected_candidate_keeps_preference_without_score(save):
    assert save(True, False, driver="D") == [True, False, None]


def test_three_reasons_are_refused(save):
    refuse("SCORE_V12", save, True, True, 10, recommend_reasons=["빈 차", "상차지 9km", "선호 상·하차지"])


def test_distance_fallback_keeps_pair_but_not_origin_alone(save):
    # 점수를 계산하지 못해 거리순으로 바뀌면 점수식 버전이 없다.
    plain = {"grade": None, "score_parts": None, "model_score": None, "recommend_reasons": []}
    header = {"policy": "DISTANCE", "fallback_reason": "SCORE_UNAVAILABLE"}
    assert save(True, False, version=None, header=header, **plain) == [True, False, None]
    refuse("match_candidates_origin_preference_check", save, True, None, version=None, header=header, run="x", **plain)


def test_v11_records_and_checks_stay_the_same(save, scalar):
    assert scalar("SELECT count(*) FROM match_candidates WHERE prefers_origin IS NOT NULL") > 0
    assert save(None, True, 10, version="score-v1.1") == [None, True, 91.5]
    refuse("SCORE_V11", save, None, True, 7.5, version="score-v1.1", run="x")


def test_version_cannot_be_raised_on_v11_scores(save):
    save(None, True, 10, version="score-v1.1")
    with pytest.raises(DatabaseError, match="PREFERENCE_PAIR"), transaction.atomic():
        execute("UPDATE match_runs SET model_version='score-v1.2' WHERE run_id='new'")


def test_applying_again_keeps_saved_records(save, scalar):
    save(False, True, 7.5)
    rows = "SELECT md5(string_agg(c::text,'|' ORDER BY run_id,driver_id)) FROM match_candidates c"
    before = scalar(rows)
    for _ in range(2):
        execute(SQL.read_text(encoding="utf-8").replace("%", "%%"))
    assert scalar(rows) == before
    refuse("SCORE_V12", save, False, True, 10, run="x")
