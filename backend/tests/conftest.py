from datetime import timedelta

import pytest
from django.core.management import call_command
from django.db import connection
from django.utils import timezone
from rest_framework.test import APIClient

PASSWORD = "test-only-pass-9x"


@pytest.fixture(autouse=True)
def demo(transactional_db, settings):
    """시험마다 시연 자료를 새로 넣는다. 지연 제약과 동시 수락을 보려고 실제로 커밋한다."""
    settings.DATA_MODE = "DEMO"
    settings.DEMO_PASSWORD = PASSWORD
    settings.KAKAO_REST_KEY = ""  # 개발 PC의 키로 실제 길찾기를 부르지 않는다.
    settings.PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
    day = timezone.localdate() + timedelta(days=1)
    call_command("seed_demo", reset=True, date=day, verbosity=0)
    return day


@pytest.fixture
def login():
    def _login(username):
        client = APIClient()
        response = client.post("/api/auth/login/", {"username": username, "password": PASSWORD}, format="json")
        assert response.status_code == 200, response.data
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {response.data['access']}")
        client.default_format = "json"
        client.refresh = response.data["refresh"]
        return client

    return _login


@pytest.fixture
def scalar():
    def _scalar(sql, *params):
        with connection.cursor() as cursor:
            cursor.execute(sql, params)
            return cursor.fetchone()[0]

    return _scalar
