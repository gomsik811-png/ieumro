"""#32 검증 전용. 서비스는 SQL 파일을 읽지 않고 조회 시점의 DB 규칙을 전달받는다."""

from pathlib import Path
import re

from .consolidation_examples import scenario_input

SEED = Path(__file__).resolve().parents[1] / "backend/dispatch/sql/0011_cargo_mixing_rules.sql"


def load_seed():
    """승민의 0011 시연용 INSERT를 읽는다. 누락·중복은 별도 규격 시험에서 확인한다."""
    sql = SEED.read_text(encoding="utf-8")
    categories, pairs = sql.split("INSERT INTO freight.cargo_compatibility(")
    labels = dict(re.findall(r"^\s*\('([A-Z0-9_]+)','([^']+)','[^']+','\w+',\d+\)", categories, re.M))
    rows = re.findall(r"\('(\w+)','(\w+)','CARGO-v1','(ALLOW|REVIEW|DENY)'\)", pairs)
    return labels, [dict(cargo_category_a=a, cargo_category_b=b, decision=d) for a, b, d in rows]


def coded_scenario(rules):
    """시나리오 6에서 주문별로 미리 지정한 코드. 실제 품명을 분류하는 코드가 아니다."""
    data = scenario_input()
    data.update(rule_version="CARGO-v1", rules=rules)
    for order in data["trip"]["orders"] + data["requests"]:
        code = "CHEMICAL" if order["request_id"] == "1065" else "AMBIENT_FOOD"
        for item in order["items"]:
            item["category_code"] = code
    return data


def pair_batch(existing_code, new_code, rules):
    """기존 1051과 추가 1061만 사용해 제3의 주문이 조합 판정에 개입하지 않게 한다."""
    data = coded_scenario(rules)
    data["trip"]["orders"] = data["trip"]["orders"][:1]
    data["requests"] = data["requests"][:1]
    data["trip"]["orders"][0]["items"][0]["category_code"] = existing_code
    data["requests"][0]["items"][0]["category_code"] = new_code
    # 쌍별 혼적 규칙 자체를 시험하기 위해 모든 품목이 요구하는 차종을 명시한다.
    # 냉장 식품/일반 차량은 별도 적합성 반례에서 검증한다.
    if "CHILLED_FOOD" in (existing_code, new_code):
        data["trip"]["vehicle_type"] = "COLD"
        for order in data["trip"]["orders"] + data["requests"]:
            order["required_type"] = "COLD"
    return data
