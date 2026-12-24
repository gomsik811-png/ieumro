"""적재함 형태, 톤급, 기사 차량(이슈 #32)."""

from pathlib import Path

import pytest
from django.core.management import call_command
from django.db import IntegrityError, connection, transaction

from dispatch.management.commands import seed_demo
from dispatch.models import BodyType, TonnageClass, Vehicle

from .test_cargo_volume_db import execute

SQL = Path(seed_demo.__file__).resolve().parents[2] / "sql" / "0015_vehicle_types.sql"
CODES = (
    ["CARGO", "TARP", "BOX", "WING", "TRAILER"],
    ["T0_5", "T1", "T1_4", "T2_5", "T3_5", "T5", "T11"],
)


def codes():
    return (
        list(BodyType.objects.order_by("sort_order").values_list("code", flat=True)),
        list(TonnageClass.objects.order_by("size_rank").values_list("code", flat=True)),
    )


def links():
    with connection.cursor() as cursor:
        cursor.execute("SELECT driver_id,vehicle_id FROM driver_vehicles")
        return set(cursor.fetchall())


def test_lists_survive_demo_reset_and_demo_vehicles_are_filled(demo):
    assert codes() == CODES
    call_command("seed_demo", reset=True, date=demo, verbosity=0)
    assert codes() == CODES
    d3 = Vehicle.objects.get(pk="V-D3")
    assert (d3.body_type.name, d3.tonnage_class.name) == ("윙바디", "3.5톤")
    assert not Vehicle.objects.filter(body_type=None).exists()
    assert not Vehicle.objects.filter(tonnage_class=None).exists()


@pytest.mark.parametrize("column", ["body_type", "tonnage_class"])
def test_only_listed_code_is_stored_and_empty_is_allowed(demo, column):
    execute(f"UPDATE vehicles SET {column}=NULL WHERE vehicle_id='V-D3'")
    with pytest.raises(IntegrityError), transaction.atomic():
        execute(f"UPDATE vehicles SET {column}='UNKNOWN' WHERE vehicle_id='V-D3'")


def test_vehicle_is_linked_when_schedule_is_saved(demo):
    assert len(links()) == 8 and ("D3", "V-D3") in links()
    execute("INSERT INTO vehicles(vehicle_id,vehicle_type,capacity_kg) VALUES ('V-NEW','DRY',5000)")
    execute("UPDATE driver_availability SET vehicle_id='V-NEW' WHERE driver_id='D3'")
    assert {vehicle for driver, vehicle in links() if driver == "D3"} == {"V-D3", "V-NEW"}


def test_migration_links_existing_vehicles_and_can_run_again(demo):
    before = links()
    execute("DELETE FROM driver_vehicles")
    with connection.cursor() as cursor:
        for _ in range(2):
            cursor.execute(SQL.read_text(encoding="utf-8"))
    assert links() == before and codes() == CODES
