"""격리 DEMO DB에서 보류 목록·자동 재탐색 부하를 재현하는 선택형 시험.

IEUMRO_HOLD_BENCH=1 환경에서 pytest tests/test_hold_benchmark.py -s 로 실행한다.
외부 API 호출을 하지 않으며 실제 데이터·서버에서 실행하지 않는다.
"""
import json
import os
from statistics import median
from time import perf_counter

import pytest
from django.core.cache import cache
from django.db import connection
from django.test.utils import CaptureQueriesContext

from dispatch import offers
from dispatch.models import Offer, Request
from .test_dispatch import at, new_request


def sample(operation, validate, *, clear=False, repeats=5):
    samples = []
    for _ in range(repeats):
        if clear:
            cache.clear()
        start = perf_counter()
        with CaptureQueriesContext(connection) as captured:
            value = operation()
        elapsed = round((perf_counter() - start) * 1000, 1)
        validate(value)
        samples.append({"ms": elapsed, "queries": len(captured)})
    return {
        "median_ms": median(row["ms"] for row in samples),
        "max_ms": max(row["ms"] for row in samples),
        "queries": [row["queries"] for row in samples],
        "samples_ms": [row["ms"] for row in samples],
    }


@pytest.mark.skipif(os.environ.get("IEUMRO_HOLD_BENCH") != "1", reason="explicit isolated load benchmark")
def test_hold_list_and_worker(login, demo, settings):
    assert settings.DATA_MODE == "DEMO"
    shipper = login("shipper")
    hold_ids = []
    results = []
    for count in (0, 5, 50):
        while len(hold_ids) < count:
            registration = new_request(
                shipper, demo, origin_hub_id="GJ", destination_hub_id="GN",
                required_type="DRY", weight_kg=700, fare_krw=500000, dispatch_mode="AUTO",
                preferred_at=at(demo, 13).isoformat(), latest_at=at(demo, 14).isoformat(),
            )
            assert registration.status_code == 201, registration.data
            assert registration.data["status"] == "ON_HOLD", registration.data
            rid = registration.data["request_id"]
            assert shipper.put(f"/api/requests/{rid}/waiting/", {"waiting": True}).data["waiting"]
            hold_ids.append(rid)

        def validate_list(response):
            assert response.status_code == 200, response.data
            held = [r for r in response.data if r["status"] == "ON_HOLD"]
            assert len(held) == count
            assert all(r["hold"]["available_slot_count"] == 0 for r in held)
            assert all(r["waiting"] for r in held)

        def validate_worker(sent):
            assert sent == 0

        result = {
            "held": count,
            "list_cold": sample(lambda: shipper.get("/api/requests/"), validate_list, clear=True),
            "list_warm": sample(lambda: shipper.get("/api/requests/"), validate_list),
            "search_waiting": sample(offers.search_waiting, validate_worker),
        }
        if hold_ids:
            def validate_detail(response):
                assert response.status_code == 200
                assert response.data["status"] == "ON_HOLD"
                assert response.data["hold"]["available_slot_count"] == 0
            result["detail"] = sample(
                lambda: shipper.get(f"/api/requests/{hold_ids[0]}/"), validate_detail
            )
        results.append(result)
        assert Request.objects.filter(status="ON_HOLD", wait_for_driver=True).count() == count
        assert not Offer.objects.filter(request_id__in=hold_ids).exists()
    print("HOLD_BENCH=" + json.dumps(results, ensure_ascii=False), flush=True)
