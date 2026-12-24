"""화물 종류 코드표(이슈 #32)."""

import pytest
from django.core.management import call_command
from django.db import IntegrityError, transaction

from dispatch.models import CargoCategory, CargoItem

from .test_cargo_volume_db import execute, register


def test_code_table_survives_demo_reset(demo):
    before = list(CargoCategory.objects.order_by("sort_order").values_list("code", "default_mixing"))
    assert len(before) == 8
    assert [code for code, mixing in before if mixing == "DENY"] == ["HAZARDOUS"]
    call_command("seed_demo", reset=True, date=demo, verbosity=0)
    assert list(CargoCategory.objects.order_by("sort_order").values_list("code", "default_mixing")) == before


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
    CargoItem.objects.filter(request_id=request_id).update(category="FRESH_PRODUCE")
    execute("UPDATE request_revisions SET dispatch_mode='AUTO' WHERE request_id=%s", request_id)
    execute("SELECT freight.begin_pickup_change(%s,'S1',1,"
            "(SELECT selected_pickup_at + interval '30 minutes' FROM request_revisions WHERE request_id=%s),'category-1')",
            request_id, request_id)
    assert CargoItem.objects.get(request_id=request_id, revision=2).category_id == "FRESH_PRODUCE"
