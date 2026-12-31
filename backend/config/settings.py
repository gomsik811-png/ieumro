import sys
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

import environ

BASE_DIR = Path(__file__).resolve().parent.parent
# 저장소 최상위의 model/(김명현의 추천 모듈)을 불러온다.
sys.path.append(str(BASE_DIR.parent))
env = environ.Env(DEBUG=(bool, False), DATA_MODE=(str, "DEMO"), DEMO_PASSWORD=(str, ""))
environ.Env.read_env(BASE_DIR / ".env")

# 이전 배포에서 순서를 건너뛴 이력을 확인한 운행만 지정한다. 각 항목은 모드:운행번호:확정차수.
TRIP_HISTORY_RECOVERY = env.list("TRIP_HISTORY_RECOVERY", default=[])
SECRET_KEY = env("SECRET_KEY")
DEBUG = env("DEBUG")
ALLOWED_HOSTS = env.list("ALLOWED_HOSTS", default=[])
CORS_ALLOWED_ORIGINS = env.list("CORS_ALLOWED_ORIGINS", default=[])
# 화면이 휴대폰 시계 대신 서버 시각으로 남은 시간을 계산한다.
CORS_EXPOSE_HEADERS = ["Date"]

INSTALLED_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "corsheaders",
    "rest_framework",
    "rest_framework_simplejwt.token_blacklist",
    "drf_spectacular",
    "dispatch",
]
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "corsheaders.middleware.CorsMiddleware",
    "django.middleware.common.CommonMiddleware",
]
ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"
TEMPLATES = [{"BACKEND": "django.template.backends.django.DjangoTemplates", "APP_DIRS": True}]

# 업무 테이블은 freight 스키마에, Django 회원과 토큰 테이블은 public 스키마에 둔다.
DATABASES = {"default": env.db("DATABASE_URL")}
DATABASES["default"].setdefault("OPTIONS", {})["options"] = "-c search_path=public,freight"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "ko-kr"
TIME_ZONE = "Asia/Seoul"
USE_TZ = True

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": ["rest_framework_simplejwt.authentication.JWTAuthentication"],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
    "DEFAULT_PARSER_CLASSES": ["rest_framework.parsers.JSONParser"],
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    "EXCEPTION_HANDLER": "dispatch.errors.exception_handler",
    # 가입된 아이디를 대량으로 알아내지 못하게 한다. 접속 주소마다 센다.
    "DEFAULT_THROTTLE_RATES": {"username_check": "30/min"},
}
SIMPLE_JWT = {
    "ACCESS_TOKEN_LIFETIME": timedelta(minutes=30),
    "REFRESH_TOKEN_LIFETIME": timedelta(days=7),
    "ROTATE_REFRESH_TOKENS": True,
    "BLACKLIST_AFTER_ROTATION": True,
    # 서버 시계가 조금 뒤로 보정돼도 방금 발급한 토큰을 '아직 유효하지 않음'으로 거절하지 않는다.
    "LEEWAY": timedelta(seconds=10),
}
SPECTACULAR_SETTINGS = {
    "TITLE": "이음로 API",
    "DESCRIPTION": (
        "기본 배차콜 API. 주문, 기사, 운임은 모두 시연용 가상 값입니다.\n\n"
        "오류는 `code`와 `message`로 옵니다. 입력 오류(400 `INVALID_INPUT`)에는 칸별 문구인 `fields`가 더 붙습니다. "
        "API마다 적지 않은 공통 오류: 401 `NOT_AUTHENTICATED`, `TOKEN_NOT_VALID`(로그인), "
        "403 `PERMISSION_DENIED`(다른 역할), 409 `RETRY`(다른 처리와 겹침)."
    ),
    "VERSION": "0.1.0",
    "SERVE_INCLUDE_SCHEMA": False,
    "ENUM_NAME_OVERRIDES": {
        "VehicleTypeEnum": "dispatch.serializers.VEHICLE_TYPES",
        "RoleEnum": "dispatch.serializers.ROLES",
    },
    "SERVE_PERMISSIONS": ["rest_framework.permissions.AllowAny"],
}

# DEBUG=false이면 Django가 500 오류의 원인을 기록하지 않는다. 서버에서도 journalctl로 볼 수 있게 남긴다.
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"stderr": {"class": "logging.StreamHandler"}},
    "loggers": {"django": {"handlers": ["stderr"], "level": "INFO"}},
}

# 인수증 사진. 웹 서버가 직접 내보내지 않고 권한을 확인하는 API로만 보여 준다.
MEDIA_ROOT = env("MEDIA_ROOT", default=str(BASE_DIR / "media"))

# 콜 작업자가 마지막 성공 시각과 연속 실패 횟수를 적는 파일. check_offers가 읽는다.
OFFER_WORKER_STATE = env("OFFER_WORKER_STATE", default=str(BASE_DIR / ".offer-worker.json"))
# 콜 작업자에 문제가 생기면 알릴 Discord 웹훅 주소. 비어 있으면 알리지 않는다. 아는 사람은 누구나 글을 쓸 수 있는 비밀값이다.
ALERT_WEBHOOK_URL = env("ALERT_WEBHOOK_URL", default="")

DATA_MODE = env("DATA_MODE")
# 합성 응답으로 학습한 순위는 시연에서만 허용한다. 변경 시 서버와 콜 작업자를 함께 재시작한다.
DRIVER_MODEL_ENABLED = env.bool("DRIVER_MODEL_ENABLED", default=True)
DEMO_PASSWORD = env("DEMO_PASSWORD")
# 카카오 길찾기(도로 거리와 시간). 비어 있으면 주소로 등록할 수 없고 거점만 고를 수 있다.
KAKAO_REST_KEY = env("KAKAO_REST_KEY", default="")
# 입력한 주소에서 이보다 먼 거점에는 연결하지 않는다.
HUB_RADIUS_KM = 20
# 기획서 7장의 제안 거리와 17장의 만료 시간(10분은 제안 값)
MAX_DEADHEAD_KM = 30
# 차량 적재 부피 중 실제로 쓸 수 있는 비율(#31). DB는 100%를 최종 한도로 지킨다.
VOLUME_FILL_RATE = Decimal("0.8")
OFFER_EXPIRES_MIN = 10
# 혼적 규칙(cargo_compatibility)의 버전
CARGO_RULE_VERSION = "CARGO-v1"
# 화주 결제액에 더하는 중개 수수료율. 팀에서 정하기 전까지 화면 예시인 5%를 쓴다.
PLATFORM_FEE_RATE = Decimal(env("PLATFORM_FEE_RATE", default="0.05")).quantize(Decimal("0.0001"))
