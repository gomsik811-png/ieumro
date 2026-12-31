"""최초·혼적 배차에서 공통으로 적용하는 화물 종류와 차량 구분 조건.

온도 제어 능력의 상세 기준과 특별 운송 자격은 합의 전이므로 추정하지 않는다.
등록된 코드만 사용한다. 품명 문자열을 화물 코드로 분류하지 않는다.
"""


def vehicle_type_matches(required_type, category_codes=(), *, vehicle_type=None):
    """요청 자체의 차종 선택과, 후보 차량이 요청의 차종과 일치하는지 검사한다.

    냉장 식품(CHILLED_FOOD)은 COLD를 명시한 요청에만 허용한다.
    상온 화물을 냉장차로 대신 배차할지는 미합의이므로 기존 차종 일치 정책을 유지한다.
    미분류 화물은 기존 요청 차종을 검사하며, 새 안전성을 보장한다는 의미는 아니다.
    """
    return (
        ("CHILLED_FOOD" not in category_codes or required_type == "COLD")
        and (vehicle_type is None or required_type == vehicle_type)
    )
