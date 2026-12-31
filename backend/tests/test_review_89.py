"""종합 점검(이슈 89)에서 찾은 서버 문제의 재현 시험."""

from types import SimpleNamespace

import pytest
from django.core.cache import cache
from django.db import connection
from django.test.utils import CaptureQueriesContext

from dispatch import offers, payments, places
from dispatch.errors import Conflict
from dispatch.models import Request

from .test_dispatch import new_request
from .test_matching import cold, find
from .test_places import HWASEONG, YONGIN, kakao  # noqa: F401


def test_retry_returns_the_first_result_even_when_kakao_is_down(login, demo, kakao, monkeypatch):  # noqa: F811
    shipper = login("shipper")
    first = new_request(shipper, demo, **YONGIN, **HWASEONG, submission_id="once")
    assert first.status_code == 201, first.data
    cache.clear()

    def down(*_):
        raise places._unavailable()

    monkeypatch.setattr(places, "_fetch", down)
    again = new_request(shipper, demo, **YONGIN, **HWASEONG, submission_id="once")
    assert (again.status_code, again.data["request_id"]) == (200, first.data["request_id"])
    changed = new_request(shipper, demo, **YONGIN, **HWASEONG, submission_id="once", fare_krw=1)
    assert (changed.status_code, changed.data["code"]) == (409, "SUBMISSION_CONFLICT")
    assert Request.objects.filter(shipper_id="S1").count() == 4


def test_retry_continues_a_search_that_was_cut_off(login, demo, monkeypatch):
    """자동 추천 등록이 저장된 뒤 기사 찾기가 끊겼다. 같은 번호로 다시 보내면 기사 찾기까지 끝낸다."""
    shipper = login("shipper")
    with monkeypatch.context() as cut:
        cut.setattr(offers, "find_after_signup", lambda *_: None)
        first = new_request(shipper, demo, dispatch_mode="AUTO", submission_id="auto-once")
    assert (first.status_code, first.data["status"]) == (201, "OPEN")
    again = new_request(shipper, demo, dispatch_mode="AUTO", submission_id="auto-once")
    assert (again.status_code, again.data["request_id"]) == (200, first.data["request_id"])
    assert again.data["status"] == "OFFERING"


def test_list_does_not_evaluate_drivers_again_for_every_refresh(login, demo):
    """보류 한 건마다 모든 기사를 다시 평가하지 않는다. 상세를 열면 새로 확인한다."""
    shipper = login("shipper")
    cache.clear()
    find(shipper, "1043")

    def queries(url):
        with CaptureQueriesContext(connection) as seen:
            assert shipper.get(url).status_code == 200
        return len(seen)

    shipper.get("/api/requests/")
    one = queries("/api/requests/")
    for number in range(4):
        rid = cold(shipper, demo, origin_hub_id="GJ", destination_hub_id="GN", required_type="DRY", cargo_category="식품",
                   submission_id=f"hold-{number}")
        assert shipper.get(f"/api/requests/{rid}/").data["status"] == "ON_HOLD"
    shipper.get("/api/requests/")
    assert queries("/api/requests/") <= one + 2
    assert queries("/api/requests/1043/") > one


def test_mock_payment_never_settles_real_money():
    real = SimpleNamespace(request=SimpleNamespace(data_mode="REAL"))
    with pytest.raises(Conflict) as refused:
        payments.pay(real, "k", 1000, "APPROVE")
    assert (refused.value.status_code, refused.value.payload["code"]) == (503, "PAYMENT_UNAVAILABLE")
