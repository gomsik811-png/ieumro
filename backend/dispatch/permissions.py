from rest_framework.permissions import BasePermission

from .models import Driver, Shipper


def account_id(user):
    return str(user.pk)


def member(user):
    """로그인한 회원의 (역할, 화주 또는 기사)."""
    if shipper := Shipper.objects.filter(account_id=account_id(user)).first():
        return "SHIPPER", shipper
    if driver := Driver.objects.filter(account_id=account_id(user)).first():
        return "DRIVER", driver
    return None, None


class _HasRole(BasePermission):
    role = None

    def has_permission(self, request, view):
        if not request.user.is_authenticated:
            return False
        request.role, request.member = member(request.user)
        return request.role is not None and self.role in (None, request.role)


class IsMember(_HasRole):
    message = "화주나 기사로 가입한 계정이 필요합니다."


class IsShipper(_HasRole):
    role = "SHIPPER"
    message = "화주만 사용할 수 있습니다."


class IsDriver(_HasRole):
    role = "DRIVER"
    message = "기사만 사용할 수 있습니다."
