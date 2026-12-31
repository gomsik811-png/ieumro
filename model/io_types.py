"""Django 내부의 자동 배차 1회 계약. DB, 인증, 제안 발송과 독립적이다."""

from datetime import datetime, timedelta
from decimal import Decimal
import re
from typing import Annotated, Literal

from pydantic import (
    AfterValidator, AwareDatetime, BaseModel, BeforeValidator, ConfigDict, Field,
    MISSING, model_validator,
)

from .initial_load import DEFAULT_FILL_RATE


class RuleViolation(ValueError):
    """원본 값 없이 작성된 규칙 위반 안내."""


def _timestamp(value):
    # 숫자 epoch, 현지 시각 추측, Pydantic의 문자열 자동 변환을 허용하지 않는다.
    if not isinstance(value, str) or not re.fullmatch(
        r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
        r"(?:\.[0-9]{1,6})?(?:Z|[+-][0-9]{2}:[0-5][0-9])", value
    ):
        raise RuleViolation("UTC 오프셋이 포함된 ISO 8601 시각 필요")
    return datetime.fromisoformat(value)


def _scale(places):
    def validate(value):
        if Decimal(str(value)).as_tuple().exponent < -places:
            raise RuleViolation(f"소수 {places}자리 초과")
        return value
    return AfterValidator(validate)


Time = Annotated[AwareDatetime, BeforeValidator(_timestamp)]
ID = Annotated[str, Field(pattern=r"^[^\s\x00-\x1f\x7f]+$")]
RunID = Annotated[str, Field(pattern=r"^[^:\s\x00-\x1f\x7f]+$")]
Positive = Annotated[int, Field(gt=0, le=2_147_483_647)]
Minutes = Annotated[int, Field(ge=0, le=2_147_483_647)]
Distance = Annotated[float, Field(ge=0, lt=10_000_000, json_schema_extra={"multipleOf": 0.001}), _scale(3)]
Volume = Annotated[float, Field(gt=0, lt=100_000_000, json_schema_extra={"multipleOf": 0.0001}), _scale(4)]
Length = Annotated[float, Field(gt=0, lt=100_000, json_schema_extra={"multipleOf": 0.001}), _scale(3)]
# [길이, 너비, 높이] 순서의 미터 단위 세 변. 부분 입력과 잘못된 단위를 허용하지 않는다.
Size = Annotated[list[Length], Field(min_length=3, max_length=3)]
Version = Literal["recommendation.v1"]
Mode = Literal["DEMO", "REAL"]
Purpose = Literal["PREVIEW", "SELECTED"]
State = Literal["EMPTY", "RESERVED", "DRIVING"]
ScoreVersion = Literal["score-v1.1", "score-v1.2"]
PreferenceSource = Literal["REGISTERED_REGIONS", "UNREGISTERED", "MISSING_REGION"]
Vehicle = Literal["COLD", "DRY"]
Reason = Literal[
    "OFF_DUTY", "DISTANCE_LIMIT", "ROUTE", "TYPE", "CAPACITY", "CARGO_DIMENSIONS",
    "CARGO_PLACEMENT_REVIEW", "TOO_EARLY", "TOO_LATE", "OVERLAP", "MISSING_DATA",
]


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class Request(Record):
    request_id: ID
    revision: Positive
    dispatch_mode: Literal["AUTO"]
    origin_hub_id: ID
    destination_hub_id: ID
    required_type: Vehicle
    weight_kg: Positive
    volume_m3: Volume | None
    cargo_sizes_m: list[Size] = Field(default_factory=list)
    # 실제 해당 차수의 품목 코드. 미등록 코드는 None으로 보존한다.
    cargo_category_codes: list[ID | None] = Field(default_factory=list)
    # 기존 v1 입력에는 수량이 없었다. DB와 신규 임시 입력은 치수별 실제 수량을 전달한다.
    cargo_quantities: list[Positive] | None = None
    preferred_at: Time
    latest_at: Time
    selected_pickup_at: Time
    step_min: Positive
    load_min: Minutes
    drive_min: Positive
    unload_min: Minutes
    delivery_deadline_at: Time | None
    fare_krw: Annotated[int, Field(ge=0, le=9_223_372_036_854_775_807)] | None

    @model_validator(mode="after")
    def check_cargo_quantities(self):
        if self.cargo_quantities is not None and len(self.cargo_quantities) != len(self.cargo_sizes_m):
            raise RuleViolation("화물 치수와 수량의 품목 수가 다름")
        return self

    def check_selection(self):
        if not self.preferred_at <= self.selected_pickup_at <= self.latest_at:
            raise RuleViolation("선택 시각이 허용 범위를 벗어남")
        if self.delivery_deadline_at is not None and self.delivery_deadline_at < self.selected_pickup_at:
            raise RuleViolation("배송 마감은 현재 선택한 상차 시각보다 이르면 안 됨")
        if (self.selected_pickup_at - self.preferred_at) % timedelta(minutes=self.step_min):
            raise RuleViolation("조회 간격에 맞지 않는 시각")


class Availability(Record):
    driver_id: ID
    availability_id: ID
    vehicle_id: ID
    data_mode: Mode
    approval_status: Literal["APPROVED"]
    accepting_calls: bool
    origin_hub_id: ID
    destination_hub_id: ID
    vehicle_type: Vehicle
    capacity_kg: Positive
    capacity_volume_m3: Volume | None
    cargo_bay_m: Size | None = None
    volume_fill_rate: Annotated[float, Field(gt=0, le=1)] = float(DEFAULT_FILL_RATE)
    available_from: Time
    available_to: Time
    deadhead_km: Distance | None
    approach_min: Minutes | None
    # 생략은 기존 점수식, 명시한 null은 지역 선호 미설정이다. 생략한 필드는 출력하지 않는다.
    prefers_origin: bool | None | MISSING = MISSING
    prefers_destination: bool | None
    preference_source: PreferenceSource | MISSING = MISSING
    driver_state: State
    has_overlap: bool | None
    current_unload_at: Time | None
    next_pickup_at: Time | None
    transfer_min: Minutes | None
    schedule_resolved: bool = False

    @model_validator(mode="after")
    def check_schedule(self):
        if self.prefers_origin is not MISSING and (self.prefers_origin is None) != (self.prefers_destination is None):
            raise RuleViolation("상·하차지 선호는 둘 다 참·거짓이거나 둘 다 null이어야 함")
        if self.preference_source is not MISSING:
            if self.prefers_origin is MISSING or (self.preference_source == "REGISTERED_REGIONS") != (self.prefers_origin is not None):
                raise RuleViolation("선호 입력의 출처와 상·하차지 선호가 일치해야 함")
        if self.available_from >= self.available_to:
            raise RuleViolation("근무 종료는 시작보다 늦어야 함")
        if self.driver_state != "DRIVING" and self.current_unload_at is not None:
            raise RuleViolation("운송 중일 때만 현재 운행의 하차 시각을 받음")
        if self.driver_state == "EMPTY" and self.next_pickup_at is not None:
            raise RuleViolation("예약된 운행이 있는 경우 EMPTY 사용 불가")
        if self.next_pickup_at is None and self.transfer_min is not None:
            raise RuleViolation("다음 상차 시각 없는 이동 시간")
        return self


class Evaluation(Record):
    schema_version: Version
    run_id: RunID
    purpose: Purpose
    match_mode: Literal["INITIAL"]
    data_mode: Mode
    evaluated_at: Time
    pickup_at: Time
    request: Request
    candidates: list[Availability]
    score_version: ScoreVersion | MISSING = MISSING

    @model_validator(mode="after")
    def check_batch(self):
        r = self.request
        r.check_selection()
        if not r.preferred_at <= self.pickup_at <= r.latest_at:
            raise RuleViolation("평가 시각이 상차 허용 범위를 벗어남")
        if (self.pickup_at - r.preferred_at) % timedelta(minutes=r.step_min):
            raise RuleViolation("조회 간격에 맞지 않는 시각")
        if self.purpose == "SELECTED":
            if self.pickup_at != r.selected_pickup_at or r.fare_krw is None:
                raise RuleViolation("선택한 상차 시각 일치와 확정 운임 필요")
        if any(c.data_mode != self.data_mode for c in self.candidates):
            raise RuleViolation("DEMO와 REAL을 섞을 수 없음")
        if len({c.prefers_origin is MISSING for c in self.candidates}) > 1:
            raise RuleViolation("같은 평가에서 상차지 선호 필드의 제공과 생략을 섞을 수 없음")
        if self.score_version is not MISSING and any(
            (c.prefers_origin is not MISSING) != (self.score_version == "score-v1.2") for c in self.candidates
        ):
            raise RuleViolation("명시한 점수식과 선호 입력 형식이 서로 다름")
        if len({c.availability_id for c in self.candidates}) != len(self.candidates):
            raise RuleViolation("중복된 가용 시간 ID")
        drivers, vehicles = {}, {}
        for c in self.candidates:
            driver = (c.accepting_calls, c.driver_state, c.current_unload_at, c.next_pickup_at)
            if c.prefers_origin is not MISSING:
                # 기사 단위로 등록한 지역은 같은 요청의 근무 시간대마다 달라질 수 없다.
                driver += (c.prefers_origin, c.prefers_destination, c.preference_source)
            vehicle = (c.vehicle_type, c.capacity_kg, c.capacity_volume_m3, c.cargo_bay_m, c.volume_fill_rate)
            if drivers.setdefault(c.driver_id, driver) != driver:
                raise RuleViolation("같은 시점의 기사 상태가 서로 다름")
            if vehicles.setdefault(c.vehicle_id, vehicle) != vehicle:
                raise RuleViolation("동일 차량 제원이 서로 다름")
        return self


class Run(Record):
    run_id: RunID
    request_id: ID
    revision: Positive
    pickup_at: AwareDatetime
    evaluated_at: AwareDatetime
    match_mode: Literal["INITIAL"]
    data_mode: Mode
    policy: Literal["SCORE", "DISTANCE"]
    model_version: Literal["score-v1.1", "score-v1.2"] | None
    fallback_reason: Literal["SCORE_UNAVAILABLE"] | None
    max_deadhead_km: Literal[30]
    eligible_count: Annotated[int, Field(ge=0)]


class Parts(Record):
    state: Annotated[float, Field(ge=0, le=40)]
    distance: Annotated[float, Field(ge=0, le=25)]
    slack: Annotated[float, Field(ge=0, le=20)]
    load: Annotated[float, Field(ge=0, le=5)]
    preference: Annotated[float, Field(ge=0, le=10)]


class Snapshot(Record):
    schema_version: Version
    purpose: Purpose
    weight_kg: Positive
    capacity_kg: Positive
    slack_min: int | None
    # 기사별로 근무가 여러 개일 때 원래의 판정 사유를 전부 유지한다.
    by_availability: dict[str, list[Reason]]
    preference_source: PreferenceSource | MISSING = MISSING


class Candidate(Record):
    run_id: RunID
    driver_id: ID
    availability_id: ID
    vehicle_id: ID
    eligible: bool
    reason_codes: list[Reason]
    rank: Positive | None
    driver_state: State
    deadhead_km: Distance | None
    approach_min: Minutes | None
    remaining_min: int
    load_ratio: float | None
    prefers_origin: bool | None | MISSING = MISSING
    prefers_destination: bool | None
    feature_snapshot: Snapshot
    score: Annotated[float, Field(ge=0, le=100)] | None
    grade: Literal["A", "B", "C"] | None
    score_parts: Parts | None
    recommend_reasons: Annotated[list[str], Field(max_length=2)]


class Result(Record):
    schema_version: Version
    purpose: Purpose
    expected_unload_at: AwareDatetime
    run: Run
    candidates: list[Candidate]
