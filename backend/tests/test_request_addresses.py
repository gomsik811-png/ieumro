"""요청 차수에 저장하는 상차지·하차지 주소와 좌표."""

from decimal import Decimal
from pathlib import Path

import pytest
from django.db import IntegrityError, ProgrammingError, transaction

from dispatch.management.commands import seed_demo
from dispatch.models import RequestRevision

from .test_cargo_volume_db import execute, register

SQL = Path(seed_demo.__file__).resolve().parents[2] / "sql" / "0025_request_addresses.sql"
ORIGIN = {
    "origin_address": "경기도 용인시 처인구 시험로 1",
    "origin_lat": Decimal("37.234100"),
    "origin_lon": Decimal("127.201900"),
}
DESTINATION = {
    "destination_address": "경기도 화성시 시험로 2",
    "destination_lat": Decimal("37.199500"),
    "destination_lon": Decimal("126.831200"),
}


def save(request_id, **values):
    with transaction.atomic():
        RequestRevision.objects.filter(request_id=request_id, revision=1).update(**values)


def stored(request_id, revision=1):
    return RequestRevision.objects.values(*ORIGIN, *DESTINATION).get(request_id=request_id, revision=revision)


def test_request_without_address_is_still_accepted(login, demo):
    assert set(stored(register(login, demo)).values()) == {None}


@pytest.mark.parametrize("values", [ORIGIN, DESTINATION, ORIGIN | DESTINATION])
def test_either_side_can_have_an_address(login, demo, values):
    request_id = register(login, demo)
    save(request_id, **values)
    assert stored(request_id) == dict.fromkeys(ORIGIN | DESTINATION) | values


@pytest.mark.parametrize("side", [ORIGIN, DESTINATION])
@pytest.mark.parametrize(
    "wrong", [{"address": None}, {"lat": None}, {"lon": None}, {"address": " "}, {"lat": 91}, {"lon": -181}]
)
def test_partial_or_wrong_address_is_refused(login, demo, side, wrong):
    request_id = register(login, demo)
    prefix = next(iter(side)).split("_")[0]
    with pytest.raises(IntegrityError, match=f"request_{prefix}_address_check"):
        save(request_id, **side | {f"{prefix}_{name}": value for name, value in wrong.items()})


def test_address_is_kept_when_pickup_time_changes(login, demo):
    request_id = register(login, demo)
    save(request_id, **ORIGIN, **DESTINATION)
    save(request_id, dispatch_mode="AUTO")
    execute("SELECT freight.begin_pickup_change(%s,'S1',1,"
            "(SELECT selected_pickup_at + interval '30 minutes' FROM request_revisions WHERE request_id=%s),'address-1')",
            request_id, request_id)
    assert stored(request_id, 2) == stored(request_id, 1) == ORIGIN | DESTINATION


def test_address_cannot_change_after_drivers_are_searched(login, demo):
    request_id = register(login, demo, dispatch_mode="AUTO")
    with pytest.raises(ProgrammingError, match="REVISION_IN_USE"):
        save(request_id, **ORIGIN)


def test_stored_coordinates_find_the_nearest_hub(login, demo, scalar):
    """경도와 위도의 순서가 맞는지 거점 검색으로 확인한다."""
    request_id = register(login, demo)
    lat, lon = scalar("SELECT ARRAY[lat,lon] FROM hubs WHERE hub_id='HS'")
    save(request_id, origin_address="화성 거점 근처", origin_lat=lat + Decimal("0.01"), origin_lon=lon)
    assert scalar(
        "SELECT h.hub_id FROM request_revisions r CROSS JOIN LATERAL"
        " (SELECT ST_SetSRID(ST_MakePoint(r.origin_lon,r.origin_lat),4326)::geography AS point) p"
        " JOIN hubs h ON ST_DWithin(h.location_geog,p.point,10000)"
        " WHERE r.request_id=%s ORDER BY ST_Distance(h.location_geog,p.point) LIMIT 1",
        request_id,
    ) == "HS"


def test_sql_can_run_twice_without_losing_addresses(login, demo):
    request_id = register(login, demo)
    save(request_id, **ORIGIN)
    execute(SQL.read_text(encoding="utf-8"))
    assert stored(request_id) == dict.fromkeys(DESTINATION) | ORIGIN
