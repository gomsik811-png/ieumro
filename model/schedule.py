"""같은 시점에 읽은 근무와 확정 운행으로 시간대별 조회 함수를 만든다."""

from collections import defaultdict
from datetime import timedelta

from pydantic import model_validator

from .io_types import ID, Availability, Record, RuleViolation, Time
from .recommendation import ContractError, validate_input


class Reservation(Record):
    driver_id: ID
    vehicle_id: ID
    reserved_from: Time
    reserved_to: Time

    @model_validator(mode="after")
    def check_interval(self):
        if self.reserved_from >= self.reserved_to:
            raise RuleViolation("운행 종료는 시작보다 늦어야 함")
        return self


class Schedule(Record):
    reservations: list[Reservation] | None


def snapshot_lookup(shifts: list[dict], reservations: list[dict] | None):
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
        return [{**row, "has_overlap": overlap(row, pickup, finish)} for row in rows]

    return lookup
