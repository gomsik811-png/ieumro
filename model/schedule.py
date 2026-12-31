"""같은 시점에 읽은 근무와 확정 운행으로 시간대별 조회 함수를 만든다."""

from collections import defaultdict
from datetime import timedelta

from pydantic import model_validator

from .io_types import ID, Availability, Distance, Minutes, Record, RuleViolation, Time
from .recommendation import ContractError, validate_input


class Reservation(Record):
    driver_id: ID
    vehicle_id: ID
    reserved_from: Time
    reserved_to: Time
    pickup_at: Time | None = None
    running: bool = False
    completed: bool = False
    before_km: Distance | None = None
    before_min: Minutes | None = None
    after_min: Minutes | None = None

    @model_validator(mode="after")
    def check_interval(self):
        if self.reserved_from >= self.reserved_to:
            raise RuleViolation("운행 종료는 시작보다 늦어야 함")
        return self


class Schedule(Record):
    reservations: list[Reservation] | None


def slot_fields(row, trips, pickup, finish, now):
    """Resolve predecessor/successor independently for driver and vehicle.

    Retain half-open reservation windows and independently check transfer to the next pickup.
    Missing transfer information must not pass.
    """
    groups = [
        [t for t in trips if t.driver_id == row["driver_id"]],
        [t for t in trips if t.vehicle_id == row["vehicle_id"]],
    ]
    groups = [[t for t in g if t.reserved_to > now or not t.completed] for g in groups]
    all_trips = [t for group in groups for t in group]
    state = "DRIVING" if any(t.running for t in groups[0]) else (
        "RESERVED" if any(not t.completed for t in groups[0]) else "EMPTY"
    )
    before = []
    after = []
    for group in groups:
        prior = [t for t in group if t.reserved_to <= pickup]
        if prior:
            before.append(max(prior, key=lambda t: (t.reserved_to, t.reserved_from)))
        following = [t for t in group if not t.completed and t.reserved_from >= finish]
        if following:
            after.append(min(following, key=lambda t: (t.reserved_from, t.reserved_to)))
    overdue = any(not t.completed and t.reserved_to <= now for t in all_trips)
    km, minutes = row["deadhead_km"], row["approach_min"]
    if before:
        routes = [(t.before_km, t.before_min) for t in before]
        if len(before) < 2:
            routes.append((km, minutes))
        if any(k is None or m is None for k, m in routes):
            km, minutes = None, None
        else:
            km = max(k for k, _ in routes)
            minutes = max(m for _, m in routes)
    if minutes is None:
        overlap = any(t.reserved_from < finish and pickup < t.reserved_to for t in all_trips) or None
    else:
        start = pickup - timedelta(minutes=minutes)
        overlap = any(t.reserved_from < finish and start < t.reserved_to for t in all_trips)
    if overdue and not overlap:
        overlap = None
    next_pickup, transfer = None, None
    if after:
        unknown = [t for t in after if t.pickup_at is None or t.after_min is None]
        if unknown:
            next_pickup = unknown[0].pickup_at or unknown[0].reserved_from
        else:
            critical = min(after, key=lambda t: t.pickup_at - timedelta(minutes=t.after_min))
            next_pickup, transfer = critical.pickup_at, critical.after_min
    if next_pickup is not None and state == "EMPTY":
        state = "RESERVED"
    driving = [t for t in groups[0] if t.running]
    current_unload = max((t.reserved_to for t in driving), default=None)
    if current_unload is not None and current_unload <= now:
        current_unload = None
    return dict(
        deadhead_km=km, approach_min=minutes, has_overlap=overlap,
        driver_state=state, current_unload_at=current_unload,
        next_pickup_at=next_pickup, transfer_min=transfer, schedule_resolved=True,
    )


def snapshot_lookup(shifts: list[dict], reservations: list[dict] | None, *, now=None):
    """접근 시간이 고정일 때 사용한다. 확정 운행 []는 없음, None은 확인 불가다."""
    trips = validate_input(Schedule, {"reservations": reservations}).reservations
    by_driver, by_vehicle = defaultdict(list), defaultdict(list)
    for trip in trips or ():
        by_driver[trip.driver_id].append(trip)
        by_vehicle[trip.vehicle_id].append(trip)

    # 시각마다 달라지는 값의 재사용을 막는다. 원본 목록을 변경하지 않는다.
    if not isinstance(shifts, list):
        raise ContractError("INVALID_INPUT", ["shifts"])
    rows = []
    for i, shift in enumerate(shifts):
        if not isinstance(shift, dict) or "has_overlap" in shift:
            raise ContractError("INVALID_INPUT", [f"shifts.{i}"])
        item = validate_input(Availability, {**shift, "has_overlap": None})
        rows.append(item.model_dump(mode="json"))

    def overlap(row, pickup, finish):
        if trips is None or row["approach_min"] is None:
            return None
        try:
            start = pickup - timedelta(minutes=row["approach_min"])
        except OverflowError:
            raise ContractError("TIME_RANGE", ["candidates.approach_min"]) from None
        # SQL의 [reserved_from, reserved_to)와 동일하다. 맞닿는 구간은 허용한다.
        return any(
            trip.reserved_from < finish and start < trip.reserved_to
            for group in (by_driver.get(row["driver_id"], ()), by_vehicle.get(row["vehicle_id"], ()))
            for trip in group
        )

    def lookup(pickup, finish):
        if now is not None and trips is not None:
            result = []
            for row in rows:
                known = list(by_driver.get(row["driver_id"], ())) + list(by_vehicle.get(row["vehicle_id"], ()))
                try:
                    fields = slot_fields(row, known, pickup, finish, now)
                except (OverflowError, ValueError):
                    raise ContractError("TIME_RANGE", ["candidates.approach_min"]) from None
                for key in ("current_unload_at", "next_pickup_at"):
                    if fields[key] is not None:
                        fields[key] = fields[key].isoformat()
                result.append({**row, **fields})
            return result
        return [{**row, "has_overlap": overlap(row, pickup, finish)} for row in rows]

    return lookup
