"""기사 한 명이 요청 한 건을 운송할 수 있는지 검사한다(기획서 7장).

직접 배차에서 기사가 콜을 고를 때 쓴다. 여러 후보의 점수와 시간대 비교는 김명현의
추천 모듈이 맡으며, 그 규격(PR #9, #10)이 확정되면 이 파일을 그쪽 함수로 바꾼다.
"""

from dataclasses import dataclass, field
from datetime import timedelta

from django.conf import settings
from django.db.models import Q

from .models import Availability, Trip

REASONS = {
    "NOT_APPROVED": "승인된 기사만 콜을 받을 수 있습니다.",
    "OFF_DUTY": "콜 받기가 꺼져 있습니다.",
    "ROUTE": "운행 구간이 맞지 않습니다.",
    "TYPE": "차종이 맞지 않습니다.",
    "CAPACITY": "적재 한도를 넘습니다.",
    "MISSING_DATA": "운행 정보가 부족합니다.",
    "DISTANCE_LIMIT": "상차지에서 너무 멉니다.",
    "TOO_EARLY": "상차 시각까지 도착할 수 없습니다.",
    "TOO_LATE": "근무 시간 안에 운송을 마칠 수 없습니다.",
    "OVERLAP": "다른 운행과 시간이 겹칩니다.",
}


@dataclass
class Result:
    availability: Availability | None
    reasons: list[str] = field(default_factory=list)
    remaining_min: int | None = None

    @property
    def ok(self):
        return not self.reasons

    def fit(self, revision):
        """이 콜을 받았을 때의 시각과 여유. 이 구간의 운행 정보가 없으면 상차지까지의 거리를 몰라 None이다."""
        a = self.availability
        if a is None or "ROUTE" in self.reasons:
            return None
        pickup = revision.selected_pickup_at
        return {
            "depart_at": None if a.approach_min is None else pickup - timedelta(minutes=a.approach_min),
            "expected_unload_at": revision.expected_unload_at,
            "work_ends_at": a.available_to,
            "remaining_min": self.remaining_min,
            "deadhead_km": a.deadhead_km,
            "capacity_kg": a.vehicle.capacity_kg,
        }


def describe(codes):
    return [{"code": code, "message": REASONS[code]} for code in codes]


def reserved_trips(driver):
    """SQL의 offer_overlaps()처럼 끝난 운행도 포함한다. 일찍 끝내도 예약 시간은 그대로 남는다."""
    vehicles = driver.availabilities.values("vehicle_id")
    return list(Trip.objects.filter(Q(driver=driver) | Q(vehicle_id__in=vehicles)))


def check(revision, driver, now, availabilities=None, trips=None):
    """등록한 운행 정보 중 가장 잘 맞는 한 건의 결과를 돌려준다.

    받을 수 없으면 기사가 실제로 고칠 이유를 알려 준다. 끝난 일정은 비교하지 않고,
    다른 날의 일정보다 운송 시간과 겹치는 일정의 이유를 먼저 쓴다(#43).
    """
    if availabilities is None:
        availabilities = list(driver.availabilities.select_related("vehicle"))
    if trips is None:
        trips = reserved_trips(driver)
    results = [_check_one(revision, driver, a, now, trips) for a in availabilities if a.available_to > now]
    if not results:
        return Result(None, ["MISSING_DATA"])
    far = float("inf")
    pickup, finish = revision.selected_pickup_at, revision.expected_unload_at
    return min(
        results,
        key=lambda r: (
            not r.ok,
            not (r.availability.available_from < finish and pickup < r.availability.available_to),
            len(r.reasons),
            "ROUTE" in r.reasons,
            far if r.availability.deadhead_km is None else r.availability.deadhead_km,
            r.availability.availability_id,
        ),
    )


def _check_one(revision, driver, a, now, trips):
    reasons = []
    vehicle = a.vehicle
    pickup = revision.selected_pickup_at
    finish = revision.expected_unload_at

    if driver.approval_status != "APPROVED":
        reasons.append("NOT_APPROVED")
    if not driver.accepting_calls:
        reasons.append("OFF_DUTY")
    if (a.origin_hub_id, a.destination_hub_id) != (revision.origin_hub_id, revision.destination_hub_id):
        reasons.append("ROUTE")
    if vehicle.vehicle_type != revision.required_type:
        reasons.append("TYPE")
    too_big = None not in (revision.volume_m3, vehicle.capacity_volume_m3) and (
        revision.volume_m3 > vehicle.capacity_volume_m3
    )
    if revision.weight_kg > vehicle.capacity_kg or too_big:
        reasons.append("CAPACITY")
    if (a.deadhead_km is None or a.approach_min is None
            or (revision.volume_m3 is not None and vehicle.capacity_volume_m3 is None)):
        reasons.append("MISSING_DATA")
    if a.deadhead_km is not None and a.approach_min is not None:
        if a.deadhead_km > settings.MAX_DEADHEAD_KM:
            reasons.append("DISTANCE_LIMIT")
        if max(a.available_from, now) + timedelta(minutes=a.approach_min) > pickup:
            reasons.append("TOO_EARLY")
    limit = min(filter(None, (a.available_to, revision.delivery_deadline_at)))
    if finish > limit:
        reasons.append("TOO_LATE")
    start = pickup - timedelta(minutes=a.approach_min or 0)
    if any(
        t.reserved_from < finish and start < t.reserved_to
        for t in trips
        if t.driver_id == driver.driver_id or t.vehicle_id == a.vehicle_id
    ):
        reasons.append("OVERLAP")
    return Result(a, reasons, int((a.available_to - finish).total_seconds() // 60))
