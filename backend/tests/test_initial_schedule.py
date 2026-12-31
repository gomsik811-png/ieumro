"""P0-2: direct, automatic and stored approach share one sequence check."""

import pytest
from django.db import connection

from dispatch import initial_schedule, services
from dispatch.models import Assignment, Driver, MatchCandidate, RequestRevision
from model.schedule import snapshot_lookup
from .test_dispatch import at, codes, new_request
from .test_slots import cold


def extend_shift_b():
    with connection.cursor() as cursor:
        cursor.execute("UPDATE driver_availability SET available_to=available_to+interval '10 hours' WHERE driver_id='B'")


def request_at(shipper, demo, hour, minute=0, mode="DIRECT"):
    selected = at(demo, hour, minute).isoformat()
    return cold(shipper, demo, dispatch_mode=mode, preferred_at=selected, latest_at=selected)


def accept(driver, rid):
    return driver.post(f"/api/calls/{rid}/accept/")


def candidate(rid):
    return MatchCandidate.objects.filter(run__request_id=rid, driver_id="B").latest("run__evaluated_at")


@pytest.mark.parametrize("minutes,want", [(None, "MISSING_DATA"), (22, "OVERLAP"), (21, None)])
def test_next_pickup_shared_by_direct_and_auto(login, demo, monkeypatch, minutes, want):
    extend_shift_b()
    shipper, driver = login("shipper"), login("b")
    if minutes is not None:
        monkeypatch.setitem(initial_schedule.LANES, ("BS", "DJ"), (10, minutes))
    later = request_at(shipper, demo, 15, 21)
    assert accept(driver, later).status_code == 201
    # Earlier cargo finishes 15:00 at Busan. Next pickup is 15:21 in Daejeon.
    automatic = request_at(shipper, demo, 11, mode="AUTO")
    observed = candidate(automatic)
    assert observed.eligible == (want is None)
    if want:
        assert want in observed.reason_codes
    direct = request_at(shipper, demo, 11)
    result = accept(driver, direct)
    assert result.status_code == (201 if want is None else 422), result.data
    if want:
        assert want in codes(result)
        assert Assignment.objects.filter(request_id=direct).count() == 0
    else:
        assert Assignment.objects.filter(request_id=direct).count() == 1


@pytest.mark.parametrize("minutes,want", [(None, "MISSING_DATA"), (22, "OVERLAP"), (21, None)])
def test_previous_pickup_recomputed_and_saved(login, demo, monkeypatch, minutes, want):
    extend_shift_b()
    shipper, driver = login("shipper"), login("b")
    if minutes is not None:
        monkeypatch.setitem(initial_schedule.LANES, ("BS", "DJ"), (10, minutes))
    first = request_at(shipper, demo, 11)
    assert accept(driver, first).status_code == 201
    automatic = request_at(shipper, demo, 15, 21, mode="AUTO")
    observed = candidate(automatic)
    assert observed.eligible == (want is None)
    if want:
        assert want in observed.reason_codes
    direct = request_at(shipper, demo, 15, 21)
    result = accept(driver, direct)
    assert result.status_code == (201 if want is None else 422), result.data
    if want:
        assert want in codes(result)
    else:
        assignment = Assignment.objects.get(request_id=direct)
        assert assignment.reserved_from == at(demo, 15)
        assert candidate(direct).approach_min == 21
        assert candidate(direct).deadhead_km == 10


def test_late_direct_assignment_invalidates_earlier_automatic_offer(login, demo):
    extend_shift_b()
    shipper, driver = login("shipper"), login("b")
    initial = request_at(shipper, demo, 11, mode="AUTO")
    assert candidate(initial).eligible
    next_id = request_at(shipper, demo, 15, 21)
    assert accept(driver, next_id).status_code == 201
    from dispatch.models import Offer
    offer = Offer.objects.get(request_id=initial, driver_id="B")
    response = driver.post(f"/api/offers/{offer.offer_id}/respond/", {"response": "ACCEPTED"})
    assert response.status_code == 409, response.data
    assert not Assignment.objects.filter(request_id=initial).exists()


def test_address_endpoints_use_existing_road_adapter(login, demo, monkeypatch):
    extend_shift_b()
    shipper, driver = login("shipper"), login("b")
    first = request_at(shipper, demo, 11)
    assert accept(driver, first).status_code == 201
    late = at(demo, 15, 21)
    row = RequestRevision.objects.get(request_id=first, revision=1)
    target = RequestRevision.objects.get(request_id="1042", revision=1)
    # Set test-only draft coordinates without changing stored contract or network.
    target.origin_address, target.origin_lat, target.origin_lon = "test address", 36.4, 127.4
    calls = []
    def fake(start, end):
        calls.append((start, end))
        return initial_schedule.places.Route(10, 21, 0, [])
    monkeypatch.setattr(initial_schedule.places, "road", fake)
    records = initial_schedule.read_reservations(target, [Assignment.objects.get(request_id=first).trip],
                                                   services.db_now())
    assert any(end == (36.4, 127.4) for _, end in calls)
    assert records[0]["before_min"] == 21
