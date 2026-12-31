"""화주가 입력한 상차지·하차지 주소. 도로 거리는 카카오 길찾기로 구하고, 매칭은 가까운 거점으로 한다.

거점만 고른 요청은 lanes.py에 정해 둔 시연 구간이면 그 값을, 아니면 거점 좌표 사이의 도로 거리를 쓴다.
"""

import json
import math
import re
import urllib.error
import urllib.request
from itertools import takewhile
from typing import NamedTuple
from urllib.parse import urlencode

from django.conf import settings
from django.core.cache import cache
from django.db import connection

from .errors import Conflict
from .lanes import LANES
from .models import Hub

# 도로명(…로, …길)이나 번지. 행정구역 이름에는 숫자가 없고 '로'나 '길'로 끝나지 않는다.
STREET = re.compile(r"(로|길),?$|\d")
SIDES = ("origin", "destination")
DIRECTIONS = "https://apis-navi.kakaomobility.com/v1/directions"
CACHE_SECONDS = 6 * 60 * 60
PATH_POINTS = 300


class Route(NamedTuple):
    km: float
    minutes: int
    toll_krw: int
    path: list  # [[위도, 경도], …]


def has_address(data):
    return any(data.get(f"{side}_address") for side in SIDES)


def distance_km(lat1, lon1, lat2, lon2):
    """두 좌표의 직선거리."""
    lat1, lon1, lat2, lon2 = (math.radians(float(x)) for x in (lat1, lon1, lat2, lon2))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 2 * 6371 * math.asin(min(1, math.sqrt(h)))


def nearest_hub(lat, lon):
    """가장 가까운 거점의 번호. 너무 멀면 엉뚱한 기사에게 콜이 가므로 None이다."""
    with connection.cursor() as cursor:
        cursor.execute(
            """WITH here AS (SELECT ST_SetSRID(ST_MakePoint(%s::float8,%s::float8),4326)::geography AS spot)
               SELECT hub_id FROM hubs,here WHERE ST_DWithin(location_geog,spot,%s)
                ORDER BY ST_Distance(location_geog,spot),hub_id LIMIT 1""",
            [lon, lat, settings.HUB_RADIUS_KM * 1000],
        )
        row = cursor.fetchone()
    return row and row[0]


def fill_hubs(data):
    """주소를 입력한 쪽에 가까운 거점을 채운다. 화면이 보낸 거점은 믿지 않는다."""
    for side in SIDES:
        if data.get(f"{side}_address"):
            data[f"{side}_hub_id"] = nearest_hub(data[f"{side}_lat"], data[f"{side}_lon"])
    return data


def problem(data):
    """이 두 곳으로 기사를 찾을 수 없는 이유. 없으면 None이다."""
    for side, name in zip(SIDES, ("상차지", "하차지")):
        if data[f"{side}_hub_id"] is None:
            return Conflict(
                "PLACE_NOT_SERVED",
                f"{name} 근처에는 아직 운행하는 기사가 없습니다. 거점에서 {settings.HUB_RADIUS_KM}km 안의 주소를 입력해 주세요.",
                status=400,
            )
    if data["origin_hub_id"] == data["destination_hub_id"]:
        return Conflict("SAME_HUB", "상차지와 하차지가 같은 거점에 속합니다. 더 떨어진 곳을 입력해 주세요.", status=400)
    return None


def route_of(data):
    """두 곳 사이의 도로 경로. 거리를 정해 둔 시연 구간의 거점끼리면 None이고, 그 거리를 쓰게 한다."""
    if not has_address(data) and (data["origin_hub_id"], data["destination_hub_id"]) in LANES:
        return None
    hubs = Hub.objects.in_bulk([data[f"{side}_hub_id"] for side in SIDES if not data.get(f"{side}_address")])
    points = []
    for side in SIDES:
        if data.get(f"{side}_address"):
            points.append((data[f"{side}_lat"], data[f"{side}_lon"]))
            continue
        hub = hubs.get(data[f"{side}_hub_id"])
        if hub is None:
            raise Conflict("INVALID_HUB", "상차지와 하차지를 확인해 주세요.", status=400)
        if hub.lat is None or hub.lon is None:
            message = f"{hub.name}은(는) 위치가 등록되지 않아 거리를 구할 수 없습니다. 다른 거점이나 주소를 골라 주세요."
            raise Conflict("LANE_NOT_SUPPORTED", message, status=400)
        points.append((hub.lat, hub.lon))
    return road(*points)


def road(start, end):
    """두 좌표 사이의 도로 경로. 견적, 후보 조회, 등록에서 같은 값을 쓰도록 잠시 보관한다."""
    spots = [",".join(f"{float(value):.5f}" for value in (lon, lat)) for lat, lon in (start, end)]
    key = "road:" + ":".join(spots).replace(",", "_")
    if (found := cache.get(key)) is None:
        found = _parse(_fetch(*spots))
        cache.set(key, found, CACHE_SECONDS)
    return found


def _unavailable(cause=None):
    error = Conflict("ROUTE_UNAVAILABLE", "도로 거리를 확인하지 못했습니다. 잠시 뒤 다시 시도해 주세요.", status=503)
    error.__cause__ = cause
    return error


def _fetch(origin, destination):
    if not settings.KAKAO_REST_KEY:
        raise _unavailable()
    query = urlencode({"origin": origin, "destination": destination, "priority": "RECOMMEND", "car_fuel": "DIESEL"})
    request = urllib.request.Request(
        f"{DIRECTIONS}?{query}", headers={"Authorization": f"KakaoAK {settings.KAKAO_REST_KEY}"}
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return json.load(response)
    except (OSError, ValueError) as exc:  # HTTP 오류와 시간 초과도 OSError다.
        raise _unavailable(exc) from exc


def _parse(body):
    try:
        found = body["routes"][0]
        if found["result_code"] != 0:
            raise Conflict("ROUTE_NOT_FOUND", "두 곳을 잇는 도로를 찾지 못했습니다. 주소를 확인해 주세요.", status=400)
        summary = found["summary"]
        flat = [n for section in found["sections"] for way in section["roads"] for n in way["vertexes"]]
        path = [[lat, lon] for lon, lat in zip(flat[::2], flat[1::2])]
        step = max(1, math.ceil(len(path) / PATH_POINTS))
        return Route(
            km=round(summary["distance"] / 1000, 1),
            minutes=math.ceil(summary["duration"] / 60),
            toll_krw=summary["fare"]["toll"],
            path=path[:-1:step] + path[-1:],
        )
    except (KeyError, IndexError, TypeError) as exc:
        raise _unavailable(exc) from exc


def point(revision, side):
    """(위도, 경도). 입력한 주소가 없으면 거점의 좌표다."""
    if getattr(revision, f"{side}_address"):
        return getattr(revision, f"{side}_lat"), getattr(revision, f"{side}_lon")
    hub = getattr(revision, f"{side}_hub")
    return hub.lat, hub.lon


def path_of(revision):
    """지도에 그릴 경로. 지도 때문에 운송 화면이 실패하지 않게, 구하지 못하면 빈 목록이다."""
    return path_between(point(revision, "origin"), point(revision, "destination"))


def path_between(start, end):
    if None in (*start, *end):
        return []
    try:
        return road(start, end).path
    except Conflict:
        return []


def city(address):
    """노선 표지판에 쓸 짧은 이름. '대전광역시 대덕구 …'는 대전, '경기도 용인시 …'는 용인."""
    words = address.split()
    for ending in ("특별자치시", "특별시", "광역시"):
        if words[0].endswith(ending):
            return words[0].removesuffix(ending)
    name = words[1] if len(words) > 1 else words[0]
    return name[:-1] if len(name) > 2 and name[-1] in "시군" else name


def area(revision, side):
    if address := getattr(revision, f"{side}_address"):
        return city(address)
    hub = getattr(revision, f"{side}_hub")
    return hub.area or hub.name


def rough(address):
    """배차 전 기사에게 보여 줄 주소. 도로명부터 뒤는 모두 뺀다. 구나 면이 없는 주소도 있어 단어 수로 자르지 않는다."""
    return " ".join(takewhile(lambda word: not STREET.search(word), address.split()))
