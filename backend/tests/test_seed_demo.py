"""시연 초기화: 지울 것을 먼저 보여 주고, 시연 자료가 아닌 것이 있으면 하나도 지우지 않는다."""

import io
from datetime import timedelta

import pytest
from django.core.management import CommandError, call_command
from django.utils import timezone

from dispatch.management.commands import seed_demo
from dispatch.models import Hub, Request, RequestRevision


def reset(**options):
    out = io.StringIO()
    call_command("seed_demo", reset=True, stdout=out, **options)
    return out.getvalue()


def test_date_defaults_to_tomorrow():
    reset()
    day = timezone.localtime(RequestRevision.objects.get(request_id="1041").selected_pickup_at).date()
    assert day == timezone.localdate() + timedelta(days=1)


def test_shows_what_will_be_deleted():
    out = reset()
    assert "requests 3건" in out and "drivers 8건" in out and "로그인 계정 9개" in out
    assert "cargo_categories" not in out  # 코드표는 남긴다


@pytest.mark.parametrize("answer, kept", [("n", True), ("", True), ("y", False)])
def test_asks_before_deleting_on_a_terminal(monkeypatch, answer, kept):
    monkeypatch.setattr(seed_demo.sys.stdin, "isatty", lambda: True, raising=False)
    monkeypatch.setattr("builtins.input", lambda _: answer)
    Request.objects.filter(pk="1043").update(receiver_name="지워질 값", receiver_phone="010-0000-0000")
    if kept:
        with pytest.raises(CommandError, match="취소"):
            reset()
    else:
        reset()
    assert (Request.objects.get(pk="1043").receiver_name == "지워질 값") is kept


def test_no_input_does_not_ask(monkeypatch):
    monkeypatch.setattr(seed_demo.sys.stdin, "isatty", lambda: True, raising=False)
    monkeypatch.setattr("builtins.input", lambda _: pytest.fail("묻지 않아야 한다"))
    reset(no_input=True)


def test_public_hubs_are_kept_unless_asked():
    Hub.objects.create(hub_id="APC-003", hub_type="APC", name="공공 거점", address="주소", data_mode="PUBLIC")
    with pytest.raises(CommandError, match="hubs 1건.*--delete-public"):
        reset()
    assert Hub.objects.filter(pk="APC-003").exists() and Request.objects.count() == 3
    reset(delete_public=True)
    assert not Hub.objects.filter(pk="APC-003").exists()


def test_real_data_anywhere_stops_reset(scalar):
    """기사와 요청 말고 다른 테이블에만 있어도 멈춘다."""
    Hub.objects.filter(pk="GN").update(data_mode="PUBLIC")
    Request.objects.filter(pk="1043").update(data_mode="REAL")
    try:
        with pytest.raises(CommandError, match="requests 1건"):
            reset(delete_public=True)
        assert Request.objects.count() == 3
    finally:
        Request.objects.filter(pk="1043").update(data_mode="DEMO")
        Hub.objects.filter(pk="GN").update(data_mode="DEMO")
