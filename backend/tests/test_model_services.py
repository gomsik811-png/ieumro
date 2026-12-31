"""시연 구간의 시장 운임 → 화주 선택 → 시간 비교 → 공개와 실제 저장 기록."""

import pytest
from rest_framework.test import APIClient

from model import driver_model, fare
from .test_dispatch import at
from .test_matching import cards, find
from .test_slots import cold, sql

FARE = "/api/requests/fare/preview/"
SLOTS = "/api/requests/1042/slots/"
COLD = dict(origin_hub_id="DJ", destination_hub_id="BS", required_type="COLD",
            body_type="BOX", tonnage_class="T1", category_code="CHILLED_FOOD", weight_kg=800)


def test_quote_is_advisory_and_reads_server_distance(login, scalar):
    client = login("shipper")
    original = scalar("SELECT fare_krw FROM request_revisions WHERE request_id='1042'")
    for _ in range(2):
        response = client.post(FARE, COLD)
        assert response.status_code == 200, response.data
        result = response.data
        expected = fare.quote_fare(road_km=260, vehicle_type="COLD", body_type="BOX", tonnage_class="T1")
        assert (result["status"], result["route_km"], result["distance_source"]) == ("OK", 260, "DEMO")
        assert expected["estimate_krw"] == 324518
        assert result["estimate_krw"] == 324500 != original
        assert result["mae_krw"] == expected["mae_krw"]
        assert result["sample_count"] == expected["sample_count"]
        assert 0 < result["mae_krw"] < result["estimate_krw"] and result["sample_count"] > 0
    assert scalar("SELECT fare_krw FROM request_revisions WHERE request_id='1042'") == original == 312000
    assert scalar("SELECT count(*) FROM offers") == 0


@pytest.mark.parametrize(("raw", "displayed"), [
    (324500, 324500), (324549, 324500), (324550, 324600),
    (324551, 324600), (324599, 324600), (324650, 324700),
    (192486, 192500),
])
def test_reference_fare_rounds_half_up_without_changing_model(login, monkeypatch, raw, displayed):
    record = fare.quote_fare(road_km=260, vehicle_type="COLD", body_type="BOX", tonnage_class="T1")
    record["estimate_krw"] = raw
    monkeypatch.setattr(fare, "quote_fare", lambda **kwargs: record)
    response = login("shipper").post(FARE, COLD)
    assert response.status_code == 200, response.data
    assert response.data["estimate_krw"] == displayed
    assert response.data["model_version"] == record["model_version"]
    assert response.data["mae_krw"] == record["mae_krw"]
    assert record["estimate_krw"] == raw


def test_quote_permission_and_untrusted_fields(login):
    assert APIClient().post(FARE, COLD, format="json").status_code == 401
    assert login("a").post(FARE, COLD).status_code == 403
    client = login("shipper")
    for change in ({"origin_hub_id": "BS"}, {"destination_hub_id": "UNKNOWN"}, {"route_km": 12},
                   {"estimate_krw": 1}, {"weight_kg": -1}, {"weight_kg": 0}, {"weight_kg": True},
                   {"required_type": "FAKE"}, {"tonnage_class": "XXX"}, {"body_type": "FAKE"},
                   {"category_code": "FAKE"}):
        assert client.post(FARE, COLD | change).status_code == 400, change


def test_unsupported_conditions_and_boundary(login, monkeypatch, tmp_path):
    client = login("shipper")
    assert client.post(FARE, COLD | {"weight_kg": 1000}).data["status"] == "OK"
    for change, status in [
        ({"weight_kg": 1001}, "WEIGHT_OUT_OF_RANGE"), ({"destination_hub_id": "HS"}, "ROUTE_PENDING"),
        ({"body_type": "WING"}, "UNSUPPORTED_VEHICLE"), ({"required_type": "DRY"}, "CARGO_VEHICLE_MISMATCH"),
        *[({"category_code": c}, "UNSUPPORTED_CARGO") for c in ("HAZARDOUS", "CHEMICAL", "FROZEN_FOOD")],
    ]:
        response = client.post(FARE, COLD | change)
        assert response.status_code == 200, (change, response.data)
        result = response.data
        assert result["status"] == status and result["estimate_krw"] is None
    for options, expected in [
        (COLD, "냉장 차량은 1톤"),
        (COLD | {"required_type": "DRY", "category_code": "GENERAL"}, "같은 적재함 형태"),
        (COLD | {"required_type": "DRY", "category_code": "GENERAL", "body_type": "CARGO"}, "더 큰 톤급"),
    ]:
        assert expected in client.post(FARE, options | {"weight_kg": 1001}).data["message"]
    monkeypatch.setattr(fare, "ARTIFACT", tmp_path / "missing.json")
    assert client.post(FARE, COLD).data["status"] == "MODEL_UNAVAILABLE"


def test_no_demo_distance_for_real_data(login, settings):
    client = login("shipper")
    settings.DATA_MODE = "REAL"
    data = client.post(FARE, COLD).data
    assert data["status"] == "ROUTE_PENDING" and data["route_km"] is None and data["estimate_krw"] is None


def test_same_choice_at_preview_and_publish_no_private_data(login, demo, scalar):
    client = login("shipper")
    slots = client.get(SLOTS).data["slots"]
    assert [s["eligible_count"] for s in slots] == [0, 1, 2]
    assert "ranking" not in slots[0]
    for slot in slots[1:]:
        ranking = slot["ranking"]
        assert set(ranking) == {"source", "model_version", "score", "reasons", "fallback_reason"}
        assert ranking["source"] == "MODEL" and ranking["fallback_reason"] is None
        assert ranking["model_version"] == driver_model.MODEL_VERSION
    assert scalar("SELECT count(*) FROM match_runs") == 0
    for _ in range(2):
        response = find(client, pickup_at=at(demo, 11).isoformat(), submission="model-retry-1042")
        assert response.status_code == 200, response.data
    assert scalar("SELECT count(*) FROM offers WHERE request_id='1042'") == 2
    assert scalar("SELECT count(*) FROM match_runs WHERE request_id='1042'") == 1
    winner = scalar("""SELECT json_build_array(driver_id,grade,model_score,feature_snapshot->'ranking')
                       FROM match_candidates WHERE rank=1""")
    assert winner[:3] == ["B", "A", 89.0]
    assert winner[3]["score"] == slots[2]["ranking"]["score"]
    assert winner[3]["source"] == "MODEL" and winner[3]["route_km"] == 260
    assert scalar("SELECT extract(epoch FROM max(open_at)-min(open_at)) FROM offers") == 60


def test_reorder_only_inside_grade_in_actual_db(login, demo, scalar):
    # 첫 순위가 뒤바뀌어도 둘 다 같은 시각에 열리고 점수 내역은 그대로 저장돼야 한다.
    # 기사 A에게 하차 후 60분 여유와 부산 선호를 준다. 두 기사 모두 A등급이다.
    assert login("a").put("/api/driver/preferred-regions/", {"region_codes": ["26000"]}).status_code == 200
    sql("""UPDATE driver_availability SET
           available_to=available_to + interval '50 minutes' WHERE driver_id='A'""")
    client = login("shipper")
    assert client.get(SLOTS).data["slots"][2]["ranking"]["score"] == 58.4917
    assert find(client, pickup_at=at(demo, 11).isoformat()).status_code == 200
    assert scalar("SELECT json_agg(driver_id ORDER BY rank) FROM match_candidates WHERE eligible") == ["A", "B"]
    assert scalar("SELECT count(DISTINCT open_at) FROM offers") == 1
    assert scalar("""SELECT json_agg(json_build_array(grade,model_score,feature_snapshot->'ranking'->'score')
                     ORDER BY rank) FROM match_candidates WHERE eligible""") == [
        ["A", 83.2, 58.4917], ["A", 89.0, 51.4619]
    ]
    assert scalar("SELECT feature_snapshot->'ranking'->>'baseline_rank' FROM match_candidates WHERE rank=1") == "2"


def test_public_offers_reorder_by_fare_without_exposing_index(login, demo):
    shipper, driver = login("shipper"), login("b")
    eleven = at(demo, 11).isoformat()
    ids = [cold(shipper, demo, preferred_at=eleven, latest_at=eleven, fare_krw=price)
           for price in (312000, 416000)]
    mine = [c for c in cards(driver) if c["request_id"] in ids]
    assert [c["request_id"] for c in mine] == ids[::-1]
    assert all("ranking" not in c and "score" not in c for c in mine)


def test_bundle_fallback_when_a_feature_is_missing(login, demo, scalar):
    assert login("b").put("/api/driver/preferred-regions/", {"region_codes": []}).status_code == 200
    client = login("shipper")
    slots = client.get(SLOTS).data["slots"]
    assert slots[1]["ranking"]["source"] == "MODEL"
    assert slots[2]["ranking"]["source"] == "SCORE"
    assert slots[2]["ranking"]["fallback_reason"]
    assert find(client, pickup_at=at(demo, 11).isoformat()).status_code == 200
    assert scalar("""SELECT count(*) FROM match_candidates
                     WHERE feature_snapshot->'ranking'->>'fallback_reason'='MISSING_FEATURE'""") == 2


@pytest.mark.parametrize("cause", ["disabled", "missing", "invalid_output"])
def test_unavailable_model_keeps_the_same_eligible_drivers(login, settings, monkeypatch, tmp_path, cause):
    if cause == "disabled":
        settings.DRIVER_MODEL_ENABLED = False
    elif cause == "missing":
        monkeypatch.setattr(driver_model, "ARTIFACT", tmp_path / "no.json")
    else:
        monkeypatch.setattr(driver_model, "predict_driver", lambda **kw: float("nan"))
    slots = login("shipper").get(SLOTS).data["slots"]
    assert [s["eligible_count"] for s in slots] == [0, 1, 2]
    assert [s["ranking"]["source"] for s in slots[1:]] == ["SCORE", "SCORE"]
    assert slots[2]["ranking"]["score"] == 89.0
