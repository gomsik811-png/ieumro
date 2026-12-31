"""기사 한 명이 요청 한 건을 운송할 수 있는지 검사한다(기획서 7장).

직접 배차에서 기사가 콜을 고를 때 쓴다. 최초 배차의 적재 검사는 자동 추천과 공유한다.
"""

import math
from dataclasses import dataclass, field
from datetime import timedelta

from django.conf import settings
from django.db.models import Q

from model.cargo_vehicle import vehicle_type_matches
from model.initial_load import load_reasons
from model.schedule import slot_fields
from model.timeline import constraints

from . import initial_schedule, places
from .errors import Conflict
from .models import Availability, CargoItem, DriverPreferredRegion, Hub, Trip

REASONS = {
    "NOT_APPROVED": "승인된 기사만 콜을 받을 수 있습니다.",
    "OFF_DUTY": "콜 받기가 꺼져 있습니다.",
    "ROUTE": "운행 구간이 맞지 않습니다.",
    "TYPE": "차종이 맞지 않습니다.",
    "CAPACITY": "적재 한도를 넘습니다.",
    "CARGO_DIMENSIONS": "화물의 크기 또는 수량이 적재함에 맞지 않습니다.",
    "CARGO_PLACEMENT_REVIEW": "여러 포장의 적층·배치 가능 여부를 확인해야 합니다.",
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
    approach_min: int | None = None
    deadhead_km: float | None = None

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
    """요청 차수마다 치수가 있는 화물의 (길이, 너비, 높이, 수량) 목록. 부피 입력은 별도 처리한다."""
    sizes = {}
    items = CargoItem.objects.filter(request_id__in=[r.request_id for r in revisions], length_m__isnull=False)
    for request_id, revision, *size in items.order_by("cargo_item_id").values_list(
        "request_id", "revision", "length_m", "width_m", "height_m", "quantity"
    ):
        sizes.setdefault((request_id, revision), []).append(size)
    return sizes


def cargo_category_codes(revisions):
    """현재 요청 차수의 품목 코드. 자유 입력 품명이나 첫 품목만 사용하지 않는다."""
    wanted = {(r.request_id, r.revision) for r in revisions}
    codes = {}
    rows = CargoItem.objects.filter(request_id__in={rid for rid, _ in wanted}).order_by("cargo_item_id")
    for rid, rev, code in rows.values_list("request_id", "revision", "category_id"):
        if (rid, rev) in wanted:
            codes.setdefault((rid, rev), []).append(code)
    return codes


def region_preferences(driver_ids, revision, *, with_source=False):
    """기사별 상·하차지 선호를 함께 조회한다. 선호 출처를 선택적으로 남긴다."""
    driver_ids = set(driver_ids)
    hubs = dict(Hub.objects.filter(
        pk__in=(revision.origin_hub_id, revision.destination_hub_id)
    ).values_list("hub_id", "region_id"))
    ends = hubs.get(revision.origin_hub_id), hubs.get(revision.destination_hub_id)
    chosen = {}
    for driver_id, region_id in DriverPreferredRegion.objects.filter(driver_id__in=driver_ids).values_list("driver_id", "region_id"):
        chosen.setdefault(driver_id, set()).add(region_id)
    result = {}
    for key in driver_ids:
        if key not in chosen:
            pair = (None, None, "UNREGISTERED")
        elif None in ends:
            pair = (None, None, "MISSING_REGION")
        else:
            pair = (*tuple(end in chosen[key] for end in ends), "REGISTERED_REGIONS")
        result[key] = pair if with_source else pair[:2]
    return result


def hub_to_address(revision):
    """거점에서 입력한 상차지까지 더 가야 하는 (km, 분). 거점을 골랐으면 (0, 0), 알 수 없으면 None이다.

    기사가 등록한 거리는 거점까지다. 시연에서는 목록을 볼 때마다 도로를 조회하지 않게 직선거리에 #43에서 정한 계수와
    속도를 쓴다. 실제 모드에서는 추정하지 않고 도로를 조회하며, 실패하면 거리를 모르는 기사로 본다.
    거점을 지나는 길로 보므로 실제보다 멀 수 있다. 늦게 도착할 기사를 통과시키지 않는 쪽을 택했다.
    """
    if not revision.origin_address:
        return 0.0, 0
    hub = revision.origin_hub
    if hub.lat is None or hub.lon is None:
        return None
    spot = places.point(revision, "origin")
    if revision.request.data_mode != "DEMO":
        try:
            route = places.road((hub.lat, hub.lon), spot)
        except Conflict:
            return None
        return route.km, route.minutes
    km = places.distance_km(hub.lat, hub.lon, *spot) * 1.4
    return round(km, 1), math.ceil(min(km, 10) / 25 * 60 + max(km - 10, 0))


def approach_of(availability, extra):
    """이 근무에서 상차지까지 가는 (km, 분). 앞 운행이 있으면 slot_fields가 그 하차지에서 다시 구한다."""
    if extra is None or availability.deadhead_km is None or availability.approach_min is None:
        return None, None
    return round(float(availability.deadhead_km) + extra[0], 3), availability.approach_min + extra[1]


def bay_size(vehicle):
    size = (vehicle.cargo_bay_length_m, vehicle.cargo_bay_width_m, vehicle.cargo_bay_height_m)
    return None if None in size else size


def check(revision, driver, now, sizes, availabilities=None, trips=None, *, categories=None, schedule_snapshot=None):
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
    if categories is None:
        categories = cargo_category_codes([revision])
    codes = categories.get((revision.request_id, revision.revision), [])
    records = initial_schedule.typed_records(initial_schedule.read_reservations(
        revision, trips, now, snapshot=schedule_snapshot,
    ))
    results = [_check_one(revision, driver, a, now, records, cargo, codes, extra)
               for a in availabilities if a.available_to > now]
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


def _check_one(revision, driver, a, now, records, cargo, codes, extra):
    reasons = []
    vehicle = a.vehicle
    pickup = revision.selected_pickup_at
    finish = revision.expected_unload_at
    deadhead_km, approach_min = approach_of(a, extra)

    if driver.approval_status != "APPROVED":
        reasons.append("NOT_APPROVED")
    if not driver.accepting_calls:
        reasons.append("OFF_DUTY")
    if (a.origin_hub_id, a.destination_hub_id) != (revision.origin_hub_id, revision.destination_hub_id):
        reasons.append("ROUTE")
    if not vehicle_type_matches(revision.required_type, codes, vehicle_type=vehicle.vehicle_type):
        reasons.append("TYPE")
    reasons.extend(load_reasons(
        weight_kg=revision.weight_kg, volume_m3=revision.volume_m3,
        cargo_sizes_m=[row[:3] for row in cargo], cargo_quantities=[row[3] for row in cargo],
        capacity_kg=vehicle.capacity_kg, capacity_volume_m3=vehicle.capacity_volume_m3,
        cargo_bay_m=bay_size(vehicle), fill_rate=settings.VOLUME_FILL_RATE,
    ))
    fields = slot_fields(
        {"driver_id": driver.driver_id, "vehicle_id": a.vehicle_id,
         "deadhead_km": deadhead_km, "approach_min": approach_min},
        records, pickup, finish, now,
    )
    if fields["deadhead_km"] is not None and fields["deadhead_km"] > settings.MAX_DEADHEAD_KM:
        reasons.append("DISTANCE_LIMIT")
    timing = constraints(
        now=now, pickup=pickup, finish=finish, available_from=a.available_from,
        available_to=a.available_to, deadline=revision.delivery_deadline_at,
        **fields,
    )
    reasons.extend(code for code in timing.reasons if code not in reasons)
    return Result(a, reasons, timing.remaining_min, fields["approach_min"], fields["deadhead_km"])
