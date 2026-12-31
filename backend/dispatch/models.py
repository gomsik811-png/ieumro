"""팀 SQL로 만든 freight 테이블에 연결하는 모델.

모두 managed = False다. 테이블은 dispatch/sql의 SQL이 만들고 Django는 읽고 쓰기만 한다.
제안 발송, 수락, 만료는 이 모델로 직접 고치지 않고 services.py에서 SQL 함수를 호출한다.
"""

from datetime import timedelta

from django.contrib.postgres.fields import ArrayField
from django.db import models
from django.db.models.functions import Now

ONE = models.DO_NOTHING


class Shipper(models.Model):
    shipper_id = models.TextField(primary_key=True)
    display_name = models.TextField()
    contact_name = models.TextField(null=True)
    contact_phone = models.TextField(null=True)
    account_id = models.TextField(null=True, unique=True)

    class Meta:
        managed = False
        db_table = "shippers"


class Driver(models.Model):
    driver_id = models.TextField(primary_key=True)
    display_name = models.TextField(null=True)
    contact_phone = models.TextField(null=True)
    account_id = models.TextField(null=True, unique=True)
    accepting_calls = models.BooleanField(default=False)
    approval_status = models.TextField(default="PENDING")
    data_mode = models.TextField()

    class Meta:
        managed = False
        db_table = "drivers"


class BodyType(models.Model):
    code = models.TextField(primary_key=True)
    name = models.TextField(unique=True)
    sort_order = models.IntegerField()
    active = models.BooleanField(default=True)

    class Meta:
        managed = False
        db_table = "body_types"


class TonnageClass(models.Model):
    code = models.TextField(primary_key=True)
    name = models.TextField(unique=True)
    size_rank = models.IntegerField(unique=True)
    active = models.BooleanField(default=True)

    class Meta:
        managed = False
        db_table = "tonnage_classes"


class Vehicle(models.Model):
    vehicle_id = models.TextField(primary_key=True)
    plate_no = models.TextField(null=True, unique=True)
    body_type = models.ForeignKey(BodyType, ONE, db_column="body_type", null=True)
    tonnage_class = models.ForeignKey(TonnageClass, ONE, db_column="tonnage_class", null=True)
    vehicle_type = models.TextField()
    capacity_kg = models.IntegerField()
    capacity_volume_m3 = models.DecimalField(max_digits=12, decimal_places=4, null=True)
    # 적재함 안쪽의 크기
    cargo_bay_length_m = models.DecimalField(max_digits=8, decimal_places=3, null=True)
    cargo_bay_width_m = models.DecimalField(max_digits=8, decimal_places=3, null=True)
    cargo_bay_height_m = models.DecimalField(max_digits=8, decimal_places=3, null=True)
    door_width_m = models.DecimalField(max_digits=8, decimal_places=3, null=True)
    door_height_m = models.DecimalField(max_digits=8, decimal_places=3, null=True)

    class Meta:
        managed = False
        db_table = "vehicles"


class DriverVehicle(models.Model):
    """기사가 등록한 차량 한 대. 일정에 새 차량을 쓰면 DB 트리거가 넣는다."""

    pk = models.CompositePrimaryKey("driver_id", "vehicle_id")
    driver = models.ForeignKey(Driver, ONE)
    vehicle = models.ForeignKey(Vehicle, ONE, related_name="owners")
    registered_at = models.DateTimeField(db_default=Now())
    active = models.BooleanField(default=True)

    class Meta:
        managed = False
        db_table = "driver_vehicles"


class Source(models.Model):
    source_id = models.TextField(primary_key=True)
    title = models.TextField()
    snapshot_id = models.TextField()
    collected_at = models.DateTimeField()

    class Meta:
        managed = False
        db_table = "sources"


class Region(models.Model):
    """기사가 선호 지역으로 고르는 시·군 또는 광역시 하나."""

    code = models.TextField(primary_key=True)
    name = models.TextField(unique=True)
    full_name = models.TextField(unique=True)
    sort_order = models.IntegerField()
    active = models.BooleanField(default=True)

    class Meta:
        managed = False
        db_table = "regions"


class DriverPreferredRegion(models.Model):
    """기사가 고른 선호 지역 하나. 추천 점수(score-v1.2)에 쓰고 콜을 막지는 않는다."""

    pk = models.CompositePrimaryKey("driver_id", "region_id")
    driver = models.ForeignKey(Driver, ONE, related_name="preferred_regions")
    region = models.ForeignKey(Region, ONE, db_column="region_code")
    created_at = models.DateTimeField(db_default=Now())

    class Meta:
        managed = False
        db_table = "driver_preferred_regions"


class Hub(models.Model):
    hub_id = models.TextField(primary_key=True)
    hub_type = models.TextField()
    name = models.TextField()
    address = models.TextField()
    region = models.ForeignKey(Region, ONE, db_column="region_code", null=True)
    area = models.TextField(null=True)
    lat = models.DecimalField(max_digits=9, decimal_places=6, null=True)
    lon = models.DecimalField(max_digits=9, decimal_places=6, null=True)
    coordinate_status = models.TextField(default="MISSING")
    coordinate_source = models.ForeignKey(Source, ONE, null=True)
    data_mode = models.TextField()

    class Meta:
        managed = False
        db_table = "hubs"


class ActiveAvailability(models.Manager):
    def get_queryset(self):
        return super().get_queryset().filter(deleted_at=None)


class Availability(models.Model):
    """기사가 등록한 운행 정보 한 건: 구간, 차량, 근무 시간, 상차지까지의 거리."""

    availability_id = models.TextField(primary_key=True)
    driver = models.ForeignKey(Driver, ONE, related_name="availabilities")
    vehicle = models.ForeignKey(Vehicle, ONE)
    origin_hub = models.ForeignKey(Hub, ONE, related_name="+")
    destination_hub = models.ForeignKey(Hub, ONE, related_name="+")
    available_from = models.DateTimeField()
    available_to = models.DateTimeField()
    deadhead_km = models.DecimalField(max_digits=10, decimal_places=3, null=True)
    approach_min = models.IntegerField(null=True)
    prefers_destination = models.BooleanField(null=True)
    data_mode = models.TextField()
    deleted_at = models.DateTimeField(null=True)

    # 지운 일정은 기본 조회에서 뺀다. 추천 이력에서 따라가는 조회는 지운 일정도 읽는다.
    objects = ActiveAvailability()
    with_deleted = models.Manager()

    class Meta:
        managed = False
        db_table = "driver_availability"


class Request(models.Model):
    request_id = models.TextField(primary_key=True)
    shipper = models.ForeignKey(Shipper, ONE)
    current_revision = models.IntegerField(default=1)
    status = models.TextField(default="OPEN")
    data_mode = models.TextField()
    created_at = models.DateTimeField(db_default=Now())
    wait_for_driver = models.BooleanField(default=False)
    # 화주만 고친다. 고치면 이미 보낸 인수 번호는 SQL 트리거가 무효로 바꾼다.
    receiver_name = models.TextField(null=True)
    receiver_phone = models.TextField(null=True)

    class Meta:
        managed = False
        db_table = "requests"


class RequestRevisionQuerySet(models.QuerySet):
    def with_order(self):
        """OrderSerializer로 보낼 때 필요한 거점과 화물 종류 코드를 함께 읽는다."""
        item = CargoItem.objects.filter(request_id=models.OuterRef("request_id"), revision=models.OuterRef("revision"))
        return self.select_related("request", "origin_hub", "destination_hub").annotate(
            category_code=models.Subquery(item.order_by("cargo_item_id").values("category_id")[:1])
        )


class RequestRevision(models.Model):
    pk = models.CompositePrimaryKey("request_id", "revision")
    request = models.ForeignKey(Request, ONE, related_name="revisions")
    revision = models.IntegerField()
    origin_hub = models.ForeignKey(Hub, ONE, related_name="+")
    destination_hub = models.ForeignKey(Hub, ONE, related_name="+")
    required_type = models.TextField()
    weight_kg = models.IntegerField()
    volume_m3 = models.DecimalField(max_digits=12, decimal_places=4, null=True)
    cargo_category = models.TextField(null=True)
    allow_consolidation = models.BooleanField(default=False)
    preferred_at = models.DateTimeField()
    latest_at = models.DateTimeField()
    selected_pickup_at = models.DateTimeField()
    delivery_deadline_at = models.DateTimeField(null=True)
    step_min = models.IntegerField(default=30)
    load_min = models.IntegerField()
    drive_min = models.IntegerField()
    unload_min = models.IntegerField()
    time_source = models.TextField(null=True)
    route_km = models.DecimalField(max_digits=10, decimal_places=3, null=True)
    fare_krw = models.BigIntegerField(null=True)
    dispatch_mode = models.TextField(default="AUTO")
    submission_id = models.TextField(null=True)
    # 계약서에 옮겨 적는 값. 화물적재요청자는 화주와 다를 때만 있다.
    loading_requester_name = models.TextField(null=True)
    loading_requester_phone = models.TextField(null=True)
    payment_due_on = models.DateField(null=True)
    # 화주가 입력한 주소와 좌표. 셋을 함께 채우거나 비운다. 비어 있으면 거점의 주소를 쓴다.
    origin_address = models.TextField(null=True)
    origin_lat = models.DecimalField(max_digits=9, decimal_places=6, null=True)
    origin_lon = models.DecimalField(max_digits=9, decimal_places=6, null=True)
    destination_address = models.TextField(null=True)
    destination_lat = models.DecimalField(max_digits=9, decimal_places=6, null=True)
    destination_lon = models.DecimalField(max_digits=9, decimal_places=6, null=True)
    created_at = models.DateTimeField(db_default=Now())

    objects = RequestRevisionQuerySet.as_manager()

    class Meta:
        managed = False
        db_table = "request_revisions"

    @property
    def total_min(self):
        return self.load_min + self.drive_min + self.unload_min

    @property
    def expected_unload_at(self):
        return self.selected_pickup_at + timedelta(minutes=self.total_min)

    @property
    def fare_per_km(self):
        return round(self.fare_krw / self.route_km, 1) if self.route_km and self.fare_krw is not None else None


class CargoCategory(models.Model):
    code = models.TextField(primary_key=True)
    name = models.TextField(unique=True)
    group_name = models.TextField(null=True)
    default_mixing = models.TextField(default="REVIEW")
    sort_order = models.IntegerField()
    active = models.BooleanField(default=True)

    class Meta:
        managed = False
        db_table = "cargo_categories"


class CargoItem(models.Model):
    cargo_item_id = models.TextField(primary_key=True)
    request = models.ForeignKey(Request, ONE)
    revision = models.IntegerField()
    cargo_category = models.TextField()
    quantity = models.IntegerField(default=1)
    weight_kg = models.IntegerField()
    volume_m3 = models.DecimalField(max_digits=12, decimal_places=4, null=True)
    # 한 개의 크기. 무게와 부피는 품목 전체의 값이다.
    length_m = models.DecimalField(max_digits=8, decimal_places=3, null=True)
    width_m = models.DecimalField(max_digits=8, decimal_places=3, null=True)
    height_m = models.DecimalField(max_digits=8, decimal_places=3, null=True)
    category = models.ForeignKey(CargoCategory, ONE, null=True, db_column="category_code", related_name="+")
    min_temp_c = models.DecimalField(max_digits=5, decimal_places=2, null=True)
    max_temp_c = models.DecimalField(max_digits=5, decimal_places=2, null=True)
    mixing_restriction = models.TextField(null=True)

    class Meta:
        managed = False
        db_table = "cargo_items"


class MatchRun(models.Model):
    run_id = models.TextField(primary_key=True)
    request = models.ForeignKey(Request, ONE)
    revision = models.IntegerField()
    pickup_at = models.DateTimeField()
    evaluated_at = models.DateTimeField(db_default=Now())
    match_mode = models.TextField(default="INITIAL")
    policy = models.TextField()
    eligible_count = models.IntegerField()
    data_mode = models.TextField()
    max_deadhead_km = models.DecimalField(max_digits=10, decimal_places=3)

    class Meta:
        managed = False
        db_table = "match_runs"


class MatchCandidate(models.Model):
    pk = models.CompositePrimaryKey("run_id", "driver_id")
    run = models.ForeignKey(MatchRun, ONE, related_name="candidates")
    driver = models.ForeignKey(Driver, ONE)
    availability = models.ForeignKey(Availability, ONE, null=True)
    vehicle = models.ForeignKey(Vehicle, ONE, null=True)
    eligible = models.BooleanField()
    reason_codes = ArrayField(models.TextField(), default=list)
    feature_snapshot = models.JSONField()
    rank = models.IntegerField(null=True)
    deadhead_km = models.DecimalField(max_digits=10, decimal_places=3, null=True)
    approach_min = models.IntegerField(null=True)
    remaining_min = models.IntegerField(null=True)
    recommend_reasons = ArrayField(models.TextField(), default=list)
    grade = models.TextField(null=True)
    model_score = models.DecimalField(max_digits=6, decimal_places=1, null=True)
    prefers_destination = models.BooleanField(null=True)  # 평가 당시 값. 선호 true, 비선호 false, 미설정 null
    prefers_origin = models.BooleanField(null=True)  # 상차지 지역 선호. score-v1.2부터 저장

    class Meta:
        managed = False
        db_table = "match_candidates"


class Offer(models.Model):
    """기사 한 명에게 보낸 콜 한 건. 응답과 마감은 SQL 함수만 바꾼다."""

    offer_id = models.TextField(primary_key=True)
    run_id = models.TextField()
    request = models.ForeignKey(Request, ONE)
    revision = models.IntegerField()
    driver = models.ForeignKey(Driver, ONE)
    vehicle = models.ForeignKey(Vehicle, ONE)
    match_mode = models.TextField()
    # 혼적 제안에만 있다. 제안을 만들 때 기준으로 삼은 운행과 경로 차수
    trip_id = models.TextField(null=True)
    base_route_revision = models.IntegerField(null=True)
    offered_at = models.DateTimeField()
    open_at = models.DateTimeField()
    expires_at = models.DateTimeField()
    response = models.TextField()
    closed_at = models.DateTimeField(null=True)
    cancel_reason = models.TextField(null=True)

    class Meta:
        managed = False
        db_table = "offers"


class Trip(models.Model):
    trip_id = models.TextField(primary_key=True)
    driver = models.ForeignKey(Driver, ONE)
    vehicle = models.ForeignKey(Vehicle, ONE)
    current_route_revision = models.IntegerField(default=1)
    reserved_from = models.DateTimeField()
    reserved_to = models.DateTimeField()
    status = models.TextField(default="PLANNED")
    data_mode = models.TextField()

    class Meta:
        managed = False
        db_table = "trips"


class Assignment(models.Model):
    assignment_id = models.TextField(primary_key=True)
    request = models.OneToOneField(Request, ONE, related_name="assignment")
    request_revision = models.IntegerField()
    offer_id = models.TextField(unique=True)
    driver = models.ForeignKey(Driver, ONE)
    vehicle = models.ForeignKey(Vehicle, ONE)
    trip = models.ForeignKey(Trip, ONE)
    joined_revision = models.IntegerField()
    assigned_at = models.DateTimeField(db_default=Now())
    reserved_from = models.DateTimeField()
    reserved_to = models.DateTimeField()
    completed_at = models.DateTimeField(null=True)
    arrived_at = models.DateTimeField(null=True)

    class Meta:
        managed = False
        db_table = "assignments"


class TransportEvent(models.Model):
    event_id = models.TextField(primary_key=True)
    assignment = models.ForeignKey(Assignment, ONE, related_name="events")
    event_type = models.TextField()
    occurred_at = models.DateTimeField()
    lat = models.DecimalField(max_digits=9, decimal_places=6, null=True)
    lon = models.DecimalField(max_digits=9, decimal_places=6, null=True)
    note = models.TextField(null=True)
    data_mode = models.TextField()

    class Meta:
        managed = False
        db_table = "transport_events"


class LocationConsent(models.Model):
    """운송 중 현재 위치를 화주에게 보여 주는 데 대한 기사의 동의. withdrawn_at이 비어 있으면 동의 중이다."""

    consent_id = models.TextField(primary_key=True)
    driver = models.ForeignKey(Driver, ONE, related_name="location_consents")
    policy_version = models.TextField()
    agreed_at = models.DateTimeField()
    withdrawn_at = models.DateTimeField(null=True)

    class Meta:
        managed = False
        db_table = "location_consents"


class Contract(models.Model):
    contract_id = models.TextField(primary_key=True)
    assignment = models.ForeignKey(Assignment, ONE, related_name="contracts")
    version = models.IntegerField()
    status = models.TextField()
    terms = models.JSONField()
    contract_fare_krw = models.BigIntegerField()
    payment_due_on = models.DateField(null=True)
    content_sha256 = models.TextField()
    created_at = models.DateTimeField()

    class Meta:
        managed = False
        db_table = "contracts"


class ContractSignature(models.Model):
    signature_id = models.TextField(primary_key=True)
    contract = models.ForeignKey(Contract, ONE, related_name="signatures")
    content_sha256 = models.TextField()
    signer_role = models.TextField()
    signer_account_id = models.TextField()
    signed_at = models.DateTimeField(db_default=Now())

    class Meta:
        managed = False
        db_table = "contract_signatures"


class DeliveryProof(models.Model):
    proof_id = models.TextField(primary_key=True)
    assignment = models.ForeignKey(Assignment, ONE, related_name="proofs")
    file_path = models.TextField()
    registered_at = models.DateTimeField(db_default=Now())

    class Meta:
        managed = False
        db_table = "delivery_proofs"


class DeliveryCode(models.Model):
    """받는 사람에게 보낸 인수 번호 하나. 저장하면 SQL 트리거가 연락처를 채우고 이전 번호를 무효로 바꾼다."""

    code_id = models.TextField(primary_key=True)
    assignment = models.ForeignKey(Assignment, ONE, related_name="delivery_codes")
    code_hash = models.TextField()
    sent_to_phone = models.TextField()
    issued_at = models.DateTimeField(db_default=Now())
    expires_at = models.DateTimeField()
    failed_count = models.IntegerField(default=0)
    voided_at = models.DateTimeField(null=True)

    class Meta:
        managed = False
        db_table = "delivery_codes"


class DeliveryApproval(models.Model):
    """번호를 받을 수 없을 때 기사가 화주에게 보낸 하차 승인 요청."""

    approval_id = models.TextField(primary_key=True)
    assignment = models.ForeignKey(Assignment, ONE, related_name="delivery_approvals")
    reason = models.TextField()
    status = models.TextField(default="PENDING")
    requested_at = models.DateTimeField(db_default=Now())
    decided_at = models.DateTimeField(null=True)
    reject_reason = models.TextField(null=True)

    class Meta:
        managed = False
        db_table = "delivery_approvals"


class DeliveryConfirmation(models.Model):
    """배차 한 건의 인수를 확인한 기록. method는 CODE(인수 번호) 또는 SHIPPER(화주 승인)."""

    assignment = models.OneToOneField(Assignment, ONE, primary_key=True, related_name="delivery_confirmation")
    method = models.TextField()
    code = models.ForeignKey(DeliveryCode, ONE, null=True)
    approval = models.ForeignKey(DeliveryApproval, ONE, null=True)
    confirmed_at = models.DateTimeField(db_default=Now())

    class Meta:
        managed = False
        db_table = "delivery_confirmations"


class DemoMessage(models.Model):
    """시연에서 받는 사람에게 보낸 모의 메시지. 번호가 그대로 들어가므로 기사용 응답에 넣지 않는다."""

    message_id = models.TextField(primary_key=True)
    request = models.ForeignKey(Request, ONE, related_name="demo_messages")
    data_mode = models.TextField(default="DEMO")
    to_phone = models.TextField()
    body = models.TextField()
    sent_at = models.DateTimeField(db_default=Now())

    class Meta:
        managed = False
        db_table = "demo_messages"


class FareItem(models.Model):
    fare_item_id = models.TextField(primary_key=True)
    assignment = models.ForeignKey(Assignment, ONE, related_name="fare_items")
    item_type = models.TextField()
    amount_krw = models.BigIntegerField()
    reason = models.TextField()
    registered_by = models.TextField()
    status = models.TextField(default="PENDING")
    created_at = models.DateTimeField(db_default=Now())
    decided_at = models.DateTimeField(null=True)
    reject_reason = models.TextField(null=True)

    class Meta:
        managed = False
        db_table = "fare_items"


class Settlement(models.Model):
    """배차 한 건의 정산. 금액은 기사 몫이며 SQL 트리거가 채우고 고친다."""

    settlement_id = models.TextField(primary_key=True)
    assignment = models.OneToOneField(Assignment, ONE, related_name="settlement")
    amount_krw = models.BigIntegerField()
    status = models.TextField(default="PENDING")
    created_at = models.DateTimeField(db_default=Now())
    settled_at = models.DateTimeField(null=True)
    data_mode = models.TextField()

    class Meta:
        managed = False
        db_table = "settlements"


class Payment(models.Model):
    """결제 시도 한 번. 승인되면 SQL 트리거가 정산을 완료한다."""

    payment_id = models.TextField(primary_key=True)
    settlement = models.ForeignKey(Settlement, ONE, related_name="payments")
    payment_key = models.TextField()
    provider = models.TextField(default="MOCK")
    method = models.TextField()
    settlement_krw = models.BigIntegerField()
    fee_rate = models.DecimalField(max_digits=5, decimal_places=4)
    fee_krw = models.BigIntegerField()
    total_krw = models.BigIntegerField()
    status = models.TextField(default="REQUESTED")
    transaction_id = models.TextField(null=True)
    failure_reason = models.TextField(null=True)
    requested_at = models.DateTimeField(db_default=Now())
    responded_at = models.DateTimeField(null=True)
    data_mode = models.TextField()

    class Meta:
        managed = False
        db_table = "payments"
