"""기사 한 명이 요청 한 건을 운송할 수 있는지 검사한다(기획서 7장).

직접 배차에서 기사가 콜을 고를 때 쓴다. 최초 배차의 적재 검사는 자동 추천과 공유한다.
"""

import math
from dataclasses import dataclass, field
from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.db.models import Q

from model.initial_load import load_reasons

from . import places
from .models import Availability, CargoItem, DriverPreferredRegion, Trip

REASONS = {
    "NOT_APPROVED": "승인된 기사만 콜을 받을 수 있습니다.",
    "OFF_DUTY": "콜 받기가 꺼져 있습니다.",
    "ROUTE": "운행 구간이 맞지 않습니다.",
    "TYPE": "차종이 맞지 않습니다.",
    "CAPACITY": "적재 한도를 넘습니다.",
    "CARGO_DIMENSIONS": "화물 크기가 적재함보다 큽니다.",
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
    deadhead_km: Decimal | None = None
    approach_min: int | None = None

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
            "depart_at": None if self.approach_min is None else pickup - timedelta(minutes=self.approach_min),
            "expected_unload_at": revision.expected_unload_at,
            "work_ends_at": a.available_to,
            "remaining_min": self.remaining_min,
            "deadhead_km": self.deadhead_km,
            "capacity_kg": a.vehicle.capacity_kg,
        }


def describe(codes):
    return [{"code": code, "message": REASONS[code]} for code in codes]


def reserved_trips(driver):
    """SQL의 offer_overlaps()처럼 끝난 운행도 포함한다. 일찍 끝내도 예약 시간은 그대로 남는다."""
    vehicles = driver.availabilities.values("vehicle_id")
    return list(Trip.objects.filter(Q(driver=driver) | Q(vehicle_id__in=vehicles)))


def cargo_sizes(revisions):
    """요청 차수마다 크기를 적은 화물의 (길이, 너비, 높이) 목록. 부피만 적은 화물은 빠진다."""
    sizes = {}
    items = CargoItem.objects.filter(request_id__in=[r.request_id for r in revisions], length_m__isnull=False)
    for request_id, revision, *size in items.values_list("request_id", "revision", "length_m", "width_m", "height_m"):
        sizes.setdefault((request_id, revision), []).append(size)
    return sizes


def region_preferences(driver_ids, revision):
    """기사마다 (상차지 선호, 하차지 선호). 콜을 막지 않고 추천 점수에만 쓴다(#43).

    선호 지역을 등록하지 않았거나 거점의 지역을 모르면 비교할 수 없어 둘 다 None이다.
    """
    ends = revision.origin_hub.region_id, revision.destination_hub.region_id
    chosen = {}
    for driver_id, region_id in DriverPreferredRegion.objects.filter(driver_id__in=driver_ids).values_list("driver_id", "region_id"):
        chosen.setdefault(driver_id, set()).add(region_id)
    known = None not in ends
    return {
        key: tuple(end in chosen[key] for end in ends) if known and key in chosen else (None, None) for key in driver_ids
    }


def hub_to_address(revision):
    """거점에서 입력한 상차지까지 더 가야 하는 (km, 분). 거점을 골랐으면 (0, 0)이다.

    기사가 등록한 거리는 거점까지다. 콜 목록을 볼 때마다 도로를 조회할 수 없어 직선거리에 #43에서 정한 계수와 속도를 쓴다.
    거점을 지나는 길로 보므로 실제보다 멀게 나올 수 있다. 늦게 도착할 기사를 통과시키지 않는 쪽을 택했다.
    """
    hub = revision.origin_hub
    if not revision.origin_address or hub.lat is None:
        return Decimal(0), 0
    km = places.distance_km(hub.lat, hub.lon, *places.point(revision, "origin")) * 1.4
    return Decimal(str(round(km, 1))), math.ceil(min(km, 10) / 25 * 60 + max(km - 10, 0))


def bay_size(vehicle):
    size = (vehicle.cargo_bay_length_m, vehicle.cargo_bay_width_m, vehicle.cargo_bay_height_m)
    return None if None in size else size


def check(revision, driver, now, sizes, availabilities=None, trips=None):
    """등록한 운행 정보 중 가장 잘 맞는 한 건의 결과를 돌려준다.

    받을 수 없으면 기사가 실제로 고칠 이유를 알려 준다. 끝난 일정은 비교하지 않고,
    다른 날의 일정보다 운송 시간과 겹치는 일정의 이유를 먼저 쓴다(#43).
    sizes는 cargo_sizes()의 결과다.
    """
    if availabilities is None:
        availabilities = list(driver.availabilities.select_related("vehicle"))
    if trips is None:
        trips = reserved_trips(driver)
    cargo = sizes.get((revision.request_id, revision.revision), [])
    extra = hub_to_address(revision)
    results = [_check_one(revision, driver, a, now, trips, cargo, extra) for a in availabilities if a.available_to > now]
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
            far if r.deadhead_km is None else r.deadhead_km,
            r.availability.availability_id,
        ),
    )


def _check_one(revision, driver, a, now, trips, cargo, extra):
    reasons = []
    vehicle = a.vehicle
    pickup = revision.selected_pickup_at
    finish = revision.expected_unload_at
    deadhead_km, approach_min = a.deadhead_km, a.approach_min
    if None not in (deadhead_km, approach_min):
        more_km, more_min = extra
        deadhead_km, approach_min = deadhead_km + more_km, approach_min + more_min

    if driver.approval_status != "APPROVED":
        reasons.append("NOT_APPROVED")
    if not driver.accepting_calls:
        reasons.append("OFF_DUTY")
    if (a.origin_hub_id, a.destination_hub_id) != (revision.origin_hub_id, revision.destination_hub_id):
        reasons.append("ROUTE")
    if vehicle.vehicle_type != revision.required_type:
        reasons.append("TYPE")
    reasons.extend(load_reasons(
        weight_kg=revision.weight_kg, volume_m3=revision.volume_m3, cargo_sizes_m=cargo,
        capacity_kg=vehicle.capacity_kg, capacity_volume_m3=vehicle.capacity_volume_m3,
        cargo_bay_m=bay_size(vehicle), fill_rate=settings.VOLUME_FILL_RATE,
    ))
    if (deadhead_km is None or approach_min is None) and "MISSING_DATA" not in reasons:
        reasons.append("MISSING_DATA")
    if deadhead_km is not None and approach_min is not None:
        if deadhead_km > settings.MAX_DEADHEAD_KM:
            reasons.append("DISTANCE_LIMIT")
        if max(a.available_from, now) + timedelta(minutes=approach_min) > pickup:
            reasons.append("TOO_EARLY")
    limit = min(filter(None, (a.available_to, revision.delivery_deadline_at)))
    if finish > limit:
        reasons.append("TOO_LATE")
    start = pickup - timedelta(minutes=approach_min or 0)
    if any(
        t.reserved_from < finish and start < t.reserved_to
        for t in trips
        if t.driver_id == driver.driver_id or t.vehicle_id == a.vehicle_id
    ):
        reasons.append("OVERLAP")
    return Result(a, reasons, int((a.available_to - finish).total_seconds() // 60), deadhead_km, approach_min)
