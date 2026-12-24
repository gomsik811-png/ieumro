"""Offline review of empty mileage; never saved as an offer or assignment."""

from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal

from .consolidation import evaluate_add_ons
from .consolidation_types import demo_source


@dataclass(frozen=True)
class ReturnLeg:
    from_hub_id: str
    to_hub_id: str
    departure_at: datetime
    distance_m: int
    duration_s: int
    source: str


def _empty_m(segments):
    """Only entirely empty segments count, not the distance of a partly loaded truck."""
    empty = [s["segment_km"] for s in segments if not s["request_ids"]]
    if any(km is None for km in empty):
        return None
    return sum((Decimal(str(km)) * 1000 for km in empty), Decimal(0))


def _review(plan, last, target, leg, *, real):
    if not plan:
        return None, None, "ROUTE_UNVERIFIED"
    finish = datetime.fromisoformat(plan["stops"][-1]["planned_departure_at"])
    if (leg is None or not target or leg.from_hub_id != last or leg.to_hub_id != target
            or leg.departure_at != finish or not leg.source.strip()
            or (real and demo_source(leg.source))):
        return None, None, "RETURN_ROUTE_UNVERIFIED"
    if (type(leg.distance_m) is not int or type(leg.duration_s) is not int
            or not 0 <= leg.duration_s <= 7 * 24 * 3600
            or (last == target and (leg.distance_m, leg.duration_s) != (0, 0))
            or (last != target and (leg.distance_m <= 0 or leg.duration_s <= 0))):
        return None, None, "RETURN_ROUTE_UNVERIFIED"
    empty = _empty_m(plan["segments"])
    if empty is None:
        return None, None, "EMPTY_DISTANCE_UNVERIFIED"
    try:
        arrival = finish + timedelta(seconds=leg.duration_s)
    except OverflowError:
        return None, None, "RETURN_ROUTE_UNVERIFIED"
    return empty + leg.distance_m, arrival, None


def compare_empty_return(payload, *, return_hub_id, baseline_return, candidate_returns):
    """Fixed-stop add-ons only; supplied estimates must match each plan's departure.

    A terminal return is counted only when this trip actually has a declared return.
    When a next pickup exists, do not assume the driver instead returns to the depot.
    """
    current = evaluate_add_ons(payload)
    trip = payload["trip"]
    last = trip["stops"][-1]["hub_id"]
    real = trip["data_mode"] == "REAL"
    end = trip["available_to"]
    shift_end = end if isinstance(end, datetime) else datetime.fromisoformat(end.replace("Z", "+00:00"))
    next_pickup = trip["next_pickup_at"] is not None

    def measure(plan, leg):
        if next_pickup:
            return None, None, "NEXT_PICKUP_NOT_RETURN"
        return _review(plan, last, return_hub_id, leg, real=real)

    base_empty, base_arrival, base_reason = measure(current["baseline"], baseline_return)
    rows = []
    for candidate in current["candidates"]:
        rid = candidate["request_id"]
        plan = {"stops": candidate["proposed_stops"], "segments": candidate["proposed_segments"]}
        candidate_empty, arrival, reason = (
            measure(plan, candidate_returns.get(rid)) if candidate["eligible"] else (None, None, None)
        )
        if arrival is not None and arrival > shift_end:
            reason = "RETURN_AFTER_SHIFT"
        if candidate["eligible"] and reason is None and base_reason is not None:
            reason = base_reason
        rows.append(dict(
            request_id=rid,
            model_reason_codes=candidate["reason_codes"],
            return_reason=reason,
            empty_m=candidate_empty,
            empty_saved_m=base_empty - candidate_empty if base_empty is not None and candidate_empty is not None else None,
            arrival=arrival,
            work_slack_s=int((shift_end - arrival).total_seconds()) if arrival is not None else None,
            additional_profit_krw=candidate["additional_profit_krw"],
            detour_min=candidate["detour_min"],
            review_eligible=candidate["eligible"] and reason is None,
        ))

    eligible = [row for row in rows if row["review_eligible"]]
    by_empty = sorted(eligible, key=lambda r: (r["empty_m"], -r["additional_profit_krw"], r["request_id"]))
    by_profit = sorted(eligible, key=lambda r: (-r["additional_profit_krw"], r["detour_min"], r["request_id"]))
    return dict(review_only=True, baseline_empty_m=base_empty, baseline_arrival=base_arrival,
                baseline_reason=base_reason, candidates=rows,
                empty_first=[r["request_id"] for r in by_empty],
                profit_first=[r["request_id"] for r in by_profit])
