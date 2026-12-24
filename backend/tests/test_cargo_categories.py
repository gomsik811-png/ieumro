"""화물 종류 코드표와 혼적 규칙(이슈 #32)."""

from collections import Counter
from itertools import combinations_with_replacement
from pathlib import Path

import pytest
from django.core.management import call_command
from django.db import IntegrityError, connection, transaction
from django.db.models import Q

from dispatch.management.commands import seed_demo
from dispatch.models import CargoCategory, CargoItem

from .test_cargo_volume_db import execute, register

SQL = Path(seed_demo.__file__).resolve().parents[2] / "sql" / "0011_cargo_mixing_rules.sql"


def rules():
    with connection.cursor() as cursor:
        cursor.execute("SELECT cargo_category_a,cargo_category_b,decision FROM cargo_compatibility WHERE rule_version='CARGO-v1'")
        return {frozenset(row[:2]): row[2] for row in cursor.fetchall()}


def test_code_table_survives_demo_reset(demo):
    before = list(CargoCategory.objects.order_by("sort_order").values_list("code", "default_mixing"))
    assert len(before) == 14
    assert [code for code, mixing in before if mixing == "DENY"] == ["HAZARDOUS"]
    assert not CargoCategory.objects.filter(Q(group_name=None) | Q(active=False)).exists()
    call_command("seed_demo", reset=True, date=demo, verbosity=0)
    assert list(CargoCategory.objects.order_by("sort_order").values_list("code", "default_mixing")) == before
    assert len(rules()) == 105


def test_only_listed_code_is_stored_and_empty_is_allowed(login, demo):
    items = CargoItem.objects.filter(request_id=register(login, demo))
    assert items.get().category is None
    items.update(category="PRODUCE")
    assert items.get().category.name == "상온 농산물"
    with pytest.raises(IntegrityError), transaction.atomic():
        items.update(category="APPLE")
    with pytest.raises(IntegrityError), transaction.atomic():
        execute("DELETE FROM cargo_categories WHERE code='PRODUCE'")


def test_code_is_kept_when_pickup_time_changes(login, demo):
    request_id = register(login, demo)
    CargoItem.objects.filter(request_id=request_id).update(category="CHILLED_FOOD")
    execute("UPDATE request_revisions SET dispatch_mode='AUTO' WHERE request_id=%s", request_id)
    execute("SELECT freight.begin_pickup_change(%s,'S1',1,"
            "(SELECT selected_pickup_at + interval '30 minutes' FROM request_revisions WHERE request_id=%s),'category-1')",
            request_id, request_id)
    assert CargoItem.objects.get(request_id=request_id, revision=2).category_id == "CHILLED_FOOD"


def test_every_pair_has_a_mixing_rule():
    codes = CargoCategory.objects.values_list("code", flat=True)
    decisions = rules()
    assert set(decisions) == {frozenset(pair) for pair in combinations_with_replacement(codes, 2)}
    assert Counter(decisions.values()) == {"ALLOW": 33, "REVIEW": 38, "DENY": 34}
    assert {d for pair, d in decisions.items() if "HAZARDOUS" in pair} == {"DENY"}
    assert decisions[frozenset(("AMBIENT_FOOD", "CHEMICAL"))] == "DENY"


def test_used_temporary_code_is_hidden_not_deleted(login, demo):
    """0010의 임시 종류를 이미 쓴 화물이 있어도 0011이 실패하지 않는다."""
    execute("INSERT INTO cargo_categories(code,name,sort_order) VALUES ('LIQUID','액체류',1),('HOUSEHOLD','생활용품',2)")
    item = CargoItem.objects.filter(request_id=register(login, demo))
    item.update(category="LIQUID")
    try:
        execute(SQL.read_text(encoding="utf-8"))
        assert list(CargoCategory.objects.filter(active=False).values_list("code", flat=True)) == ["LIQUID"]
        assert not CargoCategory.objects.filter(code="HOUSEHOLD").exists()
    finally:
        item.update(category=None)
        CargoCategory.objects.filter(code__in=["LIQUID", "HOUSEHOLD"]).delete()
