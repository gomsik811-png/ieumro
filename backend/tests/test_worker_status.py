"""콜 작업자 감시: 작업자가 켜져 있어도 일하지 못하면 알아챈다."""

import io
import json
import time
import urllib.error
from datetime import timedelta

import pytest
from django.core.management import CommandError, call_command
from django.db import OperationalError

from dispatch import offers, worker_status
from dispatch.management.commands import run_offers

from .test_matching import at, clock, find  # noqa: F401


@pytest.fixture(autouse=True)
def state(settings, tmp_path):
    settings.OFFER_WORKER_STATE = str(tmp_path / "worker.json")
    settings.ALERT_WEBHOOK_URL = ""
    return tmp_path / "worker.json"


def work(monkeypatch, rounds=1):
    """작업자의 반복을 정한 횟수만 실제로 돌린다."""
    left = iter(range(rounds - 1))

    def sleep(_):
        if next(left, None) is None:
            raise KeyboardInterrupt

    monkeypatch.setattr(run_offers.time, "sleep", sleep)
    with pytest.raises(KeyboardInterrupt):
        call_command("run_offers", stdout=io.StringIO())


def age(state, seconds):
    jobs = json.loads(state.read_text())
    for job in jobs.values():
        job["succeeded_at"] -= seconds
    state.write_text(json.dumps(jobs))


def check(**options):
    """(문제가 없는지, 출력)"""
    out = io.StringIO()
    try:
        call_command("check_offers", stdout=out, stderr=out, **options)
    except CommandError as exc:
        return False, f"{out.getvalue()}{exc}"
    return True, out.getvalue()


def broken(*_):
    raise OperationalError("비밀이 섞인 접속 정보")


def test_worker_that_never_ran_is_a_problem():
    ok, text = check()
    assert not ok and "성공한 기록이 없음" in text


def test_running_worker_is_healthy_and_stopped_worker_is_not(monkeypatch, state):
    work(monkeypatch)
    assert check()[0]
    age(state, worker_status.STALE_SEC - 5)
    assert check()[0]
    age(state, 10)
    ok, text = check()
    assert not ok and "콜 정리: 마지막 성공" in text


def test_failures_are_counted_over_restarts_and_reset_by_success(monkeypatch, state):
    work(monkeypatch)
    real = offers.refresh_all
    monkeypatch.setattr(offers, "refresh_all", broken)
    work(monkeypatch, 3)
    work(monkeypatch, 2)
    ok, text = check()
    assert ok and "연속 실패 5번(OperationalError)" in text  # 짧은 장애는 보여 주기만 한다.
    age(state, worker_status.STALE_SEC + 1)
    ok, text = check()
    assert not ok and "비밀" not in text and "비밀" not in state.read_text()
    monkeypatch.setattr(offers, "refresh_all", real)
    work(monkeypatch)
    ok, text = check()
    assert ok and "연속 실패" not in text


def test_failure_of_one_job_is_not_hidden_by_the_other(monkeypatch):
    monkeypatch.setattr(offers, "search_waiting", broken)
    work(monkeypatch)
    ok, text = check()
    assert not ok
    assert "콜 정리: 마지막 성공" in text and "기다리는 요청의 기사 찾기: 성공한 기록이 없음" in text


def test_cause_is_logged_once(monkeypatch, caplog):
    monkeypatch.setattr(offers, "refresh_all", broken)
    work(monkeypatch, 3)
    failed = [r for r in caplog.records if r.name == "dispatch.worker_status"]
    assert [bool(r.exc_info) for r in failed] == [True, False, False]


def test_worker_keeps_cleaning_when_state_cannot_be_written(monkeypatch, settings, tmp_path):
    settings.OFFER_WORKER_STATE = str(tmp_path / "없는 폴더" / "worker.json")
    calls = []
    monkeypatch.setattr(offers, "refresh_all", lambda: calls.append(1))
    work(monkeypatch, 3)
    assert len(calls) == 3 and not check()[0]


def test_expired_offers_left_open_are_a_problem(monkeypatch, login, demo, clock):  # noqa: F811
    """작업자는 성공했다고 하지만 콜이 밀린 경우. 정리하면 다시 정상이다."""
    find(login("shipper"), pickup_at=at(demo, 11).isoformat())
    clock.go(minutes=10, seconds=30)
    real = offers.refresh_all
    monkeypatch.setattr(offers, "refresh_all", lambda: 0)
    work(monkeypatch)
    ok, text = check()
    assert ok and "가장 오래된 것 30초" in text
    clock.go(seconds=worker_status.OVERDUE_SEC)
    ok, text = check()
    assert not ok and "열려 있는 콜: 2건, 가장 오래된 것 90초" in text
    monkeypatch.setattr(offers, "refresh_all", real)
    work(monkeypatch)
    ok, text = check()
    assert ok and "열려 있는 콜: 0건" in text


def test_expired_add_on_offers_count_too(monkeypatch, scalar):
    call_command("seed_demo", reset=True, add_ons=True, date=offers.now().date() + timedelta(days=2), verbosity=0)
    from dispatch import add_ons
    from dispatch.models import Driver, Trip

    driver = Driver.objects.get(pk="G")
    assert add_ons.find(Trip.objects.get(driver=driver).pk, driver)
    later = offers.now() + timedelta(hours=1)
    monkeypatch.setattr(offers, "demo_clock", lambda: later)
    monkeypatch.setattr(add_ons, "now", lambda: later)
    count, late = worker_status.overdue()
    assert count > 0 and late > worker_status.OVERDUE_SEC
    add_ons.expire()
    assert worker_status.overdue() == (0, 0)


def test_unreadable_database_is_reported(monkeypatch, state):
    work(monkeypatch)
    monkeypatch.setattr(worker_status, "overdue", broken)
    ok, text = check()
    assert not ok and "DB를 읽지 못함(OperationalError)" in text and "비밀" not in text


def test_alert_is_sent_only_when_it_changes_and_retried_when_it_fails(monkeypatch, settings, state):
    settings.ALERT_WEBHOOK_URL = "https://hooks.invalid/secret"
    sent, up = [], [False]

    class Reply:
        __enter__ = __exit__ = lambda *_: None

    def urlopen(request, timeout):
        if not up[0]:
            raise urllib.error.URLError("https://hooks.invalid/secret")
        sent.append(json.loads(request.data)["content"])
        return Reply()

    monkeypatch.setattr(worker_status.urllib.request, "urlopen", urlopen)
    assert "secret" not in check(notify=True)[1] and sent == []
    up[0] = True
    check()  # --notify가 없으면 보내지 않는다.
    assert sent == []
    check(notify=True)
    check(notify=True)
    assert len(sent) == 1 and "문제가 있습니다" in sent[0] and "콜 정리" in sent[0]
    work(monkeypatch)
    check(notify=True)
    check(notify=True)
    assert len(sent) == 2 and "정상으로 돌아왔습니다" in sent[1]


def test_nothing_is_sent_without_an_address(monkeypatch):
    monkeypatch.setattr(worker_status.urllib.request, "urlopen", lambda *a, **k: pytest.fail("보내지 않아야 한다"))
    assert not check(notify=True)[0]


def test_damaged_state_file_is_treated_as_no_record(monkeypatch, state):
    state.write_text('{"clean": ')
    assert not check()[0]
    work(monkeypatch)
    assert check()[0]
    assert abs(json.loads(state.read_text())["clean"]["succeeded_at"] - time.time()) < 5
