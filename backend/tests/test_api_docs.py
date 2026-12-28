"""API 문서(/api/docs/)가 실제 응답과 맞는지. 화면은 이 정의로 타입을 만든다."""

import re

import pytest
from drf_spectacular.generators import SchemaGenerator

from dispatch.serializers import ContractTermsSerializer

from .test_dispatch import ACCEPT, at, new_request

METHODS = {"get", "post", "patch", "put", "delete"}


@pytest.fixture(scope="module")
def spec():
    return SchemaGenerator().get_schema(request=None, public=True)


def test_every_error_names_its_codes(spec):
    for path, item in spec["paths"].items():
        for method in METHODS & set(item):
            operation = item[method]
            errors = {k: v for k, v in operation["responses"].items() if k[0] in "45" and k != "422"}
            assert all(re.match(r"[A-Z]+(_[A-Z]+)*\b", v.get("description", "")) for v in errors.values()), (path, errors)
            if "requestBody" in operation:
                assert "400" in errors, (method, path)
            if "{" in path:
                assert "404" in errors, (method, path)


def keys(value):
    if isinstance(value, dict):
        return {k: keys(v) for k, v in value.items()}
    return [keys(v) for v in value] if isinstance(value, list) else None


@pytest.mark.parametrize("filled", [False, True])
def test_contract_terms_match_the_docs(login, demo, spec, filled):
    """SQL이 만든 계약 조건과 문서의 항목이 하나도 다르지 않다."""
    d3, url = login("d3"), ACCEPT
    if filled:
        extra = {"category_code": "PRODUCE", "length_cm": 100, "width_cm": 80, "height_cm": 50}
        extra["delivery_deadline_at"] = at(demo, 18).isoformat()
        url = f"/api/calls/{new_request(login('shipper'), demo, **extra).data['request_id']}/accept/"
    assignment_id = d3.post(url).data["assignment_id"]
    terms = d3.get(f"/api/assignments/{assignment_id}/contract/").data["terms"]
    form = ContractTermsSerializer(data=terms)
    assert form.is_valid(), form.errors
    assert keys(form.to_representation(form.validated_data)) == keys(terms)
    assert spec["components"]["schemas"]["Contract"]["properties"]["terms"]["allOf"] == [
        {"$ref": "#/components/schemas/ContractTerms"}
    ]
