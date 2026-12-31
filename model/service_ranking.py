"""공개 등급과 안전 검사는 그대로 두고 적격자만 같은 등급 안에서 정렬한다."""

import math
from decimal import Decimal

from . import driver_model

REASONS = {
    "MISSING_FEATURE": "일부 추천 입력이 없어 이 시간대 전체에 기본 점수식을 사용했습니다.",
    "OUT_OF_DOMAIN": "학습 범위를 벗어난 조건이 있어 이 시간대 전체에 기본 점수식을 사용했습니다.",
    "MODEL_UNAVAILABLE": "모델을 불러오지 못해 기본 점수식을 사용했습니다.",
    "SCORE_UNAVAILABLE": "기본 점수를 계산할 수 없어 거리순으로 정렬했습니다.",
    "DISABLED": "이 환경에서는 기본 점수식을 사용합니다.",
}


def _estimates(candidates, route_km, fare_krw):
    if route_km is None or fare_krw is None:
        raise driver_model.DriverModelError("MISSING_FEATURE")
    if type(route_km) not in (int, float, Decimal) or type(fare_krw) is not int:
        raise driver_model.DriverModelError("OUT_OF_DOMAIN")
    try:
        km = float(route_km)
        if not math.isfinite(km) or km <= 0:
            raise ValueError()
        rate = fare_krw / km
    except (ArithmeticError, ValueError):
        raise driver_model.DriverModelError("OUT_OF_DOMAIN") from None
    scores = {}
    for item in candidates:
        snapshot = item["feature_snapshot"]
        weight = snapshot.get("weight_kg")
        capacity = snapshot.get("capacity_kg")
        # 입력 계약은 양의 int4 중량이다. 과거/손상된 추론 특성이 들어와도
        # 이미 검증한 후보의 기본 순서를 유지하고 적격성·공개 등급을 바꾸지 않는다.
        if weight is None or capacity is None:
            raise driver_model.DriverModelError("MISSING_FEATURE")
        if any(type(n) is not int or not 0 < n <= 2_147_483_647 for n in (weight, capacity)):
            raise driver_model.DriverModelError("OUT_OF_DOMAIN")
        value = driver_model.predict_driver(
            distance_km=item.get("deadhead_km"), fee_per_km=rate, slack_min=snapshot.get("slack_min"),
            load_ratio=weight / capacity,
            preference=item.get("prefers_destination"),
        )
        if type(value) not in (int, float) or not 0 <= value <= 100:
            raise driver_model.DriverModelError("MODEL_UNAVAILABLE")
        scores[item["driver_id"]] = value
    return scores


def rank_for_service(result, *, route_km, fare_krw, enabled):
    """시각 하나의 전 후보를 계산한 뒤에만 순위를 바꾼다. 등급, 점수 내역, 발송 대상은 불변."""
    run = result["run"]
    candidates = [c for c in result["candidates"] if c["eligible"]]
    if not candidates:
        return
    reason = run["fallback_reason"]
    scores = {}
    if run["policy"] == "SCORE":
        if not enabled or run["data_mode"] != "DEMO":
            reason = "DISABLED"
        else:
            try:
                scores = _estimates(candidates, route_km, fare_krw)
            except driver_model.DriverModelError as exc:
                reason = exc.code
    if scores:
        candidates.sort(key=lambda c: (c["grade"], -scores[c["driver_id"]], c["deadhead_km"], c["driver_id"]))
    for rank, item in enumerate(candidates, 1):
        item["feature_snapshot"]["ranking"] = {
            "source": "MODEL" if scores else run["policy"],
            "model_version": driver_model.MODEL_VERSION if scores else run["model_version"],
            "score": scores.get(item["driver_id"], item["score"]),
            "fallback_reason": reason,
            "baseline_rank": item["rank"],
            "route_km": float(route_km) if scores else None,
        }
        item["rank"] = rank
    result["candidates"] = candidates + [c for c in result["candidates"] if not c["eligible"]]


def public_ranking(result):
    """근무·선호·기사 식별자를 화주에게 보내지 않는다."""
    if not result["run"]["eligible_count"]:
        return None
    first = result["candidates"][0]
    decision = first["feature_snapshot"].get("ranking")
    if decision is None:
        return None
    reasons = {
        "MODEL": ["공차 거리·운임 단가·시간 여유·적재율·선호 반영", "같은 공개 등급 안에서 비교"],
        "SCORE": ["운행 상태와 상차지 거리, 시간 여유 등을 반영"],
        "DISTANCE": ["상차지까지 가까운 순서"],
    }
    return {
        "source": decision["source"], "model_version": decision["model_version"],
        "score": decision["score"], "reasons": reasons[decision["source"]],
        "fallback_reason": REASONS.get(decision["fallback_reason"]),
    }


def order_active_offers(offer_ids, rankings):
    """전체가 같은 모델로 평가된 공개 콜만 지수순. 과거 기록·대체 결과와 척도를 섞지 않는다."""
    for key in offer_ids:
        record = rankings.get(key)
        if (not isinstance(record, dict) or record.get("source") != "MODEL"
                or record.get("model_version") != driver_model.MODEL_VERSION
                or type(record.get("score")) not in (int, float) or not 0 <= record["score"] <= 100):
            return offer_ids
    return sorted(offer_ids, key=lambda key: -rankings[key]["score"])
