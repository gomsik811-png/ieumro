import hashlib
from contextlib import contextmanager

from django.conf import settings
from django.contrib.auth.models import User
from django.db import IntegrityError, connection, transaction
from django.db.models import F, OuterRef, Prefetch, Subquery
from django.http import FileResponse
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, OpenApiResponse, PolymorphicProxySerializer, extend_schema
from rest_framework.exceptions import ValidationError
from rest_framework.negotiation import DefaultContentNegotiation
from rest_framework.parsers import MultiPartParser
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView
from rest_framework_simplejwt.exceptions import TokenError
from rest_framework_simplejwt.tokens import RefreshToken

from . import add_ons, eligibility, fare_items, offers, payments, places, proofs, receipts, recommend, services, trip_progress
from . import model_fares
from . import serializers as s
from .errors import Conflict
from .lanes import LANES, PATHS
from .models import (
    Assignment,
    Availability,
    BodyType,
    CargoCategory,
    CargoItem,
    Contract,
    DeliveryProof,
    DemoMessage,
    Driver,
    DriverPreferredRegion,
    DriverVehicle,
    Hub,
    Region,
    Request,
    RequestRevision,
    Shipper,
    TonnageClass,
    TransportEvent,
    Vehicle,
)
from .permissions import IsDriver, IsMember, IsShipper, account_id, member


USERNAME_TAKEN = {"code": "USERNAME_TAKEN", "message": "이미 사용 중인 아이디입니다."}


def errors(codes):
    """API 문서에 적을 오류. 여러 API에서 나는 오류(401, RETRY 등)는 설정의 DESCRIPTION에 한 번만 적는다."""
    return {status: OpenApiResponse(s.ErrorSerializer, text) for status, text in codes.items()}


def parse(serializer_class, request, data=None):
    serializer = serializer_class(data=request.data if data is None else data)
    serializer.is_valid(raise_exception=True)
    return serializer.validated_data


def me_data(user):
    role, person = member(user)
    data = {"username": user.username, "role": role, "display_name": person and person.display_name}
    if role == "DRIVER":
        with connection.cursor() as cursor:
            cursor.execute("SELECT status FROM v_driver_status WHERE driver_id=%s", [person.driver_id])
            data.update(
                contact_phone=person.contact_phone,
                approval_status=person.approval_status,
                accepting_calls=person.accepting_calls,
                driver_status=cursor.fetchone()[0],
            )
    return data


def with_signing(rows):
    """배차마다 지금 유효한 계약의 상태와 서명한 쪽을 붙인다."""
    current = Contract.objects.exclude(status="SUPERSEDED").prefetch_related("signatures")
    return rows.select_related("request", "delivery_confirmation").prefetch_related(
        Prefetch("contracts", current, to_attr="current_contracts"), "delivery_codes", "delivery_approvals"
    )


def add_signing(assignment):
    contract = assignment.current_contracts[0]
    assignment.contract_status = contract.status
    assignment.signed_roles = sorted(x.signer_role for x in contract.signatures.all())
    return assignment


def _cargo_inputs(rows):
    """화주가 보고 있는 요청 차수만 복원한다. 다품목을 임의의 한 품목으로 축약하지 않는다."""
    result = {}
    items = CargoItem.objects.filter(
        request_id__in=[row.request_id for row in rows], revision=F("request__current_revision"),
    ).values_list("request_id", "revision", "quantity", *s.SIZES.values())
    for request_id, revision, quantity, *sizes in items:
        key = request_id, revision
        if key in result or (any(x is None for x in sizes) and not all(x is None for x in sizes)):
            result[key] = None
            continue
        result[key] = {"quantity": quantity, **{
            field: None if value is None else value * 100
            for field, value in zip(s.SIZES, sizes, strict=True)
        }}
    return result


def request_data(request, request_id=None):
    """화주의 요청들. 배차된 요청에는 배차 번호와 서명 상태를 붙인다."""
    rows = (
        RequestRevision.objects.with_order()
        .filter(request__shipper=request.member, revision=F("request__current_revision"))
        .order_by("-request__created_at", "-request_id")
    )
    if request_id is not None:
        rows = rows.filter(request_id=request_id)
    rows = list(rows)
    found = with_signing(Assignment.objects.filter(request_id__in=[r.request_id for r in rows]))
    assignments = {a.request_id: add_signing(a) for a in found}
    offering = offers.offering_summary([r for r in rows if r.request.status == "OFFERING"])
    settlements = payments.request_summary(list(assignments))
    inputs = _cargo_inputs(rows)
    for row in rows:
        row.cargo_input = inputs.get((row.request_id, row.revision))
        row.assignment = assignments.get(row.request_id)
        row.settlement = settlements.get(row.request_id)
        row.offering = offering.get(row.request_id)
        held = row.request.status == "ON_HOLD"
        # 목록은 자주 다시 조회하므로 잠시 전의 결과를 쓴다. 상세는 늘 새로 확인한다.
        row.hold = offers.hold_summary(row, request.member, fresh=request_id is not None) if held else None
    return s.RequestSerializer(rows, many=True).data


def refresh_if_due(request, request_id):
    """정리 작업이 늦어도 화주가 보고 있는 요청은 만료되는 즉시 보류로 바뀌게 한다."""
    row = Request.objects.filter(pk=request_id, shipper=request.member, status__in=["OFFERING", "ON_HOLD"]).first()
    if row is not None and offers.due_for_refresh(row):
        offers.refresh(request_id)


def one_request(request, request_id):
    rows = request_data(request, request_id)
    if not rows:
        raise Conflict("REQUEST_NOT_FOUND", "요청을 찾을 수 없습니다.", status=404)
    return rows[0]


def check_hubs(data):
    ids = {data["origin_hub_id"], data["destination_hub_id"]}
    if len(ids) < 2 or Hub.objects.filter(hub_id__in=ids).count() < 2:
        raise Conflict("INVALID_HUB", "상차지와 하차지를 확인해 주세요.", status=400)


def check_places(data, *, served=True):
    """주소를 가까운 거점에 연결하고 도로 경로를 구한다. 거리를 정해 둔 시연 구간이면 경로는 None이다.

    served가 False면 연결할 거점이 없어도 거리는 구한다. 운임은 어디든 확인할 수 있다.
    """
    if not places.has_address(data):
        check_hubs(data)
        return places.route_of(data)
    places.fill_hubs(data)
    if served and (error := places.problem(data)):
        raise error
    return places.route_of(data)


class SignupView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []

    @extend_schema(
        tags=["회원"],
        summary="가입",
        request=s.SignupSerializer,
        responses={
            201: s.MeSerializer,
            **errors({400: "INVALID_INPUT", 409: "USERNAME_TAKEN"}),
        },
    )
    def post(self, request):
        data = parse(s.SignupSerializer, request)
        try:
            with transaction.atomic():
                user = User.objects.create_user(data["username"], password=data["password"])
                common = {
                    "display_name": data["display_name"],
                    "contact_phone": data.get("phone"),
                    "account_id": account_id(user),
                }
                if data["role"] == "SHIPPER":
                    Shipper.objects.create(shipper_id=services.new_id("shipper"), **common)
                else:
                    # 승인 절차를 정하지 않아 시연에서만 바로 승인한다.
                    demo = settings.DATA_MODE == "DEMO"
                    Driver.objects.create(
                        driver_id=services.new_id("driver"),
                        approval_status="APPROVED" if demo else "PENDING",
                        data_mode=settings.DATA_MODE,
                        **common,
                    )
        except IntegrityError as exc:
            if User.objects.filter(username=data["username"]).exists():
                raise Conflict(**USERNAME_TAKEN) from exc
            raise
        return Response(me_data(user), status=201)


class UsernameCheckView(APIView):
    """버튼으로 미리 확인할 때만 쓴다. 확인한 뒤에도 다른 사람이 먼저 가입할 수 있어 가입 때 다시 검사한다."""

    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "username_check"

    @extend_schema(
        tags=["회원"],
        summary="아이디 중복 확인",
        parameters=[s.UsernameSerializer],
        responses={
            200: s.UsernameCheckSerializer,
            **errors({400: "INVALID_INPUT", 429: "THROTTLED"}),
        },
    )
    def get(self, request):
        username = parse(s.UsernameSerializer, request, request.query_params)["username"]
        if User.objects.filter(username=username).exists():
            return Response({"available": False, **USERNAME_TAKEN})
        return Response({"available": True})


class LogoutView(APIView):
    @extend_schema(
        tags=["회원"],
        summary="로그아웃",
        request=s.LogoutSerializer,
        responses={
            204: None,
            **errors({400: "INVALID_INPUT, INVALID_TOKEN: 만료됐거나 내 것이 아닌 토큰"}),
        },
    )
    def post(self, request):
        try:
            token = RefreshToken(parse(s.LogoutSerializer, request)["refresh"])
        except TokenError as exc:
            raise Conflict("INVALID_TOKEN", "이미 만료되었거나 잘못된 토큰입니다.", status=400) from exc
        if str(token.get("user_id")) != account_id(request.user):
            raise Conflict("INVALID_TOKEN", "이미 만료되었거나 잘못된 토큰입니다.", status=400)
        token.blacklist()
        return Response(status=204)


class MeView(APIView):
    permission_classes = [IsMember]

    @extend_schema(tags=["회원"], summary="내 정보", responses=s.MeSerializer)
    def get(self, request):
        return Response(me_data(request.user))


class HubListView(APIView):
    @extend_schema(tags=["거점"], summary="거점 목록", responses=s.HubSerializer(many=True))
    def get(self, request):
        return Response(s.HubSerializer(Hub.objects.order_by("hub_id"), many=True).data)


class HubPathView(APIView):
    @extend_schema(
        tags=["거점"],
        summary="두 거점 사이의 도로 경로",
        description="수락하기 전에 지도에 그릴 경로입니다. 콜 목록은 자주 다시 조회하므로 경로를 따로 받습니다.",
        parameters=[s.HubPathQuerySerializer],
        responses=s.HubPathSerializer,
    )
    def get(self, request):
        query = s.HubPathQuerySerializer(data=request.query_params)
        query.is_valid(raise_exception=True)
        lane = (query.validated_data["origin_hub_id"], query.validated_data["destination_hub_id"])
        path = PATHS.get(lane)
        if path is None:
            hubs = Hub.objects.in_bulk(lane)
            path = places.path_between(*((hubs[key].lat, hubs[key].lon) for key in lane)) if len(hubs) == 2 else []
        return Response(s.HubPathSerializer({"path": path}).data)


class RoutePreviewView(APIView):
    permission_classes = [IsShipper]

    @extend_schema(
        tags=["거점"],
        summary="고른 거점이나 입력한 주소 사이의 거리와 연결할 거점",
        description=(
            "화물을 등록하기 전에 확인합니다. 가까운 거점이 없어도 거리는 알려 주고, 등록할 수 없는 이유를 problem에 적습니다."
        ),
        request=s.PlacesSerializer,
        responses={
            200: s.RoutePreviewSerializer,
            **errors({
                400: "INVALID_INPUT, INVALID_HUB, LANE_NOT_SUPPORTED, ROUTE_NOT_FOUND",
                503: "ROUTE_UNAVAILABLE",
            }),
        },
    )
    def post(self, request):
        data = parse(s.PlacesSerializer, request)
        route = check_places(data, served=False)
        lane = route or LANES.get((data["origin_hub_id"], data["destination_hub_id"]))
        if lane is None:
            raise Conflict("LANE_NOT_SUPPORTED", "아직 거리와 주행 시간이 등록되지 않은 구간입니다.", status=400)
        hubs = Hub.objects.in_bulk([data[f"{side}_hub_id"] for side in places.SIDES if data[f"{side}_hub_id"]])
        problem = places.problem(data)
        body = {"route_km": lane[0], "drive_min": lane[1], "toll_krw": route and route.toll_krw,
                "problem": problem and problem.payload["message"]}
        for side in places.SIDES:
            address, hub = data.get(f"{side}_address"), hubs.get(data[f"{side}_hub_id"])
            body[f"{side}_hub"] = hub
            body[f"{side}_area"] = places.city(address) if address else hub.area or hub.name
        return Response(s.RoutePreviewSerializer(body).data)


class CargoCategoryListView(APIView):
    @extend_schema(tags=["화물 종류"], summary="화물 종류 목록", responses=s.CargoCategorySerializer(many=True))
    def get(self, request):
        rows = CargoCategory.objects.filter(active=True).order_by("sort_order", "code")
        return Response(s.CargoCategorySerializer(rows, many=True).data)


class RequestListView(APIView):
    permission_classes = [IsShipper]

    @extend_schema(tags=["화주"], summary="내 요청 목록", responses=s.RequestSerializer(many=True))
    def get(self, request):
        return Response(request_data(request))

    @extend_schema(
        tags=["화주"],
        summary="화물 등록",
        description=(
            "같은 submission_id로 다시 보내면 200과 처음 등록한 요청을 돌려줍니다. "
            "자동 추천(AUTO)이면 기사 찾기까지 한 번에 처리합니다."
        ),
        request=s.RequestCreateSerializer,
        responses={
            201: s.RequestSerializer,
            200: s.RequestSerializer,
            **errors({400: "INVALID_INPUT, INVALID_HUB, LANE_NOT_SUPPORTED, TOO_MANY_SLOTS", 409: "SUBMISSION_CONFLICT"}),
        },
    )
    def post(self, request):
        row, created = services.registered_before(request.member, request.data), False
        if row is None:
            data = parse(s.RequestCreateSerializer, request)
            row, created = services.create_request(request.member, data, check_places(data))
        # 등록만 되고 기사 찾기가 끊긴 요청은 다시 보냈을 때 이어서 찾는다.
        if row.status == "OPEN" and services.current_revision(row).dispatch_mode == "AUTO":
            offers.find_after_signup(row, request.member)
        return Response(one_request(request, row.request_id), status=201 if created else 200)


class RequestDetailView(APIView):
    permission_classes = [IsShipper]

    @extend_schema(
        tags=["화주"],
        summary="요청 상세",
        responses={
            200: s.RequestSerializer,
            **errors({404: "REQUEST_NOT_FOUND", 503: "LOOKUP_UNAVAILABLE: 기사를 찾는 중이거나 보류인 요청에서만"}),
        },
    )
    def get(self, request, request_id):
        refresh_if_due(request, request_id)
        return Response(one_request(request, request_id))


class RequestCancelView(APIView):
    permission_classes = [IsShipper]

    @extend_schema(
        tags=["화주"],
        summary="확정 전 취소",
        request=None,
        responses={
            200: s.RequestSerializer,
            **errors({404: "REQUEST_NOT_FOUND", 409: "REQUEST_LOCKED"}),
        },
    )
    def post(self, request, request_id):
        services.cancel_request(request_id, request.member)
        return Response(one_request(request, request_id))


class RequestSlotsView(APIView):
    permission_classes = [IsShipper]

    @extend_schema(
        tags=["화주"],
        summary="시각별 후보 수",
        description=(
            "희망 시각부터 허용 시각까지 30분 간격으로 받을 수 있는 기사 수를 비교합니다. "
            "조회만 하며 상차 시각과 차수를 바꾸지 않습니다. 확인하지 못하면 0명이 아니라 503이 옵니다."
        ),
        responses={
            200: s.SlotsSerializer,
            **errors({
                400: "TOO_MANY_SLOTS",
                404: "REQUEST_NOT_FOUND",
                409: "NOT_AUTO, STALE_REQUEST",
                503: "LOOKUP_UNAVAILABLE",
            }),
        },
    )
    def get(self, request, request_id):
        return Response(s.SlotsSerializer(recommend.preview_slots(request_id, request.member)).data)


class RequestMatchingView(APIView):
    permission_classes = [IsShipper]

    @extend_schema(
        tags=["화주"],
        summary="기사 찾기와 재매칭",
        description=(
            "pickup_at을 보내면 상차 시각을 바꾸고 차수를 올린 뒤 찾습니다. 요청 번호는 그대로입니다. "
            "pickup_at이 없으면 같은 시각으로 다시 찾습니다. 후보가 없으면 ON_HOLD가 됩니다. "
            "503이면 시각과 이전 콜이 모두 그대로입니다."
        ),
        request=s.MatchingSerializer,
        responses={
            200: s.RequestSerializer,
            **errors({
                400: "INVALID_INPUT",
                404: "REQUEST_NOT_FOUND",
                409: "STALE_REQUEST, ALREADY_OFFERING, PAUSED_OFFERS, INVALID_PICKUP, REQUEST_LOCKED, NOT_AUTO",
                503: "LOOKUP_UNAVAILABLE",
            }),
        },
    )
    def post(self, request, request_id):
        data = parse(s.MatchingSerializer, request)
        offers.find_drivers(request_id, request.member, **data)
        return Response(one_request(request, request_id))


class OfferListView(APIView):
    permission_classes = [IsDriver]

    @extend_schema(
        tags=["기사"],
        summary="추천 콜 목록",
        description=(
            "나에게 공개되어 응답할 수 있는 콜이 점수순으로 오고, 그 뒤에 최근 10분 안에 마감된 콜이 옵니다. "
            "점수와 등급은 보내지 않습니다. trip_id를 보내면 그 운행에 함께 실을 수 있는 혼적 제안만 "
            "추가 순수익이 큰 순서로 옵니다."
        ),
        parameters=[OpenApiParameter("trip_id", str, description="내 운행 번호")],
        responses={
            200: s.OfferCardSerializer(many=True),
            **errors({404: "TRIP_NOT_FOUND: trip_id를 보냈을 때만", 503: "LOOKUP_UNAVAILABLE"}),
        },
    )
    def get(self, request):
        trip_id = request.query_params.get("trip_id")
        rows = offers.driver_offers(request.member) if trip_id is None else add_ons.trip_offers(trip_id, request.member)
        return Response(s.OfferSerializer(rows, many=True).data)


class AddOnView(APIView):
    permission_classes = [IsDriver]

    @extend_schema(
        tags=["기사"],
        summary="함께 실을 화물 찾기",
        description=(
            "상차를 시작하지 않은 내 운행에, 이미 들르기로 한 곳에서 싣고 내릴 수 있는 화물을 찾아 제안을 만듭니다. "
            "앞서 찾은 제안은 마감됩니다. 결과는 GET /api/offers/?trip_id=로 봅니다."
        ),
        request=s.AddOnSearchSerializer,
        responses={
            200: s.AddOnResultSerializer,
            **errors({
                400: "INVALID_INPUT",
                403: "NOT_APPROVED",
                404: "TRIP_NOT_FOUND",
                409: "TRIP_STARTED, OFF_DUTY, CONSOLIDATION_NOT_ALLOWED, VEHICLE_SIZE_REQUIRED, REVIEW_REQUIRED",
                503: "LOOKUP_UNAVAILABLE",
            }),
        },
    )
    def post(self, request, trip_id):
        data = parse(s.AddOnSearchSerializer, request)
        return Response({"trip_id": trip_id, "offer_count": add_ons.find(trip_id, request.member, **data)})


class OfferRespondView(APIView):
    permission_classes = [IsDriver]

    @extend_schema(
        tags=["기사"],
        summary="추천 콜과 혼적 제안 수락·거절",
        description="먼저 수락한 1명만 확정됩니다. 이미 내가 수락한 콜을 다시 수락하면 200과 기존 배차를 돌려줍니다.",
        request=s.RespondSerializer,
        responses={
            201: s.AssignmentSerializer,
            200: PolymorphicProxySerializer(
                "OfferResult", [s.AssignmentSerializer, s.RejectedSerializer], resource_type_field_name=None
            ),
            **errors({
                400: "INVALID_INPUT",
                403: "NOT_APPROVED: 혼적 제안에서만",
                404: "OFFER_NOT_FOUND",
                409: (
                    "TAKEN, EXPIRED, OVERLAP, OFF_DUTY, INELIGIBLE, REVISED, REQUEST_CANCELLED, REJECTED, "
                    "ALREADY_ACCEPTED, NOT_OPEN. 혼적 제안은 STALE_ROUTE, TRIP_STARTED, CONSOLIDATION_NOT_ALLOWED, "
                    "VEHICLE_SIZE_REQUIRED, REVIEW_REQUIRED도 있음"
                ),
                503: "LOOKUP_UNAVAILABLE",
            }),
        },
    )
    def post(self, request, offer_id):
        response = parse(s.RespondSerializer, request)["response"]
        handler = add_ons if add_ons.is_add_on(request.member, offer_id) else offers
        assignment_id, created = handler.respond(request.member, offer_id, response)
        if assignment_id is None:
            return Response({"offer_id": offer_id, "response": "REJECTED"})
        return Response(one_assignment(request, assignment_id), status=201 if created else 200)


class DriverMeView(APIView):
    permission_classes = [IsDriver]

    @extend_schema(
        tags=["기사"],
        summary="콜 받기, 이름, 연락처 바꾸기",
        request=s.DriverUpdateSerializer,
        responses={
            200: s.MeSerializer,
            **errors({400: "INVALID_INPUT"}),
        },
    )
    def patch(self, request):
        data = parse(s.DriverUpdateSerializer, request)
        Driver.objects.filter(pk=request.member.pk).update(**data)
        if "accepting_calls" in data:
            offers.refresh_driver(request.member)
        return Response(me_data(request.user))


class LocationConsentView(APIView):
    permission_classes = [IsDriver]

    @staticmethod
    def consent(request):
        found = services.location_consent(request.member.pk)
        data = {"version": services.CONSENT_VERSION, "agreed_at": found and found.agreed_at}
        return Response(s.LocationConsentSerializer(data).data)

    @extend_schema(tags=["기사"], summary="위치 제공 동의 확인", responses=s.LocationConsentSerializer)
    def get(self, request):
        return self.consent(request)

    @extend_schema(
        tags=["기사"],
        summary="위치 제공 동의",
        description="이미 동의했으면 처음 동의한 시각을 그대로 돌려줍니다.",
        request=s.LocationAgreeSerializer,
        responses={200: s.LocationConsentSerializer, **errors({400: "INVALID_INPUT", 409: "STALE_CONSENT"})},
    )
    def post(self, request):
        services.agree_location(request.member, parse(s.LocationAgreeSerializer, request)["version"])
        return self.consent(request)

    @extend_schema(
        tags=["기사"],
        summary="위치 제공 동의 거두기",
        description="위치를 더 받지 않고, 저장된 실제 위치도 지웁니다. 되돌릴 수 없습니다.",
        responses=s.LocationConsentSerializer,
    )
    def delete(self, request):
        services.withdraw_location(request.member)
        return self.consent(request)


class VehicleCodeListView(APIView):
    @extend_schema(tags=["차량"], summary="적재함 형태와 톤급 목록", responses=s.VehicleCodesSerializer)
    def get(self, request):
        rows = {
            "body_types": BodyType.objects.filter(active=True).order_by("sort_order", "code"),
            "tonnage_classes": TonnageClass.objects.filter(active=True).order_by("size_rank"),
        }
        return Response(s.VehicleCodesSerializer(rows).data)


class RegionListView(APIView):
    @extend_schema(tags=["기사"], summary="고를 수 있는 지역 목록", responses=s.RegionSerializer(many=True))
    def get(self, request):
        return Response(s.RegionSerializer(Region.objects.filter(active=True).order_by("sort_order", "code"), many=True).data)


class PreferredRegionView(APIView):
    """선호 지역은 콜을 막지 않는다. 신규 자동 추천의 점수에 반영한다(이슈 #43)."""

    permission_classes = [IsDriver]

    def rows(self, driver):
        chosen = Region.objects.filter(driverpreferredregion__driver=driver)
        return Response(s.RegionSerializer(chosen.order_by("sort_order", "code"), many=True).data)

    @extend_schema(tags=["기사"], summary="내 선호 지역", responses=s.RegionSerializer(many=True))
    def get(self, request):
        return self.rows(request.member)

    @extend_schema(
        tags=["기사"],
        summary="선호 지역을 보낸 목록으로 바꾸기",
        request=s.PreferredRegionsSerializer,
        responses={200: s.RegionSerializer(many=True), **errors({400: "INVALID_INPUT"})},
    )
    @transaction.atomic
    def put(self, request):
        codes = set(parse(s.PreferredRegionsSerializer, request)["region_codes"])
        # 두 화면에서 동시에 저장해도 두 목록이 섞이지 않게 기사 행을 잠근다.
        driver = Driver.objects.select_for_update().get(pk=request.member.pk)
        mine = DriverPreferredRegion.objects.filter(driver=driver)
        before = set(mine.values_list("region_id", flat=True))
        added = codes - before
        # 이미 고른 지역은 목록에서 숨겨진 뒤에도 그대로 둘 수 있다.
        if Region.objects.filter(pk__in=added, active=True).count() != len(added):
            raise ValidationError({"region_codes": ["목록에 없는 지역입니다."]})
        mine.filter(region_id__in=before - codes).delete()
        DriverPreferredRegion.objects.bulk_create(DriverPreferredRegion(driver=driver, region_id=c) for c in sorted(added))
        return self.rows(driver)


@contextmanager
def unique_plate(plate_no):
    """차량번호가 이미 있으면 알린다. 같은 번호를 동시에 저장한 경우도 DB의 고유 제약으로 막는다."""
    try:
        with transaction.atomic():
            yield
    except IntegrityError as exc:
        if Vehicle.objects.filter(plate_no=plate_no).exists():
            raise Conflict("VEHICLE_MISMATCH", "이미 등록된 차량번호입니다.") from exc
        raise


class DriverVehicleListView(APIView):
    permission_classes = [IsDriver]

    @extend_schema(tags=["차량"], summary="내 차량 목록", responses=s.DriverVehicleSerializer(many=True))
    def get(self, request):
        links = DriverVehicle.objects.filter(driver=request.member, active=True).select_related("vehicle")
        rows = [link.vehicle for link in links.order_by("registered_at", "vehicle_id")]
        return Response(s.DriverVehicleSerializer(rows, many=True).data)

    @extend_schema(
        tags=["차량"],
        summary="차량 등록",
        description="이미 있는 차량번호면 누구의 차량이든 VEHICLE_MISMATCH입니다. 내 차량이면 수정을 씁니다.",
        request=s.DriverVehicleSerializer,
        responses={
            201: s.DriverVehicleSerializer,
            **errors({400: "INVALID_INPUT", 409: "VEHICLE_MISMATCH"}),
        },
    )
    def post(self, request):
        data = parse(s.DriverVehicleSerializer, request)
        with unique_plate(data["plate_no"]):
            vehicle = Vehicle.objects.create(vehicle_id=services.new_id("vehicle"), **data)
            DriverVehicle.objects.create(driver=request.member, vehicle=vehicle)
        return Response(s.DriverVehicleSerializer(vehicle).data, status=201)


class DriverVehicleDetailView(APIView):
    permission_classes = [IsDriver]

    @extend_schema(
        tags=["차량"],
        summary="차량 수정",
        description=(
            "바꿀 값만 보냅니다. 끝나지 않은 배차에 쓰는 차량은 VEHICLE_IN_USE로 막고, "
            "받은 추천 콜은 새 조건으로 다시 검사합니다."
        ),
        request=s.DriverVehicleSerializer(partial=True),
        responses={
            200: s.DriverVehicleSerializer,
            **errors({400: "INVALID_INPUT", 404: "VEHICLE_NOT_FOUND", 409: "VEHICLE_MISMATCH, VEHICLE_IN_USE"}),
        },
    )
    def patch(self, request, vehicle_id):
        with transaction.atomic():
            vehicle = services.lock_vehicle(request.member, vehicle_id)
            form = s.DriverVehicleSerializer(vehicle, data=request.data, partial=True)
            form.is_valid(raise_exception=True)
            for name, value in form.validated_data.items():
                setattr(vehicle, name, value)
            with unique_plate(vehicle.plate_no):
                vehicle.save(update_fields=list(form.validated_data))
        offers.refresh_driver(request.member)
        return Response(s.DriverVehicleSerializer(vehicle).data)


class AvailabilityView(APIView):
    permission_classes = [IsDriver]

    @extend_schema(tags=["기사"], summary="내 운행 정보", responses=s.AvailabilitySerializer(many=True))
    def get(self, request):
        rows = request.member.availabilities.select_related("vehicle").order_by("available_from", "availability_id")
        return Response(s.AvailabilitySerializer(rows, many=True).data)

    @extend_schema(
        tags=["기사"],
        summary="운행 정보 등록",
        request=s.AvailabilityCreateSerializer,
        responses={
            201: s.AvailabilitySerializer,
            200: s.AvailabilitySerializer,
            **errors({400: "INVALID_INPUT, INVALID_HUB", 409: "VEHICLE_MISMATCH"}),
        },
    )
    def post(self, request):
        data = parse(s.AvailabilityCreateSerializer, request)
        check_hubs(data)
        driver = request.member
        availability_id = services.new_id("av")
        with transaction.atomic():
            if submission_id := data.pop("submission_id", None):
                Driver.objects.select_for_update(no_key=True).get(pk=driver.pk)
                key = f"{driver.pk}\n{submission_id}".encode()
                availability_id = f"av-{hashlib.sha256(key).hexdigest()[:32]}"
                if done := Availability.with_deleted.filter(pk=availability_id).first():
                    return Response(s.AvailabilitySerializer(done).data)
            if "vehicle_id" in data:
                vehicle = self.own_vehicle(driver, data.pop("vehicle_id"))
            else:
                vehicle = self.vehicle(driver, data.pop("vehicle"))
            row = Availability.objects.create(
                availability_id=availability_id, driver=driver, vehicle=vehicle, data_mode=driver.data_mode, **data
            )
        return Response(s.AvailabilitySerializer(row).data, status=201)

    @staticmethod
    def own_vehicle(driver, vehicle_id):
        mine = DriverVehicle.objects.filter(driver=driver, active=True).values("vehicle_id")
        vehicle = Vehicle.objects.filter(pk=vehicle_id).filter(pk__in=mine).first()
        if vehicle is None:
            raise ValidationError({"vehicle_id": ["등록한 내 차량을 골라 주세요."]})
        return vehicle

    @staticmethod
    def vehicle(driver, data):
        # 차량을 잠가, 동시에 등록해도 먼저 저장한 적재 부피와 크기를 덮어쓰지 않게 한다.
        vehicle, created = Vehicle.objects.select_for_update(no_key=True).get_or_create(
            plate_no=data["plate_no"], defaults={"vehicle_id": services.new_id("vehicle"), **data}
        )
        if created:
            return vehicle
        # 일정에 쓴 적이 없어도 다른 기사가 등록한 차량이면 막는다. 일정을 지워도 등록자는 그대로다.
        others = vehicle.owners.exclude(driver=driver).exists()
        sent = {k: data[k] for k in ("capacity_volume_m3", *s.BAY_SIZES, *s.DOOR_SIZES) if data.get(k) is not None}
        if (
            others
            or (vehicle.vehicle_type, vehicle.capacity_kg) != (data["vehicle_type"], data["capacity_kg"])
            or any(getattr(vehicle, k) not in (None, value) for k, value in sent.items())
        ):
            raise Conflict("VEHICLE_MISMATCH", "이미 다른 정보로 등록된 차량번호입니다.")
        if empty := [k for k in sent if getattr(vehicle, k) is None]:
            # 적재 부피나 적재함 크기 없이 등록한 차량은 나중에 한 번 채울 수 있다.
            for k in empty:
                setattr(vehicle, k, sent[k])
            vehicle.save(update_fields=empty)
        return vehicle


class AvailabilityDetailView(APIView):
    permission_classes = [IsDriver]

    @extend_schema(
        tags=["기사"],
        summary="운행 정보 수정",
        description="바꿀 값만 보냅니다. 확정된 배차와 겹치는 일정은 SCHEDULE_IN_USE로 막고, 받은 추천 콜은 새 조건으로 다시 검사합니다.",
        request=s.AvailabilityUpdateSerializer(partial=True),
        responses={
            200: s.AvailabilitySerializer,
            **errors({400: "INVALID_INPUT, INVALID_HUB", 404: "SCHEDULE_NOT_FOUND", 409: "SCHEDULE_IN_USE"}),
        },
    )
    def patch(self, request, availability_id):
        with transaction.atomic():
            row = services.lock_schedule(request.member, availability_id)
            form = s.AvailabilityUpdateSerializer(row, data=request.data, partial=True)
            form.is_valid(raise_exception=True)
            hubs = ("origin_hub_id", "destination_hub_id")
            check_hubs({k: form.validated_data.get(k, getattr(row, k)) for k in hubs})
            for name, value in form.validated_data.items():
                setattr(row, name, value)
            row.save(update_fields=list(form.validated_data))
        offers.refresh_driver(request.member)
        return Response(s.AvailabilitySerializer(row).data)

    @extend_schema(
        tags=["기사"],
        summary="운행 정보 삭제",
        description="확정된 배차와 겹치는 일정은 SCHEDULE_IN_USE로 막습니다. 이 일정으로 받은 추천 콜은 마감됩니다.",
        responses={
            204: None,
            **errors({404: "SCHEDULE_NOT_FOUND", 409: "SCHEDULE_IN_USE"}),
        },
    )
    def delete(self, request, availability_id):
        gone = Availability.with_deleted.filter(driver=request.member, pk=availability_id).exclude(deleted_at=None)
        if gone.exists():  # 응답을 못 받아 다시 보낸 요청
            return Response(status=204)
        with transaction.atomic():
            row = services.lock_schedule(request.member, availability_id)
            row.deleted_at = services.db_now()
            row.save(update_fields=["deleted_at"])
        offers.refresh_driver(request.member)
        return Response(status=204)


class CallListView(APIView):
    permission_classes = [IsDriver]

    @extend_schema(
        tags=["기사"],
        summary="콜 목록",
        description="직접 배차로 모집 중인 요청입니다. 받을 수 없는 콜은 can_accept가 false이고 사유가 붙습니다.",
        responses=s.CallSerializer(many=True),
    )
    def get(self, request):
        rows = []
        for revision, result in services.list_calls(request.member):
            revision.can_accept = result.ok
            revision.reasons = eligibility.describe(result.reasons)
            revision.fit = result.fit(revision)
            rows.append(revision)
        return Response(s.CallSerializer(rows, many=True).data)


def assignment_data(request, assignments):
    found = RequestRevision.objects.with_order().filter(
        request_id__in=[a.request_id for a in assignments]
    )
    revisions = {(r.request_id, r.revision): r for r in found}
    for assignment in assignments:
        add_signing(assignment)
        assignment.revision = revisions[assignment.request_id, assignment.request_revision]
        assignment.is_next = True
    if isinstance(request.member, Driver):
        # 다른 화주의 화물과 섞인 순서라 기사에게만 알린다.
        for trip_id in trip_progress.shared_trips(a.trip_id for a in assignments):
            next_id = trip_progress.next_request(trip_id)
            for assignment in assignments:
                if assignment.trip_id == trip_id:
                    assignment.is_next = assignment.request_id == next_id
    return s.AssignmentSerializer(assignments, many=True).data


def one_assignment(request, assignment_id):
    return assignment_data(request, [find_assignment(request, assignment_id)])[0]


class CallAcceptView(APIView):
    permission_classes = [IsDriver]

    @extend_schema(
        tags=["기사"],
        summary="콜 수락",
        description="먼저 처리된 1명만 확정됩니다. 같은 기사가 다시 보내면 200과 기존 배차를 돌려줍니다.",
        request=None,
        responses={
            201: s.AssignmentSerializer,
            200: s.AssignmentSerializer,
            422: s.NotEligibleSerializer,
            **errors({403: "NOT_APPROVED", 404: "REQUEST_NOT_FOUND", 409: "TAKEN, STALE_REQUEST, NOT_DIRECT, OVERLAP"}),
        },
    )
    def post(self, request, request_id):
        assignment, created = services.accept_call(request_id, request.member)
        return Response(one_assignment(request, assignment.assignment_id), status=201 if created else 200)


def event_time(event_type):
    events = TransportEvent.objects.filter(assignment=OuterRef("pk"), event_type=event_type).order_by("occurred_at")
    return Subquery(events.values("occurred_at")[:1])


def my_assignments(request):
    rows = with_signing(Assignment.objects.select_related("request", "driver", "vehicle")).prefetch_related("proofs")
    rows = rows.annotate(loaded_at=event_time("LOADED"), in_transit_at=event_time("IN_TRANSIT"))
    if request.role == "DRIVER":
        return rows.filter(driver=request.member)
    return rows.filter(request__shipper=request.member)


def find_assignment(request, assignment_id):
    row = my_assignments(request).filter(assignment_id=assignment_id).first()
    if row is None:
        raise Conflict("ASSIGNMENT_NOT_FOUND", "배차를 찾을 수 없습니다.", status=404)
    return row


class AssignmentListView(APIView):
    permission_classes = [IsMember]

    @extend_schema(
        tags=["배차"], summary="내 배차 목록", description="화주는 자기 요청의 배차, 기사는 자기 운송", responses=s.AssignmentSerializer(many=True)
    )
    def get(self, request):
        return Response(assignment_data(request, list(my_assignments(request).order_by("-assigned_at"))))


class AssignmentDetailView(APIView):
    permission_classes = [IsMember]

    @extend_schema(
        tags=["배차"],
        summary="배차 상세",
        responses={
            200: s.AssignmentSerializer,
            **errors({404: "ASSIGNMENT_NOT_FOUND"}),
        },
    )
    def get(self, request, assignment_id):
        return Response(one_assignment(request, assignment_id))


class AssignmentStatusView(APIView):
    permission_classes = [IsDriver]

    @extend_schema(
        tags=["배차"],
        summary="운송 상태 변경",
        description="LOADED → IN_TRANSIT → COMPLETED 순서로만 바꿉니다. 양쪽이 서명하기 전에는 CONTRACT_NOT_SIGNED로 막습니다."
        " LOADED에는 누른 곳의 lat, lon을 함께 보낼 수 있습니다. 위치 제공에 동의하지 않았으면 저장하지 않고 상차만 처리합니다.",
        request=s.StatusSerializer,
        responses={
            200: s.AssignmentSerializer,
            **errors({400: "INVALID_INPUT", 404: "ASSIGNMENT_NOT_FOUND", 409: "INVALID_STATUS, CONTRACT_NOT_SIGNED, RECEIPT_REQUIRED, WRONG_ROUTE_ACTION, STALE_ROUTE, ROUTE_REVIEW_REQUIRED"}),
        },
    )
    def post(self, request, assignment_id):
        data = parse(s.StatusSerializer, request)
        services.change_status(find_assignment(request, assignment_id), **data)
        return Response(one_assignment(request, assignment_id))


class AssignmentLocationView(APIView):
    def get_permissions(self):
        return [IsDriver() if self.request.method == "POST" else IsMember()]

    @staticmethod
    def tracking(request, assignment_id):
        assignment = find_assignment(request, assignment_id)
        revision = RequestRevision.objects.select_related("origin_hub").get(
            request_id=assignment.request_id, revision=assignment.request_revision
        )
        return s.TrackingSerializer(services.tracking(assignment, assignment.request.status, revision)).data

    @extend_schema(
        tags=["배차"],
        summary="운송 지도",
        description="배차의 화주와 기사만 봅니다. 화면이 몇 초마다 다시 조회합니다.",
        responses={200: s.TrackingSerializer, **errors({404: "ASSIGNMENT_NOT_FOUND"})},
    )
    def get(self, request, assignment_id):
        return Response(self.tracking(request, assignment_id))

    @extend_schema(
        tags=["배차"],
        summary="현재 위치 보내기",
        description="운송 중(IN_TRANSIT)인 기사 앱이 몇 초마다 보냅니다. 조회와 같은 값을 돌려줍니다.",
        request=s.LocationSerializer,
        responses={
            201: s.TrackingSerializer,
            **errors({400: "INVALID_INPUT", 404: "ASSIGNMENT_NOT_FOUND", 409: "NOT_IN_TRANSIT, LOCATION_CONSENT_REQUIRED"}),
        },
    )
    def post(self, request, assignment_id):
        services.record_location(find_assignment(request, assignment_id), **parse(s.LocationSerializer, request))
        return Response(self.tracking(request, assignment_id), status=201)


class WaitingView(APIView):
    permission_classes = [IsShipper]

    @extend_schema(
        tags=["화주"],
        summary="기사 기다리기 켜고 끄기",
        description=(
            "켜 두면 배차가 보류된 동안 서버가 새 기사를 찾아 같은 상차 시각으로 추천 콜을 보냅니다. "
            "이미 콜을 받은 기사만 있으면 다시 보내지 않습니다."
        ),
        request=s.WaitingSerializer,
        responses={
            200: s.RequestSerializer,
            **errors({400: "INVALID_INPUT", 404: "REQUEST_NOT_FOUND", 409: "NOT_AUTO, REQUEST_LOCKED"}),
        },
    )
    def put(self, request, request_id):
        offers.set_waiting(request.member, request_id, parse(s.WaitingSerializer, request)["waiting"])
        return Response(one_request(request, request_id))


class ReceiverView(APIView):
    permission_classes = [IsShipper]

    @extend_schema(
        tags=["인수 확인"],
        summary="받는 사람 고치기",
        description="하차를 완료하기 전까지 화주만 고칩니다. 도착한 뒤 이름이나 휴대폰이 바뀌면 이전 인수 번호는 무효가 되고 새 번호로 다시 보냅니다.",
        request=s.ReceiverSerializer,
        responses={
            200: s.RequestSerializer,
            **errors({400: "INVALID_INPUT", 404: "REQUEST_NOT_FOUND", 409: "REQUEST_LOCKED"}),
        },
    )
    def put(self, request, request_id):
        data = parse(s.ReceiverSerializer, request)
        receipts.set_receiver(request.member, request_id, data["receiver_name"], data["receiver_phone"])
        return Response(one_request(request, request_id))


class ReceiverMessageView(APIView):
    permission_classes = [IsShipper]

    @extend_schema(
        tags=["인수 확인"],
        summary="받는 사람 휴대폰(시연)",
        description="실제로 보내지 않은 문자를 보여 줍니다. 인수 번호가 그대로 있어 기사는 볼 수 없고, 시연이 아니면 404입니다.",
        responses={200: s.DemoMessageSerializer(many=True), **errors({404: "REQUEST_NOT_FOUND"})},
    )
    def get(self, request, request_id):
        mine = Request.objects.filter(pk=request_id, shipper=request.member)
        if settings.DATA_MODE != "DEMO" or not mine.exists():
            raise Conflict("REQUEST_NOT_FOUND", "요청을 찾을 수 없습니다.", status=404)
        rows = DemoMessage.objects.filter(request_id=request_id).order_by("-sent_at")
        return Response(s.DemoMessageSerializer(rows, many=True).data)


class ArriveView(APIView):
    permission_classes = [IsDriver]

    @extend_schema(
        tags=["인수 확인"],
        summary="하차지 도착",
        description="받는 사람에게 인수 번호를 보냅니다. 다시 보내도 새 번호를 보내지 않습니다.",
        request=None,
        responses={200: s.AssignmentSerializer, **errors({404: "ASSIGNMENT_NOT_FOUND", 409: "NOT_IN_TRANSIT, WRONG_ROUTE_ACTION, STALE_ROUTE, ROUTE_REVIEW_REQUIRED"})},
    )
    def post(self, request, assignment_id):
        receipts.arrive(find_assignment(request, assignment_id))
        return Response(one_assignment(request, assignment_id))


class ReceiptCodeSendView(APIView):
    permission_classes = [IsMember]

    @extend_schema(
        tags=["인수 확인"],
        summary="인수 번호 다시 보내기",
        description="이전 번호는 무효가 됩니다. 1분 간격으로, 받는 휴대폰마다 처음 보낸 것을 포함해 5번까지 보냅니다.",
        request=None,
        responses={
            200: s.AssignmentSerializer,
            **errors({
                404: "ASSIGNMENT_NOT_FOUND",
                409: "NOT_ARRIVED, NO_RECEIVER, SEND_UNAVAILABLE, ALREADY_CONFIRMED",
                429: "RESEND_TOO_SOON, RESEND_LIMIT",
            }),
        },
    )
    def post(self, request, assignment_id):
        receipts.resend(find_assignment(request, assignment_id))
        return Response(one_assignment(request, assignment_id))


class ReceiptCodeVerifyView(APIView):
    permission_classes = [IsDriver]

    @extend_schema(
        tags=["인수 확인"],
        summary="인수 번호 확인",
        description="번호가 맞으면 하차를 완료합니다. 5번 틀리면 잠기고 새 번호를 보내야 합니다.",
        request=s.ReceiptCodeInputSerializer,
        responses={
            200: s.AssignmentSerializer,
            **errors({
                400: "INVALID_INPUT",
                404: "ASSIGNMENT_NOT_FOUND",
                409: "NOT_ARRIVED, NO_RECEIVER, CODE_EXPIRED, CODE_LOCKED, STALE_ROUTE, ROUTE_REVIEW_REQUIRED",
                422: "CODE_MISMATCH. remaining_attempts를 함께 보낸다",
            }),
        },
    )
    def post(self, request, assignment_id):
        code = parse(s.ReceiptCodeInputSerializer, request)["code"]
        receipts.verify(find_assignment(request, assignment_id), code)
        return Response(one_assignment(request, assignment_id))


class ReceiptExceptionView(APIView):
    permission_classes = [IsDriver]

    @extend_schema(
        tags=["인수 확인"],
        summary="화주에게 승인 요청",
        description="번호를 받지 못했을 때 씁니다. 사진을 먼저 올려야 합니다. 이미 기다리는 요청이 있으면 그대로 둡니다.",
        request=s.ReceiptAskSerializer,
        responses={
            200: s.AssignmentSerializer,
            **errors({
                400: "INVALID_INPUT",
                404: "ASSIGNMENT_NOT_FOUND",
                409: "NOT_ARRIVED, PROOF_REQUIRED, ALREADY_CONFIRMED",
            }),
        },
    )
    def post(self, request, assignment_id):
        reason = parse(s.ReceiptAskSerializer, request)["reason"]
        receipts.ask_shipper(find_assignment(request, assignment_id), reason)
        return Response(one_assignment(request, assignment_id))


class ReceiptExceptionDecideView(APIView):
    permission_classes = [IsShipper]

    @extend_schema(
        tags=["인수 확인"],
        summary="승인 요청 처리",
        description="승인하면 하차를 완료합니다. 반려하면 기사가 번호를 입력하거나 다시 요청할 수 있습니다.",
        request=s.FareItemDecideSerializer,
        responses={
            200: s.AssignmentSerializer,
            **errors({
                400: "INVALID_INPUT",
                404: "ASSIGNMENT_NOT_FOUND",
                409: "NOT_ARRIVED, NO_PENDING_EXCEPTION, ALREADY_CONFIRMED, STALE_ROUTE, ROUTE_REVIEW_REQUIRED",
            }),
        },
    )
    def post(self, request, assignment_id):
        data = parse(s.FareItemDecideSerializer, request)
        receipts.decide(find_assignment(request, assignment_id), **data)
        return Response(one_assignment(request, assignment_id))


class ProofListView(APIView):
    permission_classes = [IsDriver]
    parser_classes = [MultiPartParser]

    @extend_schema(
        tags=["배차"],
        summary="인수증 사진 올리기",
        description="하차지에 도착한 배차에 한 장씩 올립니다. 배차마다 10장까지이며 촬영 위치 정보는 지우고 저장합니다.",
        request={"multipart/form-data": s.ProofUploadSerializer},
        responses={
            201: s.ProofSerializer,
            200: s.ProofSerializer,
            **errors({
                400: "INVALID_INPUT, INVALID_IMAGE, FILE_TOO_LARGE",
                404: "ASSIGNMENT_NOT_FOUND",
                409: "NOT_ARRIVED, TOO_MANY_PROOFS",
            }),
        },
    )
    def post(self, request, assignment_id):
        assignment = find_assignment(request, assignment_id)
        data = parse(s.ProofUploadSerializer, request)
        proof, created = proofs.add_proof(assignment, data["image"], data.get("submission_id"))
        return Response(s.ProofSerializer(proof).data, status=201 if created else 200)


class AnyAccept(DefaultContentNegotiation):
    """사진 요청은 Accept: image/*로 온다. 오류는 그래도 JSON으로 보낸다."""

    def select_renderer(self, request, renderers, format_suffix=None):
        return renderers[0], renderers[0].media_type


class ProofImageView(APIView):
    permission_classes = [IsMember]
    content_negotiation_class = AnyAccept

    @extend_schema(
        tags=["배차"],
        summary="인수증 사진 보기",
        description="배차의 화주와 기사만 볼 수 있습니다.",
        responses={
            (200, "image/jpeg"): OpenApiTypes.BINARY,
            **errors({404: "ASSIGNMENT_NOT_FOUND, PROOF_NOT_FOUND"}),
        },
    )
    def get(self, request, assignment_id, proof_id):
        assignment = find_assignment(request, assignment_id)
        proof = DeliveryProof.objects.filter(assignment=assignment, proof_id=proof_id).first()
        try:
            image = proof and proofs.storage().open(proof.file_path)
        except FileNotFoundError:
            image = None
        if image is None:
            raise Conflict("PROOF_NOT_FOUND", "인수증 사진을 찾을 수 없습니다.", status=404)
        response = FileResponse(image, content_type="image/jpeg")
        response["Cache-Control"] = "private, no-store"
        return response


class ContractView(APIView):
    permission_classes = [IsMember]

    @extend_schema(
        tags=["계약"],
        summary="계약서 보기",
        responses={
            200: s.ContractSerializer,
            **errors({404: "ASSIGNMENT_NOT_FOUND"}),
        },
    )
    def get(self, request, assignment_id):
        assignment = find_assignment(request, assignment_id)
        contract = Contract.objects.filter(assignment=assignment).exclude(status="SUPERSEDED").get()
        return Response(s.ContractSerializer(contract).data)


class ContractSignView(APIView):
    permission_classes = [IsMember]

    @extend_schema(
        tags=["계약"],
        summary="계약서 서명",
        request=s.SignSerializer,
        responses={
            200: s.ContractSerializer,
            **errors({400: "INVALID_INPUT", 404: "ASSIGNMENT_NOT_FOUND", 409: "STALE_CONTRACT"}),
        },
    )
    def post(self, request, assignment_id):
        sha = parse(s.SignSerializer, request)["content_sha256"]
        assignment = find_assignment(request, assignment_id)
        contract = services.sign_contract(assignment, request.role, account_id(request.user), sha)
        return Response(s.ContractSerializer(contract).data)


class FareItemListView(APIView):
    permission_classes = [IsDriver]

    @extend_schema(
        tags=["추가 비용"],
        summary="추가 비용 올리기",
        description="양쪽이 서명한 뒤부터 정산이 끝나기 전까지 올립니다. 올린 비용은 고치거나 지울 수 없습니다.",
        request=s.FareItemCreateSerializer,
        responses={
            201: s.FareItemSerializer,
            200: s.FareItemSerializer,
            **errors({
                400: "INVALID_INPUT",
                404: "ASSIGNMENT_NOT_FOUND",
                409: "CONTRACT_NOT_SIGNED, SETTLED, PAYMENT_IN_PROGRESS",
            }),
        },
    )
    def post(self, request, assignment_id):
        assignment = find_assignment(request, assignment_id)
        data = parse(s.FareItemCreateSerializer, request)
        item, created = fare_items.add(assignment, account_id(request.user), **data)
        return Response(s.FareItemSerializer(item).data, status=201 if created else 200)


class FareItemDecideView(APIView):
    permission_classes = [IsShipper]

    @extend_schema(
        tags=["추가 비용"],
        summary="추가 비용 승인·반려",
        description="같은 결정을 다시 보내면 처음 결과를 돌려줍니다. 승인한 비용만 정산액에 더합니다.",
        request=s.FareItemDecideSerializer,
        responses={
            200: s.FareItemSerializer,
            **errors({
                400: "INVALID_INPUT",
                404: "FARE_ITEM_NOT_FOUND",
                409: "ALREADY_DECIDED, SETTLED, PAYMENT_IN_PROGRESS",
            }),
        },
    )
    def post(self, request, fare_item_id):
        data = parse(s.FareItemDecideSerializer, request)
        return Response(s.FareItemSerializer(fare_items.decide(request.member, fare_item_id, **data)).data)


class SettlementView(APIView):
    permission_classes = [IsMember]

    @extend_schema(
        tags=["정산"],
        summary="정산과 결제 내역",
        description="하차 전에는 status가 null이고 금액은 예정액입니다. 수수료와 결제 기록(shipper)은 화주에게만 보냅니다.",
        responses={
            200: s.SettlementSerializer,
            **errors({404: "ASSIGNMENT_NOT_FOUND"}),
        },
    )
    def get(self, request, assignment_id):
        assignment = find_assignment(request, assignment_id)
        return Response(s.SettlementSerializer(payments.summary(assignment, request.role)).data)


class PaymentView(APIView):
    permission_classes = [IsShipper]

    @extend_schema(
        tags=["정산"],
        summary="모의 결제",
        description=(
            "실제 돈은 오가지 않습니다. 카드사가 거절해도 결제 기록은 남으므로 201이고 status가 DECLINED입니다. "
            "202와 REQUESTED면 결과를 받지 못한 것이니 같은 payment_key로 다시 보내 확인합니다. "
            "이미 끝난 결제를 같은 번호로 보내면 200과 처음 결과를 돌려줍니다."
        ),
        request=s.PaymentCreateSerializer,
        responses={
            201: s.PaymentSerializer,
            200: s.PaymentSerializer,
            202: s.PaymentSerializer,
            **errors({
                400: "INVALID_INPUT",
                404: "ASSIGNMENT_NOT_FOUND",
                409: "NOT_COMPLETED, FARE_ITEM_PENDING, AMOUNT_CHANGED, PAYMENT_IN_PROGRESS, SETTLED",
                503: "PAYMENT_UNAVAILABLE: 시연이 아닌 요청",
            }),
        },
    )
    def post(self, request, assignment_id):
        data = parse(s.PaymentCreateSerializer, request)
        payment, created = payments.pay(find_assignment(request, assignment_id), **data)
        status = 202 if payment.status == "REQUESTED" else 201 if created else 200
        return Response(s.PaymentSerializer(payment).data, status=status)


class FarePreviewView(APIView):
    permission_classes = [IsShipper]

    @extend_schema(tags=["화주"], summary="차량 조건과 서버 구간 거리로 시장 예상 운임 비교",
                   request=s.FarePreviewInputSerializer,
                   responses={200: s.FarePreviewSerializer, **errors({400: "INVALID_INPUT, INVALID_HUB"})})
    def post(self, request):
        data = parse(s.FarePreviewInputSerializer, request)
        try:
            route = check_places(data, served=False)
        except Conflict as exc:
            # 거점끼리의 거리를 모르면 오류 대신 '경로 확인 대기'로 알린다.
            if places.has_address(data) or exc.payload["code"] == "INVALID_HUB":
                raise
            route = None
        return Response(s.FarePreviewSerializer(model_fares.preview(data, route)).data)


class FareCompareView(APIView):
    permission_classes = [IsShipper]

    @extend_schema(tags=["화주"], summary="같은 기사와 시각으로 운임별 추천 결과 비교",
                   request=s.FareCompareInputSerializer,
                   responses={200: s.FareCompareSerializer, **errors({
                       400: "INVALID_INPUT, INVALID_HUB, LANE_NOT_SUPPORTED, TOO_MANY_SLOTS",
                       503: "LOOKUP_UNAVAILABLE",
                   })})
    def post(self, request):
        data = parse(s.FareCompareInputSerializer, request)
        route = check_places(data["request"])
        return Response(s.FareCompareSerializer(recommend.compare_fares(data, route)).data)


class RequestSlotsPreviewView(APIView):
    permission_classes = [IsShipper]

    @extend_schema(tags=["화주"], summary="등록 전 시간대별 후보 수", request=s.RequestCreateSerializer,
                   responses={
            200: s.UnregisteredSlotsSerializer,
            **errors({
                400: "INVALID_INPUT, INVALID_HUB, NOT_AUTO, LANE_NOT_SUPPORTED, TOO_MANY_SLOTS",
                503: "LOOKUP_UNAVAILABLE",
            }),
        })
    def post(self, request):
        data = parse(s.RequestCreateSerializer, request)
        route = check_places(data)
        return Response(s.UnregisteredSlotsSerializer(recommend.preview_unregistered(data, route)).data)
