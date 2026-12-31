"""출발 전 혼적 조회의 서버 입력. 목록 순서는 방문 순서 및 같은 작업의 확정 순서다."""

from decimal import Decimal
from typing import Annotated, Literal

from pydantic import Field, model_validator

from .io_types import (
    ID, Distance, Minutes, Mode, Positive, Record, RuleViolation, RunID, Time, Vehicle, Volume, _scale,
)


MAX_WON = 9_223_372_036_854_775_807  # DB bigint
Won = Annotated[int, Field(ge=0, le=MAX_WON)]
Metres = Annotated[float, Field(gt=0, lt=100_000), _scale(3)]
Temperature = Annotated[float, Field(gt=-1000, lt=1000), _scale(2)]
Label = Annotated[str, Field(pattern=r"\S")]
Status = Literal["OPEN", "OFFERING", "ON_HOLD", "ASSIGNED", "LOADED", "IN_TRANSIT", "COMPLETED", "CANCELLED"]


def demo_source(value):
    return value is not None and value.strip().upper().startswith("DEMO")


class Item(Record):
    # 품명은 표시용이다. 분류를 고르지 않은 품목도 보류 사유를 반환하도록 허용한다.
    category_code: str | None = None
    cargo_category: Label | None = None
    weight_kg: Positive
    quantity: Positive
    volume_m3: Volume | None = None
    length_m: Metres | None = None
    width_m: Metres | None = None
    height_m: Metres | None = None
    min_temp_c: Temperature | None = None
    max_temp_c: Temperature | None = None
    mixing_restriction: Label | None = None

    @model_validator(mode="after")
    def check_range(self):
        if self.min_temp_c is not None and self.max_temp_c is not None and self.min_temp_c > self.max_temp_c:
            raise RuleViolation("허용 온도 범위가 뒤바뀜")
        return self


class Order(Record):
    request_id: ID
    revision: Positive
    current_revision: Positive
    data_mode: Mode
    status: Status
    origin_hub_id: ID
    destination_hub_id: ID
    # 같은 거점을 여러 번 들르는 경우에만 1부터 시작하는 방문 번호가 필요하다.
    pickup_stop_seq: Positive | None = None
    dropoff_stop_seq: Positive | None = None
    required_type: Vehicle
    allow_consolidation: bool = False
    weight_kg: Positive
    volume_m3: Volume | None = None
    items: list[Item]
    preferred_at: Time
    selected_pickup_at: Time
    latest_at: Time
    delivery_deadline_at: Time | None = None
    load_min: Minutes
    unload_min: Minutes
    fare_krw: Won | None = None

    @model_validator(mode="after")
    def check_order(self):
        if not self.preferred_at <= self.selected_pickup_at <= self.latest_at:
            raise RuleViolation("선택한 상차 시각이 허용 범위를 벗어남")
        if self.delivery_deadline_at is not None and self.delivery_deadline_at < self.selected_pickup_at:
            raise RuleViolation("배송 마감이 선택한 상차 시각보다 빠름")
        if self.items and sum(i.weight_kg for i in self.items) != self.weight_kg:
            raise RuleViolation("품목 총중량 합계와 주문 중량이 다름")
        if self.items and self.volume_m3 is not None and all(i.volume_m3 is not None for i in self.items):
            if sum(Decimal(str(i.volume_m3)) for i in self.items) != Decimal(str(self.volume_m3)):
                raise RuleViolation("품목 부피 합계와 주문 부피가 다름")
        return self


class OperatingCosts(Record):
    """이 요청을 추가할 때만 늘어나는 기사 부담액. 미확인과 명시적인 0원을 구분한다."""
    fuel_krw: Won | None = None
    toll_krw: Won | None = None
    other_krw: Won | None = None


class AddOn(Order):
    additional_cost_krw: Won | None = None
    operating_costs: OperatingCosts | None = None
    cost_source: Label | None = None
    cost_calculated_at: Time | None = None


class Stop(Record):
    hub_id: ID
    # 확정된 운행에 별도 대기나 휴식이 있으면 출발 하한을 보존한다.
    planned_departure_at: Time | None = None


class Segment(Record):
    segment_min: Minutes | None
    segment_km: Distance | None


class Trip(Record):
    trip_id: ID
    driver_id: ID
    vehicle_id: ID
    current_route_revision: Positive
    status: Literal["PLANNED", "IN_TRANSIT", "COMPLETED"]
    has_loaded_event: bool
    approval_status: Literal["PENDING", "APPROVED", "SUSPENDED"]
    accepting_calls: bool
    data_mode: Mode
    route_source: ID
    vehicle_type: Vehicle
    capacity_kg: Positive
    capacity_volume_m3: Volume | None = None
    cargo_bay_length_m: Metres | None = None
    cargo_bay_width_m: Metres | None = None
    cargo_bay_height_m: Metres | None = None
    door_width_m: Metres | None = None
    door_height_m: Metres | None = None
    # 단일 온도 적재함. 요구 온도가 있는 경우 실제 운행 설정값을 대조한다.
    temperature_c: Temperature | None = None
    available_from: Time
    available_to: Time
    start_at: Time
    has_overlap: bool | None
    next_pickup_at: Time | None
    transfer_min: Minutes | None
    stops: Annotated[list[Stop], Field(min_length=2)]
    segments: list[Segment]
    orders: Annotated[list[Order], Field(min_length=1)]

    @model_validator(mode="after")
    def check_trip(self):
        if len(self.segments) != len(self.stops) - 1:
            raise RuleViolation("방문지 사이의 이동 구간 개수 오류")
        if self.available_from >= self.available_to:
            raise RuleViolation("근무 시각이 뒤바뀜")
        if self.next_pickup_at is None and self.transfer_min is not None:
            raise RuleViolation("다음 예약 없는 이동 시간")
        if self.data_mode == "REAL" and demo_source(self.route_source):
            raise RuleViolation("실운행에 시연 경로 사용 불가")
        return self


class Rule(Record):
    cargo_category_a: Label
    cargo_category_b: Label
    decision: Literal["ALLOW", "DENY", "REVIEW"]
    rule_version: ID | None = None

    @property
    def pair(self):
        return tuple(sorted((self.cargo_category_a, self.cargo_category_b)))


class Batch(Record):
    batch_id: RunID
    evaluated_at: Time
    trip: Trip
    requests: list[AddOn]
    rule_version: ID | None
    rules: list[Rule]

    @model_validator(mode="after")
    def check_batch(self):
        orders = self.trip.orders + self.requests
        if len({o.request_id for o in orders}) != len(orders):
            raise RuleViolation("확정 주문 또는 추가 요청의 번호 중복")
        if len({r.pair for r in self.rules}) != len(self.rules):
            raise RuleViolation("동일 분류 쌍에 규칙이 두 개 이상 있음")
        if any("rule_version" in r.model_fields_set and r.rule_version != self.rule_version for r in self.rules):
            raise RuleViolation("조회 버전과 품목별 호환 규칙 버전이 다름")
        if any(o.data_mode != self.trip.data_mode for o in orders):
            raise RuleViolation("시연과 실제 주문 혼용 불가")
        if self.trip.data_mode == "REAL" and demo_source(self.rule_version):
            raise RuleViolation("실운행에 시연 호환 규칙 사용 불가")
        return self
