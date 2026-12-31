"""화주가 참고할 시장 운임. 견적 조회로 요청, 계약, 정산을 변경하지 않는다."""

from django.conf import settings

from model import fare
from model.cargo_vehicle import vehicle_type_matches
from . import lanes

# 실제 적재 가능한 중량은 배차 시 vehicles.capacity_kg로 다시 확인한다.
NOMINAL_KG = {"T1": 1000, "T1_4": 1400, "T2_5": 2500, "T3_5": 3500, "T5": 5000, "T11": 11000}


def preview(data, route=None):
    """route는 화주가 입력한 주소 사이의 도로 경로다. 없으면 시연 구간 거리를 쓴다."""
    lane = None
    if route is None and settings.DATA_MODE == "DEMO":
        lane = lanes.LANES.get((data["origin_hub_id"], data["destination_hub_id"]))
    km = route.km if route else lane[0] if lane else None
    category = data.get("category_code")
    vehicle = data["required_type"]
    tonnage = data["tonnage_class"]
    base = dict(route_km=km, distance_source="KAKAO" if route else "DEMO" if lane else "PENDING")

    def unavailable(code, message):
        return dict(base, status=code, message=message, model_version=fare.VERSION, price_month=fare.MONTH,
                    estimate_krw=None, mae_krw=None, sample_count=0, vehicle_label=None)

    if not vehicle_type_matches(vehicle, [category]):
        # 운임 자료 부재와 실제 차종 조건 불일치는 다른 상태다.
        return unavailable("CARGO_VEHICLE_MISMATCH", "냉장 식품은 냉장 차량을 선택해 주세요.")
    if km is None:
        return unavailable("ROUTE_PENDING", "경로 확인 대기 중입니다. 도로 거리를 확인한 뒤 조회하세요.")
    if category in ("FROZEN_FOOD", "HAZARDOUS", "CHEMICAL"):
        return unavailable("UNSUPPORTED_CARGO", "특수 운송 조건과 비용을 따로 확인해야 하는 화물입니다.")
    if tonnage in NOMINAL_KG and data["weight_kg"] > NOMINAL_KG[tonnage]:
        if vehicle == "COLD":
            return unavailable("WEIGHT_OUT_OF_RANGE", "냉장 차량은 1톤 탑차까지만 운임을 비교할 수 있습니다.")
        if data["body_type"] == "BOX" or data["weight_kg"] > max(NOMINAL_KG.values()):
            return unavailable("WEIGHT_OUT_OF_RANGE", "이 중량에 맞는 같은 적재함 형태의 운임 자료가 없습니다.")
        return unavailable("WEIGHT_OUT_OF_RANGE", "화물 중량이 비교용 톤급보다 큽니다. 더 큰 톤급을 골라 주세요.")
    quote = fare.quote_fare(road_km=km, vehicle_type=vehicle,
                            body_type=data["body_type"], tonnage_class=tonnage)
    # 원본 모델의 1원 단위 예측과 오차는 유지한다. 화주 참고값에만 100원 단위 반올림.
    # 정수 원 단위에서 정확히 50원인 경계는 올린다(Python round의 짝수 반올림을 피한다).
    if quote["status"] == "OK":
        quote = {**quote, "estimate_krw": ((quote["estimate_krw"] + 50) // 100) * 100}
    return dict(base, **quote)
