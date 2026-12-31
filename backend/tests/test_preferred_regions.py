"""거점의 지역과 기사의 선호 지역(이슈 #43)."""

from pathlib import Path

import pytest
from django.core.management import call_command
from django.db import IntegrityError, transaction

from dispatch.management.commands import seed_demo
from dispatch.models import DriverPreferredRegion, Hub, Region

from .test_cargo_volume_db import execute
from .test_dispatch import at, race

SQL = Path(seed_demo.__file__).resolve().parents[2] / "sql" / "0019_preferred_regions.sql"
CODES = ["11000", "41460", "41590", "51150", "30000", "44130", "12300", "27000", "26000"]
HUBS = {"YI": "41460", "HS": "41590", "BS": "26000", "GN": "51150", "DJ": "30000", "GJ": "12300"}


def codes():
    return list(Region.objects.order_by("sort_order").values_list("code", flat=True))


def hubs():
    return dict(Hub.objects.values_list("hub_id", "region_id"))


def test_regions_survive_demo_reset_and_demo_values_are_filled(demo):
    call_command("seed_demo", reset=True, date=demo, verbosity=0)
    assert codes() == CODES
    assert hubs() == HUBS
    # 화면은 지금 area를 보여 준다. 지역 이름과 어긋나면 안 된다.
    assert all(hub.region.name == hub.area for hub in Hub.objects.select_related("region"))
    chosen = set(DriverPreferredRegion.objects.values_list("driver_id", "region_id"))
    assert ("D3", "41590") in chosen
    # #72: 모든 시연 기사에 선호 지역을 등록한다. A는 두 거점 외 서울을 선호한다.
    assert ("A", "11000") in chosen
    assert {driver for driver, _ in chosen} == {"A", "B", "C", "D", "D1", "D3", "E", "F"}


def test_migration_fills_existing_hubs_by_address_and_can_run_again(demo):
    execute("UPDATE hubs SET region_code=NULL")
    execute(
        "INSERT INTO hubs(hub_id,hub_type,name,address,data_mode) VALUES"
        " ('X1','APC','x','경기도 광주시 북구 1','DEMO'),('X2','APC','x','충청남도 천안시 동남구 1','DEMO'),"
        " ('X3','WAREHOUSE','x','천안 (가상)','DEMO'),('X4','APC','x','전남광주통합특별시 북구 1','DEMO'),"
        " ('X5','APC','x','전남광주통합특별시 순천시 1','DEMO')"
    )
    for _ in range(2):
        execute(SQL.read_text(encoding="utf-8"))
    assert hubs() == HUBS | {"X1": None, "X2": "44130", "X3": "44130", "X4": "12300", "X5": None}
    assert codes() == CODES


def test_driver_can_choose_many_listed_regions_once_each(demo):
    add = "INSERT INTO driver_preferred_regions(driver_id,region_code) VALUES ('A',%s)"
    execute(add, "41460")
    execute(add, "41590")
    assert set(DriverPreferredRegion.objects.filter(driver_id="A").values_list("region_id", flat=True)) == {"11000", "41460", "41590"}
    for wrong in ("41460", "99999"):  # 이미 고른 지역, 목록에 없는 지역
        with pytest.raises(IntegrityError), transaction.atomic():
            execute(add, wrong)
    with pytest.raises(IntegrityError), transaction.atomic():
        execute("UPDATE hubs SET region_code='99999' WHERE hub_id='YI'")


MINE = "/api/driver/preferred-regions/"


def chosen(response):
    assert response.status_code == 200, response.data
    return [row["code"] for row in response.data]


def test_region_list_hides_unused(login, demo):
    client = login("shipper")
    assert chosen(client.get("/api/regions/")) == CODES
    assert client.get("/api/regions/").data[0] == {"code": "11000", "name": "서울", "full_name": "서울특별시"}
    Region.objects.filter(pk="44130").update(active=False)
    try:
        assert "44130" not in chosen(client.get("/api/regions/"))
    finally:  # 코드표는 시연 자료를 다시 넣어도 그대로라 되돌려 둔다.
        Region.objects.filter(pk="44130").update(active=True)


def test_driver_replaces_own_regions(login, demo):
    a, d3 = login("a"), login("d3")
    before = chosen(d3.get(MINE))
    assert chosen(a.get(MINE)) == ["11000"]
    assert chosen(a.put(MINE, {"region_codes": ["26000", "41460", "26000"]})) == ["41460", "26000"]
    kept = DriverPreferredRegion.objects.get(driver_id="A", region_id="26000").created_at
    assert chosen(a.put(MINE, {"region_codes": ["26000", "11000"]})) == ["11000", "26000"]
    assert DriverPreferredRegion.objects.get(driver_id="A", region_id="26000").created_at == kept
    assert chosen(d3.get(MINE)) == before
    assert chosen(a.put(MINE, {"region_codes": []})) == chosen(a.get(MINE)) == []


def test_wrong_regions_change_nothing(login, demo):
    a = login("a")
    a.put(MINE, {"region_codes": ["41460"]})
    for wrong in ({"region_codes": ["26000", "99999"]}, {"region_codes": None}, {"region_codes": "26000"}, {}):
        response = a.put(MINE, wrong)
        assert response.status_code == 400 and response.data["code"] == "INVALID_INPUT", response.data
    assert chosen(a.get(MINE)) == ["41460"]
    assert login("shipper").put(MINE, {"region_codes": []}).status_code == 403


def test_hidden_region_can_be_kept_but_not_added(login, demo):
    a, d3 = login("a"), login("d3")
    a.put(MINE, {"region_codes": ["44130"]})
    Region.objects.filter(pk="44130").update(active=False)
    try:
        assert chosen(a.put(MINE, {"region_codes": ["44130", "11000"]})) == ["11000", "44130"]
        assert d3.put(MINE, {"region_codes": ["44130"]}).status_code == 400
    finally:
        Region.objects.filter(pk="44130").update(active=True)


def test_two_saves_at_once_do_not_mix(login, demo):
    class Save:
        def __init__(self, codes):
            self.client, self.codes = login("a"), codes

        def post(self, url):
            return self.client.put(url, {"region_codes": self.codes})

    lists = [["41460", "11000"], ["26000", "11000"]]
    for _ in range(5):
        login("a").put(MINE, {"region_codes": []})
        assert [r.status_code for r in race([(Save(codes), MINE) for codes in lists])] == [200, 200]
        assert set(chosen(login("a").get(MINE))) in [set(codes) for codes in lists]


@pytest.mark.parametrize(("regions", "expected"), [
    (["30000", "26000"], [True, True, "10", 77.3, "A"]),
    (["30000"], [True, False, "7.5", 74.8, "A"]),
    (["26000"], [False, True, "7.5", 74.8, "A"]),
    ([], [None, None, "5", 72.3, "A"]),
    (["11000"], [False, False, "0", 67.3, "B"]),
])
def test_chosen_regions_change_the_score_but_never_block(login, demo, scalar, regions, expected):
    """1042(대전 → 부산, 11시)에서 기사 A의 점수. 명현 님이 확인한 값과 같아야 한다(#43)."""
    assert login("a").put(MINE, {"region_codes": regions}).status_code == 200
    found = login("shipper").post("/api/requests/1042/matchings/", {
        "expected_revision": 1, "submission_id": "region", "pickup_at": at(demo, 11).isoformat()})
    assert found.status_code == 200, found.data
    row = scalar("""SELECT json_build_array(prefers_origin,prefers_destination,score_parts->>'preference',model_score,grade,eligible)
                    FROM match_candidates JOIN match_runs USING(run_id) WHERE request_id='1042' AND driver_id='A'""")
    assert (row[:2], float(row[2]), row[3:]) == (expected[:2], float(expected[2]), [*expected[3:], True])
    assert scalar("SELECT model_version FROM match_runs WHERE request_id='1042'") == "score-v1.2"


def test_unknown_hub_region_is_treated_as_not_chosen(login, demo, scalar):
    execute("UPDATE hubs SET region_code=NULL WHERE hub_id='DJ'")
    assert login("shipper").post("/api/requests/1042/matchings/", {"expected_revision": 1, "submission_id": "r"}).status_code == 200
    assert scalar("SELECT count(*) FROM match_candidates WHERE prefers_origin IS NOT NULL OR prefers_destination IS NOT NULL") == 0
