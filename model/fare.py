"""2026년 11월 APC 시장 예상 운임 참고값. 계약 운임을 결정하지 않는다."""
from bisect import bisect_right
from decimal import Decimal
from functools import lru_cache
import hashlib
import json
import math
from pathlib import Path

VERSION = "fare-v1"
MONTH = "2026-11"
ARTIFACT = Path(__file__).with_name("artifacts") / "fare-v1.json"

# 0015_vehicle_types.sql과 실제 학습 자료의 교집합. 화물 무게로 톤급을 추정하지 않는다.
_TONS = {"T1": "1톤", "T1_4": "1.4톤", "T2_5": "2.5톤",
         "T3_5": "3.5톤", "T5": "5톤", "T11": "11톤"}
VEHICLES = {
    ("DRY", body, code): f"{ton} {name}"
    for code, ton in _TONS.items()
    for body, name in [("CARGO", "카고"), ("WING", "윙바디")]
}
VEHICLES.update({("DRY", "BOX", "T1"): "1톤 탑", ("COLD", "BOX", "T1"): "1톤 냉장탑"})


def supported_vehicles() -> list[dict]:
    return [
        dict(vehicle_type=v, body_type=b, tonnage_class=t, vehicle_label=label)
        for (v, b, t), label in VEHICLES.items()
    ]


def _digest(data):
    # Detect accidental modifications, not a signature. Load only the bundled file.
    encoded = json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(encoded.encode()).hexdigest()


def _unique_object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate JSON key")
    return result


def _number(value, maximum):
    return type(value) in (float, int) and 0 < value <= maximum and math.isfinite(value)


@lru_cache(maxsize=1)
def _parse(raw: bytes) -> dict:
    # Cache by bytes rather than path so a replaced or damaged artifact is rechecked.
    root = json.loads(raw.decode("utf8"), object_pairs_hook=_unique_object)
    if not isinstance(root, dict) or root.pop("sha256", None) != _digest(root):
        raise ValueError("invalid fare checksum")
    if (set(root) != {"version", "month", "vehicles"}
            or root["version"] != VERSION or root["month"] != MONTH):
        raise ValueError("invalid fare model version")
    models = root["vehicles"]
    if not isinstance(models, dict) or set(models) != set(VEHICLES.values()):
        raise ValueError("invalid vehicle list")
    for item in models.values():
        if (not isinstance(item, dict) or set(item) != {"km", "krw", "count", "mae"}
                or type(item["count"]) is not int or not 1 <= item["count"] <= 5525
                or type(item["mae"]) is not int or not 0 < item["mae"] <= 2_000_000):
            raise ValueError("invalid validation record")
        x, y = item["km"], item["krw"]
        if (not isinstance(x, list) or not isinstance(y, list)
                or not 2 <= len(x) == len(y) <= 100
                or not all(_number(k, 510) for k in x)
                or not all(_number(v, 2_000_000) and v >= 1 for v in y)
                or any(a >= b for a, b in zip(x, x[1:]))
                or any(a > b for a, b in zip(y, y[1:]))):
            raise ValueError("invalid fare curve")
    return models


def quote_fare(*, road_km, vehicle_type, body_type, tonnage_class) -> dict:
    """도로 조회 성공 거리(km)와 차량 코드로 1건을 추정한다. 실패 시 금액은 null."""
    result = dict(model_version=VERSION, price_month=MONTH, vehicle_label=None,
                  estimate_krw=None, mae_krw=None, sample_count=0)

    def reply(status, message):
        return dict(result, status=status, message=message)

    if road_km is None:
        return reply("ROUTE_PENDING", "경로 확인 대기 중입니다. 도로 거리를 확인한 뒤 다시 조회하세요.")
    if type(road_km) not in (int, float, Decimal):
        return reply("INVALID_INPUT", "도로 거리는 km 단위 숫자로 입력하세요.")
    try:
        km = float(road_km)
    except (ValueError, OverflowError):
        km = math.nan
    codes = (vehicle_type, body_type, tonnage_class)
    if (not math.isfinite(km) or km <= 0 or
            any(code is not None and type(code) is not str for code in codes)):
        return reply("INVALID_INPUT", "도로 거리와 차량 분류를 확인하세요.")
    label = VEHICLES.get(codes)
    if not label:
        return reply("UNSUPPORTED_VEHICLE", "이 차종·적재함·톤급 조합의 운임 자료가 없습니다.")
    result["vehicle_label"] = label
    try:
        with ARTIFACT.open("rb") as stream:
            raw = stream.read(65537)
        if len(raw) > 65536:
            raise ValueError("oversized model")
        model = _parse(raw)[label]
    except (OSError, ValueError, RecursionError):
        return reply("MODEL_UNAVAILABLE", "운임 모델을 확인할 수 없습니다. 잠시 후 다시 조회하세요.")
    x, y = model["km"], model["krw"]
    if isinstance(road_km, Decimal):
        within = Decimal(str(x[0])) <= road_km <= Decimal(str(x[-1]))
    else:
        within = x[0] <= km <= x[-1]
    if not within:
        return reply("OUT_OF_RANGE", f"학습 자료의 도로 거리 범위({x[0]}~{x[-1]}km)를 벗어났습니다.")
    i = min(bisect_right(x, km), len(x)-1)
    frac = (km - x[i-1]) / (x[i] - x[i-1])
    result.update(estimate_krw=round(y[i-1] + frac * (y[i] - y[i-1])),
                  mae_krw=model["mae"], sample_count=model["count"])
    return reply("OK", "2026년 11월 APC 시장 예상 운임입니다. 실제 계약액과 다를 수 있으며 오차는 해당 차종의 지역 분리 검증 평균입니다.")
