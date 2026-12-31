"""#91의 경로 판정 실패를 같은 시연 입력으로 반복해 쓰기 전후를 비교한다."""
import re

import pytest

from dispatch import trip_progress
from dispatch.models import (
    Assignment, DeliveryApproval, DeliveryCode, DeliveryConfirmation, Settlement, TransportEvent,
)
from model.trip_progress import ProgressError

from .test_add_ons import g, scenario  # noqa: F401
from .test_dispatch import race
from .test_proofs import media, send  # noqa: F401
from .test_schedule_api import Send
from .test_transport import move
from .test_trip_progress import _accept, _signed


def _snapshot(trip):
    # 응답만으로는 인수 번호, 인수 확인, 정산 등 부분 저장을 알 수 없다.
    rows = Assignment.objects.filter(trip=trip).order_by("request_id")
    return (
        list(rows.values_list("request_id", "request__status", "arrived_at", "completed_at")),
        *[list(model.objects.filter(assignment__trip=trip).order_by("pk").values_list())
          for model in (TransportEvent, DeliveryCode, DeliveryApproval, DeliveryConfirmation, Settlement)],
    )


def _unavailable(*args, **kwargs):
    raise ProgressError("ROUTE_INCONSISTENT")


def _action(g, login, scenario, step):
    bases = _signed(g, login, _accept(g, scenario))
    base, owner = bases["1052"]
    move(g, bases["1051"][0], "LOADED", "IN_TRANSIT")
    if step == "SKIP":
        return g, bases["1061"][0] + "/status/", {"status": "LOADED"}
    if step == "LOAD":
        return g, base + "/status/", {"status": "LOADED"}
    move(g, base, "LOADED")
    if step == "START":
        return g, base + "/status/", {"status": "IN_TRANSIT"}
    move(g, base, "IN_TRANSIT")
    for rid in ("1061", "1053"):
        move(g, bases[rid][0], "LOADED", "IN_TRANSIT")
    if step == "ARRIVE":
        return g, base + "/arrive/", {}
    assert g.post(base + "/arrive/").status_code == 200
    if step == "APPROVE":
        assert send(g, base + "/proofs/").status_code == 201
        assert g.post(base + "/receipt-exception/", {"reason": "수신 지연"}).status_code == 200
        return owner, base + "/receipt-exception/decide/", {"status": "APPROVED"}
    messages = owner.get("/api/requests/1052/receiver-messages/").data
    code = "".join(re.search(r"인수 번호 (\d{3}) (\d{3})", messages[-1]["body"]).groups())
    return g, base + "/receipt-code/verify/", {"code": code}


@pytest.mark.parametrize("step", ["SKIP", "LOAD", "START", "ARRIVE", "VERIFY", "APPROVE"])
def test_route_failure_and_recovery(g, login, scenario, monkeypatch, step, record_property):
    client, url, payload = _action(g, login, scenario, step)
    before = _snapshot(scenario)
    with monkeypatch.context() as patch:
        patch.setattr(trip_progress, "read_progress", _unavailable)
        blocked = client.post(url, payload)
    changed = before != _snapshot(scenario)
    record_property("http", blocked.status_code)
    record_property("changed", int(changed))
    assert (blocked.status_code, blocked.data.get("code"), changed) == (409, "ROUTE_REVIEW_REQUIRED", False)
    assert "next_request_id" not in blocked.data
    retry = client.post(url, payload)
    if step == "SKIP":
        assert (retry.status_code, retry.data["code"], retry.data["next_request_id"]) == (
            409, "WRONG_ROUTE_ACTION", "1052",
        )
        assert before == _snapshot(scenario)
    else:
        assert retry.status_code == 200, retry.data
        after = _snapshot(scenario)
        assert after != before
        assert client.post(url, payload).status_code == 200
        assert after == _snapshot(scenario)


@pytest.mark.parametrize("issue", ["stale", "finished", "unknown"])
def test_no_write_if_projection_is_unusable(g, login, scenario, monkeypatch, issue):
    client, url, data = _action(g, login, scenario, "LOAD")
    before = _snapshot(scenario)
    projection = trip_progress.read_progress(scenario.pk)

    def read(trip_id):
        if issue == "unknown":
            raise ProgressError("UNKNOWN")
        if issue == "finished":
            return {**projection, "next_stop": None}
        return {**projection, "route_revision": projection["route_revision"] - 1}

    monkeypatch.setattr(trip_progress, "read_progress", read)
    response = client.post(url, data)
    expected = "STALE_ROUTE" if issue == "stale" else "ROUTE_REVIEW_REQUIRED"
    assert (response.status_code, response.data["code"]) == (409, expected)
    assert before == _snapshot(scenario)


@pytest.mark.parametrize("step", ["LOAD", "START", "ARRIVE", "VERIFY", "APPROVE"])
def test_concurrent_retries_make_one_change(g, login, scenario, step):
    client, url, payload = _action(g, login, scenario, step)
    before = _snapshot(scenario)
    responses = race([(Send(client.post, payload), url) for _ in range(2)])
    assert [response.status_code for response in responses] == [200, 200]
    after = _snapshot(scenario)
    # 상태, 운송 이벤트, 인수 번호, 승인, 인수 확인, 정산 순서
    assert before[0] != after[0]
    delta = tuple(len(new) - len(old) for old, new in zip(before[1:], after[1:]))
    assert delta == {
        "LOAD": (1, 0, 0, 0, 0), "START": (1, 0, 0, 0, 0),
        "ARRIVE": (0, 1, 0, 0, 0),
        "VERIFY": (1, 0, 0, 1, 1), "APPROVE": (1, 0, 0, 1, 1),
    }[step]


def test_shipper_cannot_see_another_order_during_recovery(g, login, scenario, settings, monkeypatch):
    bases = _signed(g, login, _accept(g, scenario))
    base, client = bases["1052"]
    for rid in ("1051", "1052"):
        move(g, bases[rid][0], "LOADED", "IN_TRANSIT")
    # 구버전처럼 1061 상차 전에 1052에 도착한 이력만 만든 뒤 실제 검사를 복원한다.
    with monkeypatch.context() as patch:
        patch.setattr(trip_progress, "guard", lambda *args: None)
        assert g.post(base + "/arrive/").status_code == 200
    assert send(g, base + "/proofs/").status_code == 201
    assert g.post(base + "/receipt-exception/", {"reason": "수신 지연"}).status_code == 200
    url, payload = base + "/receipt-exception/decide/", {"status": "APPROVED"}
    scenario.refresh_from_db()
    settings.TRIP_HISTORY_RECOVERY = [f"DEMO:{scenario.pk}:{scenario.current_route_revision}"]
    assert trip_progress.next_request(scenario.pk) == "1061"
    before = _snapshot(scenario)
    response = client.post(url, payload)
    assert (response.status_code, response.data["code"]) == (409, "ROUTE_REVIEW_REQUIRED")
    assert "1061" not in str(response.data) and "next_request_id" not in response.data
    assert _snapshot(scenario) == before
