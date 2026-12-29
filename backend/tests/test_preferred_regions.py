"""거점의 지역과 기사의 선호 지역(이슈 #43)."""

from pathlib import Path

import pytest
from django.core.management import call_command
from django.db import IntegrityError, transaction

from dispatch.management.commands import seed_demo
from dispatch.models import DriverPreferredRegion, Hub, Region

from .test_cargo_volume_db import execute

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
    assert "A" not in {driver for driver, _ in chosen}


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
    assert DriverPreferredRegion.objects.filter(driver_id="A").count() == 2
    for wrong in ("41460", "99999"):  # 이미 고른 지역, 목록에 없는 지역
        with pytest.raises(IntegrityError), transaction.atomic():
            execute(add, wrong)
    with pytest.raises(IntegrityError), transaction.atomic():
        execute("UPDATE hubs SET region_code='99999' WHERE hub_id='YI'")
