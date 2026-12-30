"""차량의 실시간 수정, 설정 변경과 적재 검사 사이의 일관성."""

from decimal import Decimal

import pytest

from .test_dispatch import codes, race
from .test_initial_load_fit import box, order, register
from .test_matching import answer, cards
from .test_schedule_api import Send


def test_server_rate_applies_to_direct_and_already_open_auto(login, demo, scalar, settings):
    shipper, driver = login("shipper"), login("b")
    body = order(demo, volume_m3="4.8")
    register(shipper, body)
    offer = cards(driver)[0]
    direct = register(shipper, {**body, "dispatch_mode": "DIRECT"})
    settings.VOLUME_FILL_RATE = Decimal("0.75")
    preview = shipper.post("/api/requests/slots/preview/", body)
    assert preview.data["slots"][0]["reason_codes"] == ["CAPACITY"]
    assert answer(driver, offer).data["code"] == "INELIGIBLE"
    assert codes(driver.post(f"/api/calls/{direct['request_id']}/accept/")) == ["CAPACITY"]
    assert scalar("SELECT count(*) FROM assignments") == 0


@pytest.mark.parametrize("attempt", range(3))
def test_resize_and_auto_accept_have_only_one_winner(login, demo, scalar, attempt):
    shipper, first, second = login("shipper"), login("b"), login("b")
    rid = register(shipper, order(demo, **box(100, 150, 160, 2)))["request_id"]
    offer = cards(first)[0]
    accept, edit = race([
        (Send(first.post, {"response": "ACCEPTED"}), f"/api/offers/{offer['offer_id']}/respond/"),
        (Send(second.patch, {"cargo_bay_height_m": "1.599"}), "/api/driver/vehicles/V-B/"),
    ])
    assert (accept.status_code, edit.status_code) in {(201, 409), (409, 200)}, (accept.data, edit.data)
    assigned = accept.status_code == 201
    if assigned:
        assert edit.data["code"] == "VEHICLE_IN_USE"
    else:
        assert accept.data["code"] == "INELIGIBLE"
    assert scalar("SELECT count(*) FROM assignments WHERE request_id=%s", rid) == int(assigned)
    assert scalar("SELECT count(*) FROM contracts") == int(assigned)
    height = scalar("SELECT cargo_bay_height_m FROM vehicles WHERE vehicle_id='V-B'")
    assert height == (Decimal("1.600") if assigned else Decimal("1.599"))
