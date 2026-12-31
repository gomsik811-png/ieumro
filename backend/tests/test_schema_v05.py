"""v0.5 스키마: 도착지 선호 기록, 발송한 평가의 보존, 이관 때 기존 기록 유지."""

import pytest
from django.core.management import call_command
from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor

from dispatch.management.commands import seed_demo

ACCEPT = "/api/calls/1041/accept/"
CANDIDATE = "FROM match_candidates WHERE driver_id='D3'"


def execute(sql):
    with connection.cursor() as cursor:
        cursor.execute(sql)


@pytest.mark.parametrize("value", [True, False, None])
def test_direct_call_keeps_preference_at_evaluation(login, scalar, value):
    region = {True: "41590", False: "11000"}.get(value)
    execute("DELETE FROM driver_preferred_regions WHERE driver_id='D3'")
    if region:
        execute(f"INSERT INTO driver_preferred_regions(driver_id,region_code) VALUES ('D3','{region}')")
    assert login("d3").post(ACCEPT).status_code == 201
    # 수락한 뒤 선호 지역을 바꿔도 평가 기록은 그대로다.
    execute("DELETE FROM driver_preferred_regions WHERE driver_id='D3'")
    execute(f"INSERT INTO driver_preferred_regions(driver_id,region_code) VALUES ('D3','{'11000' if value else '41590'}')")
    assert scalar(f"SELECT prefers_origin {CANDIDATE}") is (None if value is None else False)
    assert scalar(f"SELECT prefers_destination {CANDIDATE}") is value
    assert scalar("SELECT prefers_destination FROM offer_training_examples WHERE driver_id='D3'") is value


def test_refused_driver_keeps_preference(login, scalar):
    assert login("d1").post(ACCEPT).status_code == 422
    assert scalar("SELECT prefers_destination FROM match_candidates WHERE driver_id='D1'") is True


def test_blank_preference_in_csv_is_unset(demo, scalar, monkeypatch):
    original = seed_demo.rows
    blanks = {"D1": "", "A": "0", "D3": "1"}

    def rows(name):
        data = original(name)
        if name == "drivers":
            for row in data:
                row["prefers_destination"] = blanks.get(row["driver_id"], row["prefers_destination"])
        return data

    monkeypatch.setattr(seed_demo, "rows", rows)
    call_command("seed_demo", reset=True, date=demo, verbosity=0)
    sql = "SELECT prefers_destination FROM driver_availability WHERE driver_id=%s"
    assert [scalar(sql, d) for d in ("D1", "A", "D3")] == [None, False, True]


@pytest.mark.parametrize(
    ("sql", "code"),
    [
        ("UPDATE match_candidates SET remaining_min=0", "EVALUATION_LOCKED"),
        ("DELETE FROM match_runs", "EVALUATION_LOCKED"),
        ("DELETE FROM offers", "PUBLICATION_LOCKED"),
    ],
)
def test_accepted_evaluation_cannot_be_changed(login, sql, code):
    assert login("d3").post(ACCEPT).status_code == 201
    with pytest.raises(IntegrityError, match=code), transaction.atomic():
        execute(sql)


def test_training_view_has_both_slacks(scalar):
    """모델 학습은 이 뷰의 열 이름을 그대로 읽는다. 기존 열의 순서는 바꾸지 않는다."""
    columns = scalar(
        "SELECT string_agg(column_name, ',' ORDER BY ordinal_position) FROM information_schema.columns"
        " WHERE table_schema='freight' AND table_name='auto_training_examples'"
    )
    assert columns == (
        "offer_id,request_id,revision,run_id,deadhead_km,fare_per_km,remaining_min,"
        "load_ratio,prefers_destination,label,slack_min"
    )


def test_upgrade_keeps_v04_records(login, scalar):
    """v0.4에서 남긴 배차 기록이 있는 DB에 0004와 0005를 적용한다."""
    assert login("d3").post(ACCEPT).status_code == 201
    snapshot = "SELECT md5(string_agg(t::text, '|' ORDER BY t::text)) FROM {} t"
    tables = ("match_runs", "match_candidates", "offers", "assignments")
    executor = MigrationExecutor(connection)
    with transaction.atomic():
        # 0004와 0005가 만든 것을 걷어 내 v0.4 상태로 되돌린다.
        execute("""
            DROP FUNCTION freight.active_initial(text,timestamptz,text[]);
            DROP VIEW auto_training_examples;
            DROP TABLE initial_publications;
            DROP TRIGGER protect_candidate ON match_candidates;
            DROP TRIGGER protect_run ON match_runs;
            DROP TRIGGER run_policy_check ON match_runs;
            DROP TRIGGER offer_run_lock ON offers;
        """)
        # 0004와 그 뒤의 마이그레이션을 모두 적용 전으로 표시해 다시 실행되게 한다.
        for app, name in list(executor.recorder.applied_migrations()):
            if app == "dispatch" and name >= "0004":
                executor.recorder.record_unapplied(app, name)
    before = [scalar(snapshot.format(t)) for t in tables]
    call_command("migrate", "dispatch", verbosity=0)
    assert [scalar(snapshot.format(t)) for t in tables] == before
    assert scalar("SELECT to_regclass('freight.initial_publications') IS NOT NULL")
    assert scalar("SELECT count(*) FROM auto_training_examples") == 0
