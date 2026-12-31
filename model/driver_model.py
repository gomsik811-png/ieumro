"""적격 후보의 순위 실험 전용. 기사 한 명의 실제 수락 확률을 추정하지 않는다."""
import hashlib
import json
import math
from functools import lru_cache
from pathlib import Path

MODEL_VERSION = "driver-logit-sim-v1"
ARTIFACT = Path(__file__).parent / "artifacts" / "driver_logit.json"
FEATURES = ("distance_km", "fee_per_km", "short_slack", "heavy_load", "preference")


class DriverModelError(ValueError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def _valid_number(value, low, high):
    return type(value) in (float, int) and low <= value <= high and math.isfinite(value)


def _digest(model):
    data = json.dumps(model, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(data.encode()).hexdigest()


@lru_cache(maxsize=1)
def _load(path):
    """고정된 배포본만 읽는다. 교체할 때 서비스 재시작이 필요하다."""
    try:
        with path.open("rb") as stream:
            raw = stream.read(4097)
        if len(raw) > 4096:
            raise ValueError()
        doc = json.loads(raw)
        model = doc["model"]
        weights = model["weights"]
        signs = (-1, 1, -1, -1, 1)
        if not (
            doc["sha256"] == _digest(model)
            and model["version"] == MODEL_VERSION
            and model["features"] == list(FEATURES)
            and model["synthetic"] is True
            and _valid_number(model["intercept"], -30, 30)
            and _valid_number(model["slack_cut"], 1, 240)
            and _valid_number(model["load_cut"], 1 / 3, 1)
            and isinstance(weights, list) and len(weights) == len(FEATURES)
            and all(_valid_number(w, -10, 10) and w * sign > 0 for w, sign in zip(weights, signs))
            and weights[1] < 0.02
        ):
            raise ValueError()
        return model
    except (OSError, KeyError, TypeError, ValueError, RecursionError, OverflowError):
        raise DriverModelError("MODEL_UNAVAILABLE") from None


def predict_driver(*, distance_km, fee_per_km, slack_min, load_ratio, preference):
    """합성 응답으로 학습한 0~100점. 적격성·공개 등급·수락을 결정하지 않는다.

    거리와 단가는 각각 상차지까지의 공차 거리와 본운송 km당 계약 운임이다.
    여유는 하차 후 근무 종료·납품 마감·예약 이동 중 가장 촉박한 값이다.
    한 명이라도 계산할 수 없으면 호출부에서 묶음 전체를 점수식으로 복원한다.
    """
    values = (distance_km, fee_per_km, slack_min, load_ratio)
    if preference is None or any(v is None for v in values):
        raise DriverModelError("MISSING_FEATURE")
    if not (type(preference) is bool and _valid_number(distance_km, 1, 30)
            and _valid_number(fee_per_km, 900, 2200)
            and type(slack_min) is int and 0 <= slack_min <= 240
            and _valid_number(load_ratio, 1 / 3, 1)):
        raise DriverModelError("OUT_OF_DOMAIN")
    m = _load(ARTIFACT)
    x = (distance_km, fee_per_km, slack_min < m["slack_cut"],
         load_ratio > m["load_cut"], preference)
    z = m["intercept"] + sum(w * v for w, v in zip(m["weights"], x, strict=True))
    return round(100 / (1 + math.exp(-z)), 4)
