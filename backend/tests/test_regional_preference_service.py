"""#43/#72: 저장한 지역과 신규 자동 추천의 실제 연결 시험."""
import pytest

from .test_dispatch import at
from .test_matching import find
from .test_slots import sql

REGIONS = "/api/driver/preferred-regions/"
SLOTS = "/api/requests/1042/slots/"


def save_regions(login, who, codes):
    response = login(who).put(REGIONS, {"region_codes": codes})
    assert response.status_code == 200, response.data


@pytest.mark.parametrize("regions,expected", [
    (["30000", "26000"], [True, True, 10, "REGISTERED_REGIONS"]),
    (["30000"], [True, False, 7.5, "REGISTERED_REGIONS"]),
    (["26000"], [False, True, 7.5, "REGISTERED_REGIONS"]),
    (["11000"], [False, False, 0, "REGISTERED_REGIONS"]),
    ([], [None, None, 5, "UNREGISTERED"]),
])
def test_region_save_is_next_recommendation_input(login, demo, scalar, regions, expected):
    save_regions(login, "b", regions)
    # 지난 운행의 하차지 선호와 독립적으로 등록 지역을 조회해야 한다.
    sql("UPDATE driver_availability SET prefers_destination=FALSE WHERE driver_id='B'")
    client = login("shipper")
    preview = client.get(SLOTS)
    assert preview.status_code == 200 and preview.data["slots"][2]["eligible_count"] == 2
    assert find(client, pickup_at=at(demo, 11).isoformat()).status_code == 200
    assert scalar("SELECT model_version FROM match_runs WHERE request_id='1042'") == "score-v1.2"
    assert scalar("""SELECT json_build_array(prefers_origin,prefers_destination,score_parts->'preference',
                                       feature_snapshot->>'preference_source')
                     FROM match_candidates WHERE driver_id='B'""") == expected
    assert scalar("SELECT count(*) FROM offers WHERE request_id='1042'") == 2
    before = scalar("SELECT json_agg(c ORDER BY driver_id) FROM match_candidates c")
    # 지역 변경 후에도 이미 발송한 점수와 공개 등급은 보존한다.
    save_regions(login, "b", ["41460"])
    assert scalar("SELECT json_agg(c ORDER BY driver_id) FROM match_candidates c") == before


@pytest.mark.parametrize("missing_side", ["DJ", "BS"])
def test_missing_region_is_not_nonpreference(login, demo, scalar, missing_side):
    sql(f"UPDATE hubs SET region_code=NULL WHERE hub_id='{missing_side}'")
    client = login("shipper")
    preview = client.get(SLOTS)
    assert preview.status_code == 200 and preview.data["slots"][2]["eligible_count"] == 2
    assert preview.data["slots"][2]["ranking"]["source"] == "SCORE"
    assert find(client, pickup_at=at(demo, 11).isoformat()).status_code == 200
    assert scalar("""SELECT json_build_array(prefers_origin,prefers_destination,
                       score_parts->'preference',feature_snapshot->>'preference_source',
                       feature_snapshot->'ranking'->>'fallback_reason')
                       FROM match_candidates WHERE driver_id='B'""") == [
        None, None, 5, "MISSING_REGION", "MISSING_FEATURE",
    ]


def test_empty_candidate_evaluation_still_records_regional_version(login, demo, scalar):
    sql("UPDATE drivers SET approval_status='PENDING'")
    client = login("shipper")
    response = find(client, pickup_at=at(demo, 11).isoformat())
    assert response.status_code == 200, response.data
    assert scalar("SELECT model_version FROM match_runs WHERE request_id='1042'") == "score-v1.2"
    assert scalar("SELECT eligible_count FROM match_runs WHERE request_id='1042'") == 0
