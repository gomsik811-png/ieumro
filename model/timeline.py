"""최초 배차의 공통 시간 판정."""

from dataclasses import dataclass
from datetime import timedelta


@dataclass(frozen=True)
class Fit:
    reasons: tuple
    remaining_min: int
    slack_min: int | None


def constraints(*, now, pickup, finish, available_from, available_to, deadline,
                deadhead_km, approach_min, has_overlap, driver_state,
                current_unload_at=None, next_pickup_at=None, transfer_min=None,
                schedule_resolved=False):
    reasons = []
    missing = (deadhead_km is None or approach_min is None or has_overlap is None
               or (driver_state == "DRIVING" and current_unload_at is None))
    ready = max(now, available_from, current_unload_at or available_from)
    if approach_min is not None and ready + timedelta(minutes=approach_min) > pickup:
        reasons.append("TOO_EARLY")
    remaining = (available_to - finish) // timedelta(minutes=1)
    if not -(2**31) <= remaining < 2**31:
        raise OverflowError
    limit = min(available_to, deadline or available_to)
    if finish > limit:
        reasons.append("TOO_LATE")
    slack = (limit - finish) // timedelta(minutes=1)
    overlap = has_overlap
    if next_pickup_at is not None or (driver_state == "RESERVED" and not schedule_resolved):
        if next_pickup_at is None or transfer_min is None:
            missing = True
            slack = None
        else:
            # Next pickup time, not reserved_from: the latter already includes old approach.
            depart = next_pickup_at - timedelta(minutes=transfer_min)
            overlap = overlap or finish > depart
            slack = min(slack, (depart - finish) // timedelta(minutes=1))
    if overlap:
        reasons.append("OVERLAP")
    if missing:
        reasons.append("MISSING_DATA")
    return Fit(tuple(reasons), remaining, slack)
