from django.urls import path
from drf_spectacular.utils import extend_schema, extend_schema_view
from rest_framework_simplejwt.serializers import TokenObtainPairSerializer, TokenRefreshSerializer
from rest_framework_simplejwt.views import TokenObtainPairView, TokenRefreshView

from . import address_popup
from . import views as v

login = extend_schema_view(
    post=extend_schema(
        tags=["회원"],
        summary="로그인",
        responses={200: TokenObtainPairSerializer, **v.errors({400: "INVALID_INPUT", 401: "NO_ACTIVE_ACCOUNT"})},
    )
)(TokenObtainPairView)
refresh = extend_schema_view(
    post=extend_schema(
        tags=["회원"],
        summary="토큰 갱신",
        responses={200: TokenRefreshSerializer, **v.errors({400: "INVALID_INPUT", 401: "TOKEN_NOT_VALID: 만료됐거나 이미 쓴 토큰"})},
    )
)(TokenRefreshView)

urlpatterns = [
    path("auth/signup/", v.SignupView.as_view()),
    path("auth/username-check/", v.UsernameCheckView.as_view()),
    path("auth/login/", login.as_view()),
    path("auth/refresh/", refresh.as_view()),
    path("auth/logout/", v.LogoutView.as_view()),
    path("me/", v.MeView.as_view()),
    path("hubs/", v.HubListView.as_view()),
    path("hubs/path/", v.HubPathView.as_view()),
    path("address/chosen/", address_popup.chosen),
    path("routes/preview/", v.RoutePreviewView.as_view()),
    path("cargo-categories/", v.CargoCategoryListView.as_view()),
    path("requests/", v.RequestListView.as_view()),
    path("requests/fare/compare/", v.FareCompareView.as_view()),
    path("requests/fare/preview/", v.FarePreviewView.as_view()),
    path("requests/slots/preview/", v.RequestSlotsPreviewView.as_view()),
    path("requests/<str:request_id>/", v.RequestDetailView.as_view()),
    path("requests/<str:request_id>/slots/", v.RequestSlotsView.as_view()),
    path("requests/<str:request_id>/waiting/", v.WaitingView.as_view()),
    path("requests/<str:request_id>/matchings/", v.RequestMatchingView.as_view()),
    path("requests/<str:request_id>/cancel/", v.RequestCancelView.as_view()),
    path("requests/<str:request_id>/receiver/", v.ReceiverView.as_view()),
    path("requests/<str:request_id>/receiver-messages/", v.ReceiverMessageView.as_view()),
    path("driver/me/", v.DriverMeView.as_view()),
    path("driver/location-consent/", v.LocationConsentView.as_view()),
    path("vehicle-codes/", v.VehicleCodeListView.as_view()),
    path("driver/vehicles/", v.DriverVehicleListView.as_view()),
    path("driver/vehicles/<str:vehicle_id>/", v.DriverVehicleDetailView.as_view()),
    path("driver/availability/", v.AvailabilityView.as_view()),
    path("driver/availability/<str:availability_id>/", v.AvailabilityDetailView.as_view()),
    path("regions/", v.RegionListView.as_view()),
    path("driver/preferred-regions/", v.PreferredRegionView.as_view()),
    path("trips/<str:trip_id>/add-ons/", v.AddOnView.as_view()),
    path("offers/", v.OfferListView.as_view()),
    path("offers/<str:offer_id>/respond/", v.OfferRespondView.as_view()),
    path("calls/", v.CallListView.as_view()),
    path("calls/<str:request_id>/accept/", v.CallAcceptView.as_view()),
    path("assignments/", v.AssignmentListView.as_view()),
    path("assignments/<str:assignment_id>/", v.AssignmentDetailView.as_view()),
    path("assignments/<str:assignment_id>/status/", v.AssignmentStatusView.as_view()),
    path("assignments/<str:assignment_id>/location/", v.AssignmentLocationView.as_view()),
    path("assignments/<str:assignment_id>/arrive/", v.ArriveView.as_view()),
    path("assignments/<str:assignment_id>/receipt-code/send/", v.ReceiptCodeSendView.as_view()),
    path("assignments/<str:assignment_id>/receipt-code/verify/", v.ReceiptCodeVerifyView.as_view()),
    path("assignments/<str:assignment_id>/receipt-exception/", v.ReceiptExceptionView.as_view()),
    path("assignments/<str:assignment_id>/receipt-exception/decide/", v.ReceiptExceptionDecideView.as_view()),
    path("assignments/<str:assignment_id>/proofs/", v.ProofListView.as_view()),
    path("assignments/<str:assignment_id>/proofs/<str:proof_id>/", v.ProofImageView.as_view()),
    path("assignments/<str:assignment_id>/fare-items/", v.FareItemListView.as_view()),
    path("fare-items/<str:fare_item_id>/decide/", v.FareItemDecideView.as_view()),
    path("assignments/<str:assignment_id>/contract/", v.ContractView.as_view()),
    path("assignments/<str:assignment_id>/contract/sign/", v.ContractSignView.as_view()),
    path("assignments/<str:assignment_id>/settlement/", v.SettlementView.as_view()),
    path("assignments/<str:assignment_id>/payments/", v.PaymentView.as_view()),
]
