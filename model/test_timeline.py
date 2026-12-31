"""P0-2 slot timeline: exact boundary, both resources and missing route."""

from datetime import datetime

import pytest

from model.schedule import Reservation, slot_fields
from model.timeline import constraints


def at(hms):
    return datetime.fromisoformat(f"2026-12-24T{hms}+09:00")


def trip(start, end, *, driver="A", vehicle="v1", pickup=None, before=20, after=20, running=False, completed=False):
    return Reservation.model_validate({
        "driver_id": driver, "vehicle_id": vehicle,
        "reserved_from": at(start).isoformat(), "reserved_to": at(end).isoformat(),
        "pickup_at": at(pickup or start).isoformat(), "running": running, "completed": completed,
        "before_km": 10.0 if before is not None else None, "before_min": before, "after_min": after,
    })


def evaluate(trips, pickup="11:00:00", finish="15:00:00"):
    start, end = at(pickup), at(finish)
    now = at("07:00:00")
    fields = slot_fields({"driver_id": "A", "vehicle_id": "v1", "deadhead_km": 4.0, "approach_min": 10},
                         trips, start, end, now)
    timing = constraints(now=now, pickup=start, finish=end, available_from=at("07:00:00"),
                         available_to=at("23:50:00"), deadline=None, **fields)
    return fields, timing


@pytest.mark.parametrize("after,wanted", [(None, ("MISSING_DATA",)), (20, ()), (21, ("OVERLAP",))])
def test_successor_minutes_not_subtracted_twice(after, wanted):
    next_trip = trip("15:00:00", "18:00:00", pickup="15:20:00", after=after)
    fields, timing = evaluate([next_trip])
    assert timing.reasons == wanted
    if not wanted:
        assert timing.slack_min == 0


@pytest.mark.parametrize("prior_end,before,wanted", [
    ("10:40:00", 20, ()),
    ("10:40:01", 20, ("OVERLAP",)),
    ("10:40:00", None, ("MISSING_DATA",)),
])
def test_previous_exact_second_and_unknown(prior_end, before, wanted):
    fields, timing = evaluate([trip("08:00:00", prior_end, before=before)])
    assert timing.reasons == wanted
    assert fields["schedule_resolved"]
    if not wanted:
        assert fields["approach_min"] == 20
        assert fields["next_pickup_at"] is None


def test_nearest_successor_by_both_resources():
    # driver prior is nearer, vehicle prior has longer approach; next vehicle needs earlier arrival.
    a = trip("08:00:00", "09:00:00", driver="A", vehicle="other", before=15)
    b = trip("09:00:00", "10:20:00", driver="other", vehicle="v1", before=35)
    c = trip("16:00:00", "17:00:00", driver="A", vehicle="other", pickup="16:15:00", after=10)
    d = trip("15:01:00", "16:00:00", driver="other", vehicle="v1", pickup="15:30:00", after=31)
    fields, timing = evaluate([a, b, c, d])
    assert fields["approach_min"] == 35
    assert fields["next_pickup_at"] == at("15:30:00")
    assert timing.reasons == ("OVERLAP",)
    assert timing.slack_min == -1
    assert evaluate([d, b, c, a]) == (fields, timing)


def test_nearest_prior_and_after_not_first_booking():
    early = trip("07:30:00", "08:00:00", before=None)
    previous = trip("09:00:00", "10:40:00", before=20)
    later = trip("15:00:00", "16:00:00", pickup="15:20:00")
    far_later = trip("19:00:00", "20:00:00", after=None)
    fields, timing = evaluate([far_later, early, later, previous])
    assert timing.reasons == ()
    assert fields["approach_min"] == 20
    assert timing.slack_min == 0


def test_unrelated_trip_never_blocks():
    orphan = trip("10:00:00", "18:00:00", driver="B", vehicle="v2", before=None, after=None)
    fields, timing = evaluate([orphan])
    assert timing.reasons == ()
    assert fields["driver_state"] == "EMPTY"


@pytest.mark.parametrize("running", [False, True])
def test_overdue_incomplete_trip_fails_closed(running):
    overdue = trip("05:00:00", "06:00:00", running=running)
    fields, timing = evaluate([overdue])
    assert "MISSING_DATA" in timing.reasons


def test_completed_trip_retains_reservation_not_future_pickup_obligation():
    completed = trip("15:00:00", "16:00:00", pickup="15:20:00", after=None, completed=True)
    fields, timing = evaluate([completed])
    assert timing.reasons == ()
    assert fields["next_pickup_at"] is None
    assert evaluate([completed], finish="15:00:01")[1].reasons == ("OVERLAP",)
