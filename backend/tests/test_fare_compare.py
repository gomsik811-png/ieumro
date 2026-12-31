"""운임만 바꾸는 비교. 한 시점의 적격 집합과 개별 미리보기가 일치해야 한다."""

from unittest.mock import patch

from django.db import DatabaseError
from rest_framework.test import APIClient

from dispatch import recommend
from model import fare
from .test_dispatch import at

URL = "/api/requests/fare/compare/"
SLOTS = "/api/requests/slots/preview/"


def body(day, **changes):
    return {
        "request": {
            "origin_hub_id": "DJ", "destination_hub_id": "BS", "cargo_category": "냉장 식품",
            "required_type": "COLD", "weight_kg": 800, "category_code": "CHILLED_FOOD",
            "preferred_at": at(day, 10).isoformat(), "latest_at": at(day, 11).isoformat(),
            "dispatch_mode": "AUTO", "fare_krw": 312000, **changes,
        },
        "body_type": "BOX", "tonnage_class": "T1", "custom_fare_krw": 364000,
    }


def test_single_snapshot_matches_individual_previews(login, demo, scalar):
    client, data = login("shipper"), body(demo)

    def counts():
        return [scalar(f"SELECT count(*) FROM {table}") for table in
                ("requests", "request_revisions", "offers", "match_runs", "assignments", "contracts")]

    before = counts()
    with (patch.object(recommend, "db_now", wraps=recommend.db_now) as clock,
          patch.object(recommend, "shifts_for", wraps=recommend.shifts_for) as shifts,
          patch.object(recommend, "compare_slots", wraps=recommend.compare_slots) as compare):
        response = client.post(URL, data)
        assert response.status_code == 200, response.data
        assert clock.call_count == shifts.call_count == compare.call_count == 1
    for field in ["driver_id", "availability_id", "feature_snapshot", "vehicle_id", "loading_requester"]:
        assert field not in str(response.data)
    rows = response.data["scenarios"]
    assert [r["source"] for r in rows] == ["CURRENT", "MODEL", "CUSTOM"]
    assert [r["fare_krw"] for r in rows] == [312000, 324500, 364000]
    assert response.data["fare_preview"]["estimate_krw"] == 324500
    for row in rows:
        slots = row["slots"]
        assert [s["eligible_count"] for s in slots] == [0, 1, 2]
        assert "ranking" not in slots[0] and slots[0]["reason_codes"]
        assert slots == client.post(SLOTS, data["request"] | {"fare_krw": row["fare_krw"]}).data["slots"]
    assert len({r["slots"][1]["ranking"]["score"] for r in rows}) == 3
    assert counts() == before


def test_same_amount_collapses_and_mixed_scales_stay_separate(login, demo, settings):
    client, data = login("shipper"), body(demo)
    quote = client.post(URL, data).data["fare_preview"]["estimate_krw"]
    for current, custom, sources in [
        (quote, quote, ["CURRENT"]), (0, 0, ["CURRENT", "MODEL"]),
        (312000, quote, ["CURRENT", "MODEL"]), (0, 10**9, ["CURRENT", "MODEL", "CUSTOM"]),
    ]:
        rows = client.post(URL, body(demo, fare_krw=current) | {"custom_fare_krw": custom}).data["scenarios"]
        assert [r["source"] for r in rows] == sources
        if current == 0:
            assert rows[0]["slots"][1]["ranking"]["source"] == "SCORE"
            assert rows[1]["slots"][1]["ranking"]["source"] == "MODEL"
        if custom == 10**9:
            assert rows[-1]["slots"][1]["ranking"]["source"] == "SCORE"
    settings.DRIVER_MODEL_ENABLED = False
    rows = client.post(URL, data).data["scenarios"]
    assert all(row["slots"][1]["ranking"]["source"] == "SCORE" for row in rows)


def test_rounding_is_applied_only_to_reference_and_deduplicates_final_amount(login, demo):
    client = login("shipper")
    response = client.post(URL, body(demo, fare_krw=312018) | {"custom_fare_krw": 364097})
    assert response.status_code == 200, response.data
    assert [(r["source"], r["fare_krw"]) for r in response.data["scenarios"]] == [
        ("CURRENT", 312018), ("MODEL", 324500), ("CUSTOM", 364097),
    ]
    # 화주가 이미 같은 참고 운임을 입력했다면 MODEL 비교를 중복 생성하지 않는다.
    response = client.post(URL, body(demo, fare_krw=324500) | {"custom_fare_krw": 324518})
    assert [(r["source"], r["fare_krw"]) for r in response.data["scenarios"]] == [
        ("CURRENT", 324500), ("CUSTOM", 324518),
    ]


def test_limits_permissions_untrusted_inputs_and_unknown_route(login, demo, settings):
    data = body(demo)
    assert APIClient().post(URL, data, format="json").status_code == 401
    assert login("a").post(URL, data).status_code == 403
    client = login("shipper")
    invalid = [body(demo, **{k: v}) for k, v in [
        ("dispatch_mode", "DIRECT"), ("submission_id", "x"), ("route_km", 99), ("driver_id", "X"),
        ("fare_krw", -1), ("fare_krw", 10**9 + 1), ("weight_kg", 0), ("category_code", "INVALID"),
        ("length_cm", 2), ("latest_at", at(demo, 9).isoformat()), ("origin_hub_id", "BS"),
    ]]
    invalid += [data | {"custom_fare_krw": v} for v in (True, -1, 1.5, 10**9 + 1, None, "")] + [
        data | {"body_type": "INVALID"}, data | {"tonnage_class": "INVALID"},
        data | {"estimate_krw": 1}, data | {"evaluated_at": "tomorrow"}, data | {"request": []},
    ]
    for case in invalid:
        assert client.post(URL, case).status_code == 400, case
    # 정해 둔 구간이 아니면 도로를 조회한다. 시험에는 길찾기 키가 없어 거리를 확인하지 못한다.
    unknown = client.post(URL, body(demo, destination_hub_id="HS"))
    assert (unknown.status_code, unknown.data["code"]) == (503, "ROUTE_UNAVAILABLE")
    settings.DATA_MODE = "REAL"
    assert client.post(URL, data).status_code == 400


def test_unavailable_model_vs_candidate_lookup_failure(login, demo, monkeypatch, tmp_path):
    client = login("shipper")
    for change in ({"category_code": "FROZEN_FOOD"}, {"weight_kg": 1001}):
        response = client.post(URL, body(demo, **change))
        assert [r["source"] for r in response.data["scenarios"]] == ["CURRENT", "CUSTOM"]
    data = body(demo)
    del data["custom_fare_krw"]
    monkeypatch.setattr(fare, "ARTIFACT", tmp_path / "missing")
    response = client.post(URL, data)
    assert response.data["fare_preview"]["status"] == "MODEL_UNAVAILABLE"
    assert [r["source"] for r in response.data["scenarios"]] == ["CURRENT"]
    with patch.object(recommend, "shifts_for", side_effect=DatabaseError("internal details")):
        failed = client.post(URL, data)
        assert failed.status_code == 503 and "internal details" not in str(failed.data)
