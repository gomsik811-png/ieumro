"""모든 오류를 {"code", "message", "reasons"?} 한 가지 모양으로 돌려준다."""

import re

from django.db import DatabaseError
from rest_framework.exceptions import APIException, ValidationError
from rest_framework.response import Response
from rest_framework.views import exception_handler as drf_handler


class Conflict(APIException):
    """요청 형식은 맞지만 지금 상태에서는 처리할 수 없을 때."""

    status_code = 409

    def __init__(self, code, message, status=409, **extra):
        super().__init__(message, code)
        self.status_code = status
        self.payload = {"code": code, "message": message, **extra}


# SQL 함수가 내는 코드 중 화면에 그대로 보여 줄 문구. 나머지는 SQL의 문구를 쓴다.
MESSAGES = {
    "STALE_REQUEST": "이미 배차되었거나 조건이 바뀐 요청입니다.",
    "OVERLAP": "이미 확정된 다른 운행과 시간이 겹칩니다.",
}
# 라이브러리의 문구 대신 화면에 보여 줄 문구
KOREAN = {
    "NO_ACTIVE_ACCOUNT": "아이디나 비밀번호가 맞지 않습니다.",
    "TOKEN_NOT_VALID": "로그인이 만료되었습니다. 다시 로그인해 주세요.",
    "THROTTLED": "요청이 너무 많습니다. 잠시 뒤 다시 시도해 주세요.",
}
SQL_CODE = re.compile(r"^([A-Z][A-Z_]+)\s*(.*)$")


def from_database(exc):
    """SQL이 RAISE EXCEPTION으로 알린 업무 규칙 위반만 409로 바꾼다. 그 밖의 DB 오류는 None."""
    cause = exc.__cause__
    state = getattr(cause, "sqlstate", None)
    if state == "23P01":  # 같은 기사·차량의 운행 시간 겹침 금지 제약
        return Conflict("OVERLAP", MESSAGES["OVERLAP"])
    if state in ("40P01", "40001"):
        return Conflict("RETRY", "다른 처리와 겹쳤습니다. 다시 시도해 주세요.")
    if state != "P0001":
        return None
    match = SQL_CODE.match(cause.diag.message_primary or "")
    if not match:
        return None
    code, text = match.groups()
    return Conflict(code, MESSAGES.get(code) or text or code)


def exception_handler(exc, context):
    if isinstance(exc, DatabaseError):
        exc = from_database(exc) or exc
    response = drf_handler(exc, context)
    if response is None:
        return None
    if isinstance(exc, Conflict):
        response.data = exc.payload
    elif isinstance(exc, ValidationError):
        response.data = {"code": "INVALID_INPUT", "message": "입력값을 확인해 주세요.", "fields": response.data}
    elif isinstance(response.data, dict) and "detail" in response.data:
        detail = response.data["detail"]
        code = response.data.get("code") or getattr(detail, "code", "ERROR")
        code = str(code).upper()
        response.data = {"code": code, "message": KOREAN.get(code, str(detail))}
    return Response(response.data, status=response.status_code, headers=dict(response.headers))
