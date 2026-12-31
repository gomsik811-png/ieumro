import math
import re
from decimal import ROUND_UP, Decimal

from django.conf import settings
from django.contrib.auth.models import User
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.utils import timezone
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from model.cargo_vehicle import vehicle_type_matches
from model.slots import MAX_SLOTS, slot_count

from . import places, receipts
from .errors import Conflict
from .mock_pg import CARDS
from .models import Availability, BodyType, CargoCategory, Hub, TonnageClass, Vehicle

VEHICLE_TYPES = [("DRY", "일반"), ("COLD", "냉장")]
ROLES = [("SHIPPER", "화주"), ("DRIVER", "기사")]
DISPATCH_MODES = [("DIRECT", "직접 배차"), ("AUTO", "자동 추천")]
MAX_INT = 2_147_483_647


class ErrorSerializer(serializers.Serializer):
    code = serializers.CharField()
    message = serializers.CharField()


class UsernameSerializer(serializers.Serializer):
    """가입과 중복 확인이 같은 형식 검사를 쓰게 한다."""

    username = serializers.CharField(max_length=150, validators=[User.username_validator])

    def validate_username(self, value):
        # create_user()도 이렇게 바꿔 저장한다. 전각 문자로 쓴 같은 아이디를 놓치지 않는다.
        return User.normalize_username(value)


class UsernameCheckSerializer(serializers.Serializer):
    available = serializers.BooleanField()
    code = serializers.CharField(required=False, help_text="쓸 수 없을 때만. USERNAME_TAKEN")
    message = serializers.CharField(required=False, help_text="쓸 수 없을 때만")


class SignupSerializer(UsernameSerializer):
    password = serializers.CharField(write_only=True)
    role = serializers.ChoiceField(ROLES)
    display_name = serializers.CharField(max_length=50, help_text="화주는 상호, 기사는 이름")
    phone = serializers.CharField(max_length=20, required=False)

    def validate(self, data):
        try:
            validate_password(data["password"], User(username=data["username"]))
        except DjangoValidationError as exc:
            raise serializers.ValidationError({"password": exc.messages}) from exc
        return data


class MeSerializer(serializers.Serializer):
    username = serializers.CharField()
    role = serializers.ChoiceField(ROLES)
    display_name = serializers.CharField()
    contact_phone = serializers.CharField(required=False, allow_null=True, help_text="기사에게만 있음")
    approval_status = serializers.CharField(required=False, help_text="PENDING, APPROVED, SUSPENDED. 기사에게만 있음")
    accepting_calls = serializers.BooleanField(required=False, help_text="기사에게만 있음")
    driver_status = serializers.CharField(required=False, help_text="OFF, READY, RESERVED, DRIVING. 기사에게만 있음")


class LogoutSerializer(serializers.Serializer):
    refresh = serializers.CharField()


class HubSerializer(serializers.ModelSerializer):
    class Meta:
        model = Hub
        fields = ["hub_id", "name", "address", "area", "lat", "lon"]


class HubPathQuerySerializer(serializers.Serializer):
    origin_hub_id = serializers.CharField(help_text="상차 거점 번호")
    destination_hub_id = serializers.CharField(help_text="하차 거점 번호")


class HubPathSerializer(serializers.Serializer):
    path = serializers.ListField(
        child=serializers.ListField(child=serializers.FloatField(), min_length=2, max_length=2),
        help_text="상차지에서 하차지까지의 도로 경로 [[위도, 경도], …]. 경로를 준비하지 않은 구간이면 빈 목록",
    )


class CargoCategorySerializer(serializers.ModelSerializer):
    group_name = serializers.CharField(allow_null=True, help_text="목록에서 묶어 보여 줄 이름")

    class Meta:
        model = CargoCategory
        fields = ["code", "name", "group_name"]


SIZES = {"length_cm": "length_m", "width_cm": "width_m", "height_cm": "height_m"}
MAX_VOLUME_M3 = Decimal("99999999.9999")


def size_field(name):
    return serializers.DecimalField(
        6, 1, required=False, min_value=Decimal("0.1"), help_text=f"화물 한 개의 {name}(cm). 세 변을 함께 보낸다"
    )


def total_volume_m3(length_cm, width_cm, height_cm, quantity):
    """부피 계산은 여기 한 곳에서만 한다. 실제보다 작게 저장하지 않도록 넷째 자리에서 올린다."""
    return (length_cm * width_cm * height_cm * quantity / 1_000_000).quantize(Decimal("0.0001"), ROUND_UP)


class ReceiverSerializer(serializers.Serializer):
    receiver_name = serializers.CharField(max_length=50, help_text="받는 사람의 이름")
    receiver_phone = serializers.CharField(max_length=20, help_text="받는 사람의 휴대폰. 010-1234-5678로 저장한다")

    def validate_receiver_phone(self, value):
        digits = re.sub(r"[\s-]", "", value)
        if not re.fullmatch(r"01[016789][0-9]{7,8}", digits):
            raise serializers.ValidationError("휴대폰 번호를 확인해 주세요.")
        return f"{digits[:3]}-{digits[3:-4]}-{digits[-4:]}"


class PlacesSerializer(serializers.Serializer):
    """상차지와 하차지. 곳마다 거점을 고르거나 주소를 입력한다. 주소를 보내면 거점은 서버가 정한다."""

    origin_hub_id = serializers.CharField(max_length=100, required=False, help_text="거점을 고를 때만 보낸다")
    destination_hub_id = serializers.CharField(max_length=100, required=False, help_text="거점을 고를 때만 보낸다")
    origin_address = serializers.CharField(max_length=200, required=False, help_text="상차지 주소. 위도, 경도와 함께 보낸다")
    origin_lat = serializers.DecimalField(9, 6, required=False, min_value=33, max_value=39)
    origin_lon = serializers.DecimalField(9, 6, required=False, min_value=124, max_value=132)
    destination_address = serializers.CharField(max_length=200, required=False, help_text="하차지 주소. 위도, 경도와 함께 보낸다")
    destination_lat = serializers.DecimalField(9, 6, required=False, min_value=33, max_value=39)
    destination_lon = serializers.DecimalField(9, 6, required=False, min_value=124, max_value=132)

    def validate(self, data):
        for side in places.SIDES:
            sent = [f"{side}_{name}" in data for name in ("address", "lat", "lon")]
            if any(sent) and not all(sent):
                raise serializers.ValidationError({f"{side}_address": "주소를 다시 찾아 주세요."})
            if not any(sent) and f"{side}_hub_id" not in data:
                raise serializers.ValidationError({f"{side}_hub_id": "이 필드는 필수 항목입니다."})
        return data


class RoutePreviewSerializer(serializers.Serializer):
    """입력한 두 곳의 거리와, 콜을 보낼 거점"""

    origin_area = serializers.CharField(help_text="노선 표지판에 쓸 짧은 이름")
    destination_area = serializers.CharField()
    origin_hub = HubSerializer(allow_null=True, help_text="연결할 거점. 가까운 거점이 없으면 null")
    destination_hub = HubSerializer(allow_null=True)
    route_km = serializers.FloatField()
    drive_min = serializers.IntegerField()
    toll_krw = serializers.IntegerField(allow_null=True, help_text="승용차·소형 화물차 기준 통행료. 거점만 골랐으면 null")
    problem = serializers.CharField(allow_null=True, help_text="등록할 수 없는 이유. 등록할 수 있으면 null")


class RequestCreateSerializer(PlacesSerializer):
    required_type = serializers.ChoiceField(VEHICLE_TYPES)
    cargo_category = serializers.CharField(max_length=50, help_text="자세한 품명")
    category_code = serializers.CharField(
        required=False,
        allow_null=True,
        allow_blank=True,
        help_text="화물 종류 코드. 화물 종류 목록에서 고른다",
    )
    weight_kg = serializers.IntegerField(min_value=1, max_value=MAX_INT)
    volume_m3 = serializers.DecimalField(
        12,
        4,
        required=False,
        min_value=Decimal("0.0001"),
        help_text="화물 전체의 부피. 크기를 모를 때만 보낸다. 크기를 보내면 서버가 계산한다",
    )
    length_cm = size_field("가로")
    width_cm = size_field("세로")
    height_cm = size_field("높이")
    quantity = serializers.IntegerField(default=1, min_value=1, max_value=10_000, help_text="같은 크기의 화물 수")
    preferred_at = serializers.DateTimeField(help_text="희망 상차 시각")
    latest_at = serializers.DateTimeField(help_text="늦어도 되는 상차 시각")
    delivery_deadline_at = serializers.DateTimeField(required=False)
    load_min = serializers.IntegerField(default=15, min_value=0, max_value=600)
    unload_min = serializers.IntegerField(default=15, min_value=0, max_value=600)
    fare_krw = serializers.IntegerField(min_value=0, max_value=1_000_000_000)
    dispatch_mode = serializers.ChoiceField(DISPATCH_MODES)
    allow_consolidation = serializers.BooleanField(default=False)
    payment_due_on = serializers.DateField(
        required=False, allow_null=True, help_text="지급 예정일(YYYY-MM-DD). 기사가 수락하기 전에 보이고 계약서에 들어간다"
    )
    loading_requester_name = serializers.CharField(
        max_length=50, required=False, allow_null=True, help_text="화물적재요청자. 화주와 다를 때만 보낸다"
    )
    loading_requester_phone = serializers.CharField(
        max_length=20, required=False, allow_null=True, help_text="화물적재요청자의 연락처. 이름과 함께 보낸다"
    )
    submission_id = serializers.CharField(
        max_length=100,
        required=False,
        help_text="등록 화면을 열 때 만든 고유 번호. 같은 번호로 다시 보내면 처음 등록한 요청을 돌려준다",
    )
    receiver_name = serializers.CharField(max_length=50, required=False, help_text="받는 사람의 이름. 휴대폰과 함께 보낸다")
    receiver_phone = serializers.CharField(max_length=20, required=False, help_text="인수 번호를 받을 휴대폰")

    validate_receiver_phone = ReceiverSerializer.validate_receiver_phone

    def validate(self, data):
        super().validate(data)
        if not vehicle_type_matches(data["required_type"], [data.get("category_code")]):
            raise serializers.ValidationError({"required_type": "냉장 식품은 냉장 차량을 선택해 주세요."})
        if places.has_address(data) and data["allow_consolidation"]:
            raise serializers.ValidationError({"allow_consolidation": "주소를 입력한 화물은 아직 혼적할 수 없습니다."})
        if data["preferred_at"] <= timezone.now():
            raise serializers.ValidationError({"preferred_at": "지금보다 뒤의 시각을 입력해 주세요."})
        if data["latest_at"] < data["preferred_at"]:
            raise serializers.ValidationError({"latest_at": "희망 시각보다 빠를 수 없습니다."})
        if data["dispatch_mode"] == "AUTO" and slot_count(data["preferred_at"], data["latest_at"]) > MAX_SLOTS:
            message = "30분 간격으로 최대 96개 시각을 비교할 수 있습니다. 허용 시간을 줄여 주세요."
            raise Conflict("TOO_MANY_SLOTS", message, status=400, fields={"latest_at": [message]})
        if data.get("delivery_deadline_at") and data["delivery_deadline_at"] < data["latest_at"]:
            raise serializers.ValidationError({"delivery_deadline_at": "상차 시각보다 빠를 수 없습니다."})
        if data.get("payment_due_on") and data["payment_due_on"] < timezone.localdate():
            raise serializers.ValidationError({"payment_due_on": "오늘 이후의 날짜를 입력해 주세요."})
        if data.get("loading_requester_phone") and not data.get("loading_requester_name"):
            raise serializers.ValidationError({"loading_requester_name": "화물적재요청자의 이름을 입력해 주세요."})
        if missing := {"receiver_name", "receiver_phone"} - data.keys():
            if len(missing) == 1:
                raise serializers.ValidationError({missing.pop(): "받는 사람의 이름과 휴대폰을 함께 입력해 주세요."})
        return self.with_volume(data)

    def validate_category_code(self, code):
        if not code:
            return None
        if not CargoCategory.objects.filter(pk=code, active=True).exists():
            raise serializers.ValidationError("목록에 있는 화물 종류를 골라 주세요.")
        return code

    @staticmethod
    def with_volume(data):
        """종류, 크기, 수량을 cargo로 묶고, 크기가 있으면 부피를 계산해 넣는다."""
        category_id = data.pop("category_code", None)
        cargo = {"quantity": data.pop("quantity")}
        sizes = {name: data.pop(name) for name in SIZES if name in data}
        if sizes:
            if missing := [name for name in SIZES if name not in sizes]:
                raise serializers.ValidationError(dict.fromkeys(missing, "가로, 세로, 높이를 모두 입력해 주세요."))
            if "volume_m3" in data:
                raise serializers.ValidationError({"volume_m3": "크기와 부피 중 하나만 입력해 주세요."})
            volume = total_volume_m3(**sizes, **cargo)
            if volume > MAX_VOLUME_M3:
                raise serializers.ValidationError({"quantity": "크기와 수량을 확인해 주세요."})
            data["volume_m3"] = volume
            cargo |= {SIZES[name]: value / 100 for name, value in sizes.items()}
        return {**data, "cargo": {**cargo, "category_id": category_id}}


class OrderSerializer(serializers.Serializer):
    """RequestRevision 한 건. 화주의 요청, 기사의 콜, 배차가 함께 쓰는 모양이다."""

    request_id = serializers.CharField()
    revision = serializers.IntegerField()
    status = serializers.CharField(source="request.status")
    dispatch_mode = serializers.CharField()
    origin = serializers.SerializerMethodField(help_text="화주가 주소를 입력했으면 이름, 주소, 좌표가 그 주소의 값이다")
    destination = serializers.SerializerMethodField(help_text="상차지와 같다")
    by_address = serializers.SerializerMethodField(help_text="상차지나 하차지를 주소로 입력했는지")
    required_type = serializers.CharField()
    cargo_category = serializers.CharField(help_text="자세한 품명")
    category_code = serializers.CharField(allow_null=True, help_text="화물 종류 코드. 고르지 않은 요청은 null")
    weight_kg = serializers.IntegerField()
    volume_m3 = serializers.DecimalField(12, 4, allow_null=True)
    preferred_at = serializers.DateTimeField()
    latest_at = serializers.DateTimeField()
    pickup_at = serializers.DateTimeField(source="selected_pickup_at", help_text="지금 적용된 상차 시각")
    delivery_deadline_at = serializers.DateTimeField(allow_null=True)
    load_min = serializers.IntegerField()
    drive_min = serializers.IntegerField()
    unload_min = serializers.IntegerField()
    total_min = serializers.IntegerField(help_text="상차 + 주행 + 하차")
    route_km = serializers.FloatField(allow_null=True)
    fare_krw = serializers.IntegerField()
    fare_per_km = serializers.FloatField(allow_null=True, help_text="운임 ÷ 거리. 소수 첫째 자리까지")
    allow_consolidation = serializers.BooleanField()
    payment_due_on = serializers.DateField(allow_null=True, help_text="지급 예정일. 화주가 정하지 않았으면 null")

    # 배차 전의 기사에게는 동네까지만 보여 준다.
    exact = False

    def _place(self, revision, side):
        place = HubSerializer(getattr(revision, f"{side}_hub")).data
        address = getattr(revision, f"{side}_address")
        if address is None:
            return place
        shown = address if self.exact else places.rough(address) or place["area"] or place["name"]
        digits = Decimal("0.000001" if self.exact else "0.01")
        lat, lon = (str(Decimal(value).quantize(digits)) for value in places.point(revision, side))
        return {**place, "name": shown, "address": shown, "area": places.city(address), "lat": lat, "lon": lon}

    @extend_schema_field(HubSerializer)
    def get_origin(self, revision):
        return self._place(revision, "origin")

    @extend_schema_field(HubSerializer)
    def get_destination(self, revision):
        return self._place(revision, "destination")

    def get_by_address(self, revision) -> bool:
        return bool(revision.origin_address or revision.destination_address)


class AssignedOrderSerializer(OrderSerializer):
    """배차된 기사와 화주가 보는 화물. 주소를 끝까지 보여 준다."""

    exact = True


class ReceiptCodeSerializer(serializers.Serializer):
    status = serializers.CharField(help_text="SENT, EXPIRED, LOCKED")
    expires_at = serializers.DateTimeField()
    remaining_attempts = serializers.IntegerField(help_text="더 틀릴 수 있는 횟수. 0이면 잠김")
    resend_at = serializers.DateTimeField(help_text="이 시각부터 다시 보낼 수 있다")


class ReceiptExceptionSerializer(serializers.Serializer):
    status = serializers.CharField(help_text="PENDING, APPROVED, REJECTED")
    reason = serializers.CharField()
    requested_at = serializers.DateTimeField()
    reject_reason = serializers.CharField(allow_null=True)


class ReceiptSerializer(serializers.Serializer):
    """인수 확인 상태. 인수 번호는 기사와 화주 누구에게도 여기로 보내지 않는다."""

    receiver_name = serializers.CharField(allow_null=True)
    receiver_phone = serializers.CharField(allow_null=True)
    arrived_at = serializers.DateTimeField(allow_null=True, help_text="하차지에 도착한 시각")
    code = ReceiptCodeSerializer(allow_null=True, help_text="보낸 번호가 없으면 null")
    exception = ReceiptExceptionSerializer(allow_null=True, help_text="화주 승인 요청. 사진은 배차의 proofs")
    confirmed_at = serializers.DateTimeField(allow_null=True)
    confirmed_by = serializers.CharField(allow_null=True, help_text="CODE 번호로 확인, SHIPPER 화주가 승인")


class ReceiptCodeInputSerializer(serializers.Serializer):
    code = serializers.RegexField(r"^[0-9]{6}\Z", help_text="받는 사람이 알려 준 숫자 6자리")


class ReceiptAskSerializer(serializers.Serializer):
    reason = serializers.CharField(max_length=200, help_text="번호를 받지 못한 사유")


class DemoMessageSerializer(serializers.Serializer):
    receiver_phone = serializers.CharField(source="to_phone")
    body = serializers.CharField()
    sent_at = serializers.DateTimeField()


class SigningSerializer(serializers.Serializer):
    assignment_id = serializers.CharField()
    contract_status = serializers.CharField(help_text="PENDING_SIGN, SIGNED")
    signed_roles = serializers.ListField(child=serializers.ChoiceField(ROLES), help_text="서명한 쪽")
    expected_unload_at = serializers.DateTimeField(source="reserved_to", help_text="지금 예정된 하차 완료 시각. 혼적으로 계약서의 시각보다 늦어질 수 있다")
    receipt = serializers.SerializerMethodField()

    @extend_schema_field(ReceiptSerializer)
    def get_receipt(self, assignment):
        return ReceiptSerializer(receipts.summary(assignment)).data


class FarePreviewInputSerializer(PlacesSerializer):
    required_type = serializers.ChoiceField(VEHICLE_TYPES)
    weight_kg = serializers.IntegerField(min_value=1, max_value=MAX_INT)
    category_code = serializers.CharField(max_length=50, required=False, allow_null=True, allow_blank=True)
    body_type = serializers.CharField(max_length=32)
    tonnage_class = serializers.CharField(max_length=32)

    def validate(self, data):
        if set(self.initial_data) - self.fields.keys():
            raise serializers.ValidationError("운임 조회에 필요한 항목만 보내 주세요.")
        super().validate(data)
        if not BodyType.objects.filter(pk=data["body_type"], active=True).exists():
            raise serializers.ValidationError({"body_type": "비교할 적재함을 선택해 주세요."})
        if not TonnageClass.objects.filter(pk=data["tonnage_class"], active=True).exists():
            raise serializers.ValidationError({"tonnage_class": "비교할 차량 톤급을 선택해 주세요."})
        if data.get("category_code") and not CargoCategory.objects.filter(pk=data["category_code"], active=True).exists():
            raise serializers.ValidationError({"category_code": "화물 종류를 확인해 주세요."})
        return data


class FareCompareInputSerializer(serializers.Serializer):
    request = RequestCreateSerializer()
    body_type = serializers.CharField(max_length=32)
    tonnage_class = serializers.CharField(max_length=32)
    custom_fare_krw = serializers.IntegerField(min_value=0, max_value=1_000_000_000, required=False)

    def validate(self, data):
        raw = self.initial_data
        allowed = self.fields["request"].fields.keys() - {"submission_id"}
        if set(raw) - self.fields.keys() or set(raw["request"]) - allowed:
            raise serializers.ValidationError("등록 번호나 계산된 값은 비교에 보낼 수 없습니다.")
        if data["request"]["dispatch_mode"] != "AUTO":
            raise serializers.ValidationError("자동 추천만 비교할 수 있습니다.")
        draft = data["request"]
        quote = FarePreviewInputSerializer(data={
            **{key: draft[key] for key in (*PlacesSerializer().fields, "required_type", "weight_kg") if key in draft},
            "category_code": draft["cargo"]["category_id"],
            "body_type": data["body_type"],
            "tonnage_class": data["tonnage_class"],
        })
        quote.is_valid(raise_exception=True)
        return {**data, "quote": quote.validated_data}


class FarePreviewSerializer(serializers.Serializer):
    status = serializers.CharField()
    estimate_krw = serializers.IntegerField(allow_null=True)
    mae_krw = serializers.IntegerField(allow_null=True, help_text="지역을 분리해 검증한 평균 절대 오차(원)")
    sample_count = serializers.IntegerField(help_text="차량별 평균 절대 오차를 산출한 검증 표본 수")
    vehicle_label = serializers.CharField(allow_null=True)
    model_version = serializers.CharField()
    price_month = serializers.CharField()
    message = serializers.CharField()
    route_km = serializers.FloatField(allow_null=True)
    distance_source = serializers.CharField(help_text="DEMO는 시연 구간 거리, KAKAO는 입력한 주소의 도로 거리, PENDING은 경로 확인 대기")


class DriverRankingSerializer(serializers.Serializer):
    source = serializers.ChoiceField(choices=["MODEL", "SCORE", "DISTANCE"])
    model_version = serializers.CharField(allow_null=True)
    score = serializers.FloatField(allow_null=True, help_text="먼저 공개되는 등급의 1순위 추천 지수. 실제 수락률과 구분")
    reasons = serializers.ListField(child=serializers.CharField())
    fallback_reason = serializers.CharField(allow_null=True)


class SlotSerializer(serializers.Serializer):
    ranking = DriverRankingSerializer(required=False)
    pickup_at = serializers.DateTimeField()
    expected_unload_at = serializers.DateTimeField()
    eligible_count = serializers.IntegerField(help_text="받을 수 있는 기사 수")
    reason_codes = serializers.ListField(
        child=serializers.CharField(), help_text="0명일 때 가장 많이 걸린 이유. 동률이면 정해진 순서로 하나"
    )


class FareScenarioSerializer(serializers.Serializer):
    source = serializers.ChoiceField(choices=["CURRENT", "MODEL", "CUSTOM"])
    fare_krw = serializers.IntegerField()
    slots = SlotSerializer(many=True)


class FareCompareSerializer(serializers.Serializer):
    evaluated_at = serializers.DateTimeField()
    fare_preview = FarePreviewSerializer()
    scenarios = FareScenarioSerializer(many=True, help_text="현재·참고·추가 운임 순서로 같은 금액은 한 번만 표시")


class UnregisteredSlotsSerializer(serializers.Serializer):
    evaluated_at = serializers.DateTimeField(help_text="후보를 확인한 시각")
    selected_pickup_at = serializers.DateTimeField(help_text="지금 적용된 상차 시각")
    slots = SlotSerializer(many=True)


class SlotsSerializer(UnregisteredSlotsSerializer):
    request_id = serializers.CharField()
    revision = serializers.IntegerField()


class GradeSerializer(serializers.Serializer):
    grade = serializers.ChoiceField(["A", "B", "C"])
    count = serializers.IntegerField(help_text="이 등급의 기사 수")
    opened = serializers.BooleanField()
    open_at = serializers.DateTimeField(allow_null=True)


class OfferingSerializer(serializers.Serializer):
    expires_at = serializers.DateTimeField(help_text="응답 기한")
    grades = GradeSerializer(many=True)
    pending_count = serializers.IntegerField()
    rejected_count = serializers.IntegerField()


class HoldSerializer(serializers.Serializer):
    checked_at = serializers.DateTimeField()
    available_slot_count = serializers.IntegerField(
        allow_null=True, help_text="기사가 있는 다른 시각의 수. 확인하지 못했으면 null"
    )
    reason_codes = serializers.ListField(child=serializers.CharField(), help_text="지금 시각에 가장 많이 걸린 이유")
    paused_until = serializers.DateTimeField(allow_null=True, help_text="OFF로 일시 보류된 같은 차수 콜의 원래 만료 시각. 없으면 null")


class WaitingSerializer(serializers.Serializer):
    waiting = serializers.BooleanField(help_text="true면 맞는 기사가 생겼을 때 서버가 추천 콜을 보낸다")


class MatchingSerializer(serializers.Serializer):
    expected_revision = serializers.IntegerField(min_value=1, max_value=MAX_INT, help_text="화면에서 보고 있던 차수")
    pickup_at = serializers.DateTimeField(required=False, help_text="새 상차 시각. 빼면 같은 시각으로 다시 찾기")
    submission_id = serializers.CharField(max_length=100, help_text="같은 번호로 다시 보내면 콜을 또 보내지 않는다")


class RequestSettlementSerializer(serializers.Serializer):
    status = serializers.CharField(help_text="PENDING, COMPLETED")
    pending_fare_item_count = serializers.IntegerField(help_text="화주가 승인이나 반려를 해야 할 추가 비용의 수")
    last_payment_status = serializers.CharField(
        allow_null=True, help_text="마지막 결제: REQUESTED, APPROVED, DECLINED. 결제한 적이 없으면 null"
    )


class CargoInputSerializer(serializers.Serializer):
    """재등록할 때 사용한 한 품목의 포장 치수와 수량. 총부피에서 치수를 추정하지 않는다."""

    length_cm = serializers.DecimalField(6, 1, allow_null=True)
    width_cm = serializers.DecimalField(6, 1, allow_null=True)
    height_cm = serializers.DecimalField(6, 1, allow_null=True)
    quantity = serializers.IntegerField()


class RequestSerializer(AssignedOrderSerializer):
    origin_address = serializers.CharField(allow_null=True, help_text="입력한 상차지 주소. 거점을 골랐으면 null")
    destination_address = serializers.CharField(allow_null=True, help_text="입력한 하차지 주소. 거점을 골랐으면 null")
    receiver_name = serializers.CharField(source="request.receiver_name", allow_null=True)
    receiver_phone = serializers.CharField(source="request.receiver_phone", allow_null=True)
    cargo_input = CargoInputSerializer(allow_null=True, help_text="단일 품목의 입력값. 원본을 특정하지 못하면 null")
    assignment = SigningSerializer(allow_null=True, help_text="배차 전이면 null")
    offering = OfferingSerializer(allow_null=True, help_text="기사를 찾는 중(OFFERING)일 때만")
    hold = HoldSerializer(allow_null=True, help_text="보류(ON_HOLD)일 때만")
    waiting = serializers.BooleanField(source="request.wait_for_driver", help_text="기사 기다리기를 켰는지")
    settlement = RequestSettlementSerializer(allow_null=True, help_text="하차를 완료하기 전이면 null. 금액은 정산 조회에서 받는다")


class ReasonSerializer(serializers.Serializer):
    code = serializers.CharField()
    message = serializers.CharField()


class NotEligibleSerializer(ErrorSerializer):
    reasons = ReasonSerializer(many=True)


class FitSerializer(serializers.Serializer):
    depart_at = serializers.DateTimeField(allow_null=True, help_text="상차지로 출발해야 하는 시각")
    expected_unload_at = serializers.DateTimeField(help_text="예상 하차 완료 시각")
    work_ends_at = serializers.DateTimeField()
    remaining_min = serializers.IntegerField(help_text="근무 종료 - 예상 하차 완료. 늦으면 음수")
    deadhead_km = serializers.FloatField(allow_null=True, help_text="상차지까지의 거리")
    capacity_kg = serializers.IntegerField()


class CallSerializer(OrderSerializer):
    can_accept = serializers.BooleanField()
    reasons = ReasonSerializer(many=True)
    fit = FitSerializer(allow_null=True, help_text="이 구간의 운행 정보가 없으면 null")


BAY_SIZES = ("cargo_bay_length_m", "cargo_bay_width_m", "cargo_bay_height_m")
DOOR_SIZES = ("door_width_m", "door_height_m")


def bay_field(name, part="적재함 안쪽", together="세 값"):
    # 상한은 cm나 mm로 잘못 보낸 값을 막는다.
    return serializers.DecimalField(
        8,
        3,
        required=False,
        allow_null=True,
        min_value=Decimal("0.001"),
        max_value=Decimal(30),
        help_text=f"{part}의 {name}(m). {together}을 함께 보낸다",
    )


class VehicleSerializer(serializers.ModelSerializer):
    vehicle_id = serializers.CharField(read_only=True)
    plate_no = serializers.CharField(max_length=20)
    vehicle_type = serializers.ChoiceField(VEHICLE_TYPES)
    capacity_kg = serializers.IntegerField(min_value=1, max_value=MAX_INT)
    capacity_volume_m3 = serializers.DecimalField(
        12,
        4,
        required=False,
        allow_null=True,
        min_value=Decimal("0.0001"),
        help_text="적재 부피. 비어 있으면 부피를 입력한 화물을 받을 수 없다",
    )
    cargo_bay_length_m = bay_field("길이")
    cargo_bay_width_m = bay_field("너비")
    cargo_bay_height_m = bay_field("높이")
    door_width_m = bay_field("너비", "적재함 문", "두 값")
    door_height_m = bay_field("높이", "적재함 문", "두 값")

    class Meta:
        model = Vehicle
        fields = ["vehicle_id", "plate_no", "vehicle_type", "capacity_kg", "capacity_volume_m3", *BAY_SIZES, *DOOR_SIZES]

    def validate(self, data):
        # 고칠 때 보내지 않은 값은 저장된 값으로 본다.
        size = {k: data.get(k, getattr(self.instance, k, None)) for k in (*BAY_SIZES, *DOOR_SIZES)}
        missing = [name for name in BAY_SIZES if size[name] is None]
        if 0 < len(missing) < len(BAY_SIZES):
            raise serializers.ValidationError(dict.fromkeys(missing, "길이, 너비, 높이를 모두 입력해 주세요."))
        missing = [name for name in DOOR_SIZES if size[name] is None]
        if len(missing) == 1:
            raise serializers.ValidationError(dict.fromkeys(missing, "문의 너비와 높이를 모두 입력해 주세요."))
        return data


class CodeSerializer(serializers.Serializer):
    code = serializers.CharField()
    name = serializers.CharField()


class RegionSerializer(CodeSerializer):
    full_name = serializers.CharField(help_text="시·도까지 적은 이름")


class PreferredRegionsSerializer(serializers.Serializer):
    region_codes = serializers.ListField(
        child=serializers.CharField(max_length=5), max_length=300,
        help_text="고른 지역 전체. 보낸 목록으로 바꾸고, 빈 목록이면 모두 지운다",
    )


class VehicleCodesSerializer(serializers.Serializer):
    body_types = CodeSerializer(many=True, help_text="적재함 형태. 화면에 보여 줄 순서")
    tonnage_classes = CodeSerializer(many=True, help_text="톤급. 작은 차부터")


class DriverVehicleSerializer(VehicleSerializer):
    """기사가 직접 등록하고 고치는 차량. 일정에 함께 보내는 차량과 달리 형태와 톤급이 필수다."""

    # 응답의 null은 일정에서 바로 등록한 차량이다. 입력에서는 null을 받지 않는다.
    body_type = serializers.CharField(source="body_type_id", allow_null=True, help_text="적재함 형태 코드. 고르지 않은 차량은 null")
    tonnage_class = serializers.CharField(
        source="tonnage_class_id", allow_null=True, help_text="톤급 코드. 고르지 않은 차량은 null"
    )

    class Meta(VehicleSerializer.Meta):
        fields = [*VehicleSerializer.Meta.fields, "body_type", "tonnage_class"]

    def _code(self, model, name, code, message):
        if code is None:
            raise serializers.ValidationError("목록에서 골라 주세요.")
        # 숨긴 코드도 이미 저장된 차량을 고칠 때는 그대로 둘 수 있다.
        if code != getattr(self.instance, name, None) and not model.objects.filter(pk=code, active=True).exists():
            raise serializers.ValidationError(message)
        return code

    def validate_body_type(self, code):
        return self._code(BodyType, "body_type_id", code, "목록에 없는 적재함 형태입니다.")

    def validate_tonnage_class(self, code):
        return self._code(TonnageClass, "tonnage_class_id", code, "목록에 없는 톤급입니다.")


class AvailabilitySerializer(serializers.ModelSerializer):
    availability_id = serializers.CharField(read_only=True)
    vehicle = VehicleSerializer()
    origin_hub_id = serializers.CharField()
    destination_hub_id = serializers.CharField()
    deadhead_km = serializers.DecimalField(10, 3, min_value=Decimal(0), help_text="상차지까지의 거리(시연 값)")
    approach_min = serializers.IntegerField(min_value=0, max_value=1440, help_text="상차지까지의 이동 시간(시연 값)")
    prefers_destination = serializers.BooleanField(required=False, allow_null=True)

    class Meta:
        model = Availability
        fields = [
            "availability_id",
            "vehicle",
            "origin_hub_id",
            "destination_hub_id",
            "available_from",
            "available_to",
            "deadhead_km",
            "approach_min",
            "prefers_destination",
        ]

    def validate(self, data):
        start, end = (data.get(k, getattr(self.instance, k, None)) for k in ("available_from", "available_to"))
        if start >= end:
            raise serializers.ValidationError({"available_to": "근무 시작보다 늦어야 합니다."})
        return data


class AvailabilityCreateSerializer(AvailabilitySerializer):
    vehicle = VehicleSerializer(required=False, help_text="새 차량. vehicle_id와 둘 중 하나만 보낸다")
    vehicle_id = serializers.CharField(required=False, help_text="이미 등록한 내 차량")
    submission_id = serializers.CharField(
        max_length=100, required=False, help_text="화면이 만든 번호. 같은 번호로 다시 보내면 처음 등록한 일정을 돌려준다"
    )

    class Meta(AvailabilitySerializer.Meta):
        fields = [*AvailabilitySerializer.Meta.fields, "vehicle_id", "submission_id"]

    def validate(self, data):
        if ("vehicle" in data) == ("vehicle_id" in data):
            raise serializers.ValidationError({"vehicle": "새 차량과 등록한 차량 중 하나만 보내 주세요."})
        return super().validate(data)


class AvailabilityUpdateSerializer(AvailabilitySerializer):
    """바꿀 값만 보낸다. 추천 이력이 일정과 차량을 함께 가리키므로 차량은 바꾸지 않는다."""

    vehicle = None

    class Meta(AvailabilitySerializer.Meta):
        fields = [f for f in AvailabilitySerializer.Meta.fields if f != "vehicle"]

    def validate(self, data):
        if sent := {"vehicle", "vehicle_id"} & set(self.initial_data):
            message = "차량은 바꿀 수 없습니다. 일정을 지우고 새로 등록해 주세요."
            raise serializers.ValidationError(dict.fromkeys(sent, message))
        return super().validate(data)


class AddOnSegmentSerializer(serializers.Serializer):
    from_hub = serializers.CharField()
    to_hub = serializers.CharField()
    before_weight_kg = serializers.IntegerField(help_text="지금 실을 무게")
    after_weight_kg = serializers.IntegerField(help_text="이 화물까지 실은 무게")


class OperatingCostsSerializer(serializers.Serializer):
    fuel_krw = serializers.IntegerField()
    toll_krw = serializers.IntegerField()
    other_krw = serializers.IntegerField()


class AddOnSerializer(serializers.Serializer):
    operating_costs = OperatingCostsSerializer(allow_null=True, help_text="예상 운행 비용의 구성. 다시 차감하지 않는다")
    cost_source = serializers.CharField()
    cost_calculated_at = serializers.DateTimeField(allow_null=True)
    empty_delta_min = serializers.IntegerField(allow_null=True, help_text="제안 후 공차 주행 분 − 기존 공차 주행 분")
    trip_id = serializers.CharField()
    additional_profit_krw = serializers.IntegerField(help_text="추가 순수익 = 운임 - 예상 운행 비용")
    additional_cost_krw = serializers.IntegerField(help_text="예상 운행 비용. 화주가 승인하는 추가 비용과 다르다")
    detour_min = serializers.IntegerField(help_text="운행이 끝나는 시각이 늦어지는 시간")
    delivery_slack_min = serializers.IntegerField(help_text="함께 실은 뒤 기존 화물의 배송 마감까지 남는 가장 짧은 시간")
    load_at = serializers.DateTimeField(help_text="이 화물의 예상 상차 시작 시각")
    trip_ends_at = serializers.DateTimeField(help_text="함께 실었을 때 운행이 끝나는 시각")
    segments = AddOnSegmentSerializer(many=True, help_text="구간별 실은 무게. 방문 순서")


class AddOnSearchSerializer(serializers.Serializer):
    submission_id = serializers.CharField(
        max_length=100, required=False, help_text="화면이 만든 번호. 같은 번호로 다시 보내면 다시 찾지 않는다. 처음에 검사할 요청이 없었으면 다시 찾는다"
    )


class AddOnResultSerializer(serializers.Serializer):
    trip_id = serializers.CharField()
    offer_count = serializers.IntegerField(help_text="지금 받을 수 있는 혼적 제안 수. 내용은 GET /offers/?trip_id=로 본다")


class OfferSerializer(serializers.Serializer):
    """추천 콜. 요청의 공통 모양에 제안 정보와 fit을 더한다. 점수, 등급, 추천 이유, 공개 시각은 보내지 않는다."""

    offer_id = serializers.CharField()
    response = serializers.CharField(help_text="PENDING, EXPIRED, CANCELLED")
    cancel_reason = serializers.CharField(allow_null=True, help_text="CANCELLED일 때의 이유. 예: TAKEN")
    expires_at = serializers.DateTimeField(help_text="응답 기한")
    fit = FitSerializer()
    add_on = AddOnSerializer(required=False, help_text="혼적 제안에만 있다")

    def to_representation(self, offer):
        return {**OrderSerializer(offer.order).data, **super().to_representation(offer)}


class OfferCardSerializer(OrderSerializer, OfferSerializer):
    """문서용. 실제 응답은 OfferSerializer가 만든다."""


class RespondSerializer(serializers.Serializer):
    response = serializers.ChoiceField(["ACCEPTED", "REJECTED"])


class RejectedSerializer(serializers.Serializer):
    offer_id = serializers.CharField()
    response = serializers.CharField()


class DriverUpdateSerializer(serializers.Serializer):
    """바꿀 값만 보낸다."""

    accepting_calls = serializers.BooleanField(required=False)
    display_name = serializers.CharField(max_length=50, required=False)
    contact_phone = serializers.CharField(max_length=20, required=False, allow_null=True, help_text="null이면 지운다")

    def validate(self, data):
        if not data:
            raise serializers.ValidationError("바꿀 값을 보내 주세요.")
        return data


class ProofSerializer(serializers.Serializer):
    proof_id = serializers.CharField()
    url = serializers.SerializerMethodField(help_text="로그인 토큰을 붙여 요청해야 사진이 온다")
    registered_at = serializers.DateTimeField()

    def get_url(self, proof) -> str:
        return f"/api/assignments/{proof.assignment_id}/proofs/{proof.proof_id}/"


class ProofUploadSerializer(serializers.Serializer):
    image = serializers.FileField(help_text="JPG 또는 PNG, 10MB까지")
    submission_id = serializers.CharField(
        max_length=100, required=False, help_text="같은 번호로 다시 보내면 처음 올린 사진을 돌려준다"
    )


class AssignmentSerializer(SigningSerializer):
    trip_id = serializers.CharField()
    request_id = serializers.CharField()
    status = serializers.CharField(source="request.status")
    driver_name = serializers.CharField(source="driver.display_name")
    plate_no = serializers.CharField(source="vehicle.plate_no", allow_null=True)
    assigned_at = serializers.DateTimeField()
    loaded_at = serializers.DateTimeField(allow_null=True, help_text="상차를 완료한 시각")
    in_transit_at = serializers.DateTimeField(allow_null=True, help_text="운송을 시작한 시각")
    completed_at = serializers.DateTimeField(allow_null=True, help_text="하차를 완료한 시각")
    depart_at = serializers.DateTimeField(source="reserved_from", help_text="상차지로 출발해야 하는 시각")
    is_next = serializers.BooleanField(
        default=True, help_text="같은 운행에서 지금 처리할 화물인지. 순서가 아니면 상태를 바꿀 수 없다. 화주에게는 늘 true"
    )
    proofs = serializers.SerializerMethodField()
    request = AssignedOrderSerializer(source="revision")

    @extend_schema_field(ProofSerializer(many=True))
    def get_proofs(self, assignment):
        rows = sorted(assignment.proofs.all(), key=lambda p: (p.registered_at, p.proof_id))
        return ProofSerializer(rows, many=True).data


def point(data):
    """DB의 numeric(9,6)에 맞춘 위도와 경도. 브라우저는 더 긴 소수를 보낸다."""
    if not all(math.isfinite(data[name]) for name in ("lat", "lon")):
        raise serializers.ValidationError("위도와 경도를 확인해 주세요.")
    return {name: round(Decimal(str(data[name])), 6) for name in ("lat", "lon")}


class StatusSerializer(serializers.Serializer):
    status = serializers.ChoiceField(["LOADED", "IN_TRANSIT", "COMPLETED"])
    lat = serializers.FloatField(min_value=-90, max_value=90, required=False, help_text="상차 완료를 누른 곳. LOADED에만")
    lon = serializers.FloatField(min_value=-180, max_value=180, required=False)

    def validate(self, data):
        if "lat" not in data and "lon" not in data:
            return data
        if data["status"] != "LOADED" or not {"lat", "lon"} <= data.keys():
            raise serializers.ValidationError("위치는 상차 완료에만, 위도와 경도를 함께 보내 주세요.")
        return data | point(data)


class PositionSerializer(serializers.Serializer):
    lat = serializers.FloatField()
    lon = serializers.FloatField()
    recorded_at = serializers.DateTimeField(source="occurred_at", help_text="서버가 위치를 받은 시각")
    simulated = serializers.SerializerMethodField(help_text="실제 GPS가 아니라 시연 주행으로 만든 위치")

    def get_simulated(self, event) -> bool:
        return event.note is not None


class TrackingSerializer(serializers.Serializer):
    status = serializers.CharField()
    path = serializers.ListField(
        child=serializers.ListField(child=serializers.FloatField(), min_length=2, max_length=2),
        help_text="상차지에서 하차지까지 도로 경로 [[위도, 경도], …]. 경로를 모르면 빈 배열",
    )
    position = PositionSerializer(allow_null=True, help_text="기사의 마지막 위치. 운송 중(IN_TRANSIT)이 아니면 null")
    sharing = serializers.BooleanField(help_text="기사가 위치 제공에 동의했는지. false면 위치가 오지 않는다")
    loading_gap_km = serializers.FloatField(
        allow_null=True, help_text="상차 완료를 누른 곳에서 상차지까지의 직선거리. 모르거나 하차를 마쳤으면 null"
    )


class LocationAgreeSerializer(serializers.Serializer):
    version = serializers.CharField(help_text="화면에 보여 준 동의 문구의 버전")


class LocationConsentSerializer(serializers.Serializer):
    version = serializers.CharField(help_text="지금 동의받는 문구의 버전")
    agreed_at = serializers.DateTimeField(allow_null=True, help_text="동의한 시각. 동의하지 않았으면 null")


class LocationSerializer(serializers.Serializer):
    lat = serializers.FloatField(min_value=-90, max_value=90)
    lon = serializers.FloatField(min_value=-180, max_value=180)
    simulated = serializers.BooleanField(default=False, help_text="시연 주행으로 만든 위치. 시연 서버에서만 받는다")

    def validate_simulated(self, value):
        if value and settings.DATA_MODE != "DEMO":
            raise serializers.ValidationError("시연 서버에서만 쓸 수 있습니다.")
        return value

    def validate(self, data):
        return data | point(data)


class SignatureSerializer(serializers.Serializer):
    role = serializers.ChoiceField(ROLES, source="signer_role")
    signed_at = serializers.DateTimeField()


class PartySerializer(serializers.Serializer):
    name = serializers.CharField(allow_null=True)
    phone = serializers.CharField(allow_null=True)


class ContractShipperSerializer(PartySerializer):
    contact_name = serializers.CharField(allow_null=True)


class ContractVehicleSerializer(serializers.Serializer):
    plate_no = serializers.CharField(allow_null=True)
    vehicle_type = serializers.ChoiceField(VEHICLE_TYPES)
    body_type = serializers.CharField(allow_null=True, help_text="적재함 형태의 이름. 예: 윙바디")
    tonnage_class = serializers.CharField(required=False, allow_null=True, help_text="톤급의 이름. 예: 3.5톤")
    capacity_kg = serializers.IntegerField()


class ContractCargoSerializer(serializers.Serializer):
    category = serializers.CharField(allow_null=True, help_text="품명")
    category_name = serializers.CharField(required=False, allow_null=True, help_text="화물 종류의 이름")
    quantity = serializers.IntegerField(allow_null=True)
    weight_kg = serializers.IntegerField()
    volume_m3 = serializers.FloatField(allow_null=True)
    length_m = serializers.FloatField(allow_null=True)
    width_m = serializers.FloatField(allow_null=True)
    height_m = serializers.FloatField(allow_null=True)


class ContractPlaceSerializer(serializers.Serializer):
    name = serializers.CharField()
    address = serializers.CharField()


class ContractTermsSerializer(serializers.Serializer):
    """계약 조건의 형식. SQL의 contract_terms()가 만든 값을 그대로 보내므로 API 문서에만 쓴다.

    필수가 아닌 값은 0017 전에 만든 계약서에 없다.
    """

    request_id = serializers.CharField()
    request_revision = serializers.IntegerField()
    shipper = ContractShipperSerializer()
    loading_requester = PartySerializer(help_text="화물적재요청자. 따로 적지 않았으면 화주")
    driver = PartySerializer()
    vehicle = ContractVehicleSerializer()
    cargo = ContractCargoSerializer(many=True)
    origin = ContractPlaceSerializer()
    destination = ContractPlaceSerializer()
    pickup_at = serializers.DateTimeField()
    pickup_latest_at = serializers.DateTimeField()
    expected_dropoff_at = serializers.DateTimeField()
    delivery_deadline_at = serializers.DateTimeField(allow_null=True)
    allow_consolidation = serializers.BooleanField()
    fare_krw = serializers.IntegerField()
    extra_cost_rule = serializers.CharField()
    receiver_name = serializers.CharField(
        required=False, allow_null=True, help_text="수락할 때 등록되어 있던 받는 사람. 0026 전에 만든 계약서에는 없다"
    )


@extend_schema_field(ContractTermsSerializer)
class ContractTermsField(serializers.JSONField):
    pass


class ContractSerializer(serializers.Serializer):
    contract_id = serializers.CharField()
    version = serializers.IntegerField()
    status = serializers.CharField(help_text="PENDING_SIGN, SIGNED")
    contract_fare_krw = serializers.IntegerField()
    content_sha256 = serializers.CharField(help_text="서명할 때 그대로 보낸다")
    payment_due_on = serializers.DateField(allow_null=True, help_text="지급 예정일. 정하지 않았으면 null")
    created_at = serializers.DateTimeField(help_text="계약서를 만든 시각")
    signed_roles = serializers.SerializerMethodField()
    signatures = serializers.SerializerMethodField(help_text="서명한 쪽과 시각. 서명한 순서")
    terms = ContractTermsField(help_text="수락 시점의 조건 사본")

    def get_signed_roles(self, contract) -> list[str]:
        return sorted(contract.signatures.values_list("signer_role", flat=True))

    @extend_schema_field(SignatureSerializer(many=True))
    def get_signatures(self, contract):
        return SignatureSerializer(contract.signatures.order_by("signed_at", "signer_role"), many=True).data


class SignSerializer(serializers.Serializer):
    content_sha256 = serializers.CharField()


class FareItemSerializer(serializers.Serializer):
    fare_item_id = serializers.CharField()
    item_type = serializers.CharField()
    amount_krw = serializers.IntegerField()
    reason = serializers.CharField()
    status = serializers.CharField(help_text="PENDING, APPROVED, REJECTED")
    reject_reason = serializers.CharField(allow_null=True)


class FareItemCreateSerializer(serializers.Serializer):
    item_type = serializers.CharField(max_length=50, help_text="항목 이름. 예: 대기료")
    amount_krw = serializers.IntegerField(min_value=1, max_value=MAX_INT)
    reason = serializers.CharField(max_length=500)
    submission_id = serializers.CharField(
        max_length=100, required=False, help_text="화면이 만든 번호. 같은 번호로 다시 보내면 처음 올린 비용을 돌려준다"
    )


class FareItemDecideSerializer(serializers.Serializer):
    status = serializers.ChoiceField(["APPROVED", "REJECTED"])
    reject_reason = serializers.CharField(max_length=500, required=False, help_text="반려할 때만 보내며 필수")

    def validate(self, data):
        rejected = data["status"] == "REJECTED"
        if rejected and "reject_reason" not in data:
            raise serializers.ValidationError({"reject_reason": "반려 사유를 입력해 주세요."})
        if not rejected and "reject_reason" in data:
            raise serializers.ValidationError({"reject_reason": "승인할 때는 보내지 않습니다."})
        return data


class PaymentSerializer(serializers.Serializer):
    payment_id = serializers.CharField()
    payment_key = serializers.CharField(help_text="REQUESTED이면 이 번호로 다시 보내 결과를 확인한다")
    status = serializers.CharField(help_text="REQUESTED(결과 확인 중), APPROVED, DECLINED")
    card = serializers.CharField(source="method", help_text="고른 시험 카드")
    total_krw = serializers.IntegerField()
    mock_transaction_id = serializers.CharField(source="transaction_id", allow_null=True)
    failure_reason = serializers.CharField(allow_null=True)
    requested_at = serializers.DateTimeField()
    responded_at = serializers.DateTimeField(allow_null=True)


class ShipperBillSerializer(serializers.Serializer):
    fee_rate = serializers.FloatField(help_text="0.05는 5%")
    fee_krw = serializers.IntegerField()
    total_krw = serializers.IntegerField(help_text="화주 결제액 = 정산액 + 수수료")
    payments = PaymentSerializer(many=True, help_text="시도한 순서")


class SettlementSerializer(serializers.Serializer):
    status = serializers.CharField(allow_null=True, help_text="PENDING, COMPLETED. 하차 전이면 null이고 금액은 예정액")
    contract_fare_krw = serializers.IntegerField()
    approved_extra_krw = serializers.IntegerField()
    settlement_krw = serializers.IntegerField(help_text="기사 정산액 = 계약 운임 + 승인된 추가 비용")
    settled_at = serializers.DateTimeField(allow_null=True)
    fare_items = FareItemSerializer(many=True)
    shipper = ShipperBillSerializer(allow_null=True, help_text="기사에게는 null")


class PaymentCreateSerializer(serializers.Serializer):
    payment_key = serializers.CharField(max_length=100, help_text="화면이 만든 결제 번호. 거절된 뒤에는 새 번호를 쓴다")
    total_krw = serializers.IntegerField(min_value=0, help_text="화면에 보이던 화주 결제액")
    card = serializers.ChoiceField(CARDS, help_text="시험 카드")
