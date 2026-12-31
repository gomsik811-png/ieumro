"""기본 배차콜: 요청 1041을 직접 배차로 확정하고 하차까지 마친다."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, time, timedelta
from threading import Barrier

import pytest
from django.db import connection
from django.db.models import F
from django.utils import timezone

from dispatch import services
from dispatch.models import Assignment, Availability, DeliveryApproval, DeliveryConfirmation, Vehicle

ACCEPT = "/api/calls/1041/accept/"


def confirm_receipt(base):
    """화주가 인수를 승인한 것으로 만든다. 인수 확인이 없으면 DB가 하차 완료를 막는다(0024)."""
    row = Assignment.objects.get(pk=base.rsplit("/", 1)[-1])
    if DeliveryConfirmation.objects.filter(assignment=row).exists():
        return
    # 시계를 돌리는 시험에서도 완료 시각이 도착보다 빠르지 않게 배차 시각을 쓴다.
    Assignment.objects.filter(pk=row.pk).update(arrived_at=F("assigned_at"))
    DeliveryApproval.objects.create(approval_id=f"ok-{row.pk}", assignment=row, reason="받는 사람 부재")
    asked = DeliveryApproval.objects.filter(assignment=row)
    asked.update(status="APPROVED", decided_at=F("requested_at"))
    DeliveryConfirmation.objects.create(assignment=row, method="SHIPPER", approval=asked.get())


def codes_of(data):
    return [r["code"] for r in data["reasons"]]


def codes(response):
    return codes_of(response.data)


def at(day, hour, minute=0):
    return timezone.make_aware(datetime.combine(day, time(hour, minute)))


def new_request(client, day, **extra):
    data = {
        "origin_hub_id": "YI",
        "destination_hub_id": "HS",
        "required_type": "DRY",
        "cargo_category": "식품",
        "weight_kg": 500,
        "preferred_at": at(day, 9).isoformat(),
        "latest_at": at(day, 9).isoformat(),
        "fare_krw": 110000,
        "dispatch_mode": "DIRECT",
        **extra,
    }
    return client.post("/api/requests/", data)


def test_call_list_shows_only_direct_calls_with_reasons(login):
    d3 = login("d3").get("/api/calls/").data
    assert [(c["request_id"], c["can_accept"]) for c in d3] == [("1041", True)]
    d1 = login("d1").get("/api/calls/").data
    assert d1[0]["can_accept"] is False
    assert [r["code"] for r in d1[0]["reasons"]] == ["CAPACITY"]


def test_1041_overweight_driver_is_refused_and_reason_is_saved(login, scalar):
    response = login("d1").post(ACCEPT)
    assert response.status_code == 422
    assert codes(response) == ["CAPACITY"]
    assert scalar("SELECT count(*) FROM assignments") == 0
    assert scalar("SELECT status FROM requests WHERE request_id='1041'") == "OPEN"
    assert scalar("SELECT reason_codes FROM match_candidates WHERE driver_id='D1'") == ["CAPACITY"]


def test_1041_is_assigned_after_another_driver_was_refused(login, scalar):
    login("d1").post(ACCEPT)
    d3 = login("d3")
    response = d3.post(ACCEPT)
    assert response.status_code == 201, response.data
    assert response.data["status"] == "ASSIGNED"
    assert response.data["driver_name"] == "기사 D3"
    assert login("shipper").get("/api/requests/1041/").data["status"] == "ASSIGNED"
    assert login("shipper").get("/api/assignments/").data == d3.get("/api/assignments/").data
    assert d3.get("/api/me/").data["driver_status"] == "RESERVED"
    assert d3.get("/api/calls/").data == []
    assert scalar("SELECT count(*) FROM contracts") == 1
    assert scalar("SELECT loaded_weight_kg FROM trip_segments") == 2000


def test_accepting_twice_returns_the_same_assignment(login, scalar):
    d3 = login("d3")
    first, second = d3.post(ACCEPT), d3.post(ACCEPT)
    assert (first.status_code, second.status_code) == (201, 200)
    assert first.data["assignment_id"] == second.data["assignment_id"]
    assert scalar("SELECT count(*) FROM assignments") == 1


def test_direct_assignment_uses_accepted_offer_time(login, scalar, monkeypatch):
    """수락 후 시계가 평가 시각으로 돌아가도 확정 시각은 수락보다 앞설 수 없다."""
    evaluated_at = scalar("SELECT clock_timestamp() - interval '1 minute'")
    monkeypatch.setattr(services, "db_now", lambda: evaluated_at)

    response = login("d3").post(ACCEPT)

    assert response.status_code == 201, response.data
    assert scalar(
        "SELECT a.assigned_at = o.responded_at AND o.responded_at > %s "
        "FROM assignments a JOIN offers o USING (offer_id) WHERE a.assignment_id = %s",
        evaluated_at,
        response.data["assignment_id"],
    )


def test_auto_request_cannot_be_taken_from_call_list(login):
    response = login("a").post("/api/calls/1042/accept/")
    assert (response.status_code, response.data["code"]) == (409, "NOT_DIRECT")


def race(jobs):
    """모든 요청을 같은 순간에 보낸다. 스레드마다 DB 연결이 따로 생긴다."""
    barrier = Barrier(len(jobs))

    def run(job):
        client, url = job
        try:
            barrier.wait(timeout=10)
            return client.post(url)
        finally:
            connection.close()

    with ThreadPoolExecutor(len(jobs)) as pool:
        return list(pool.map(run, jobs))


@pytest.mark.parametrize("attempt", range(5))
def test_two_drivers_accept_at_once_only_one_wins(login, scalar, demo, attempt):
    request_id = new_request(login("shipper"), demo).data["request_id"]
    url = f"/api/calls/{request_id}/accept/"
    results = race([(login("d1"), url), (login("d3"), url)])
    assert sorted(r.status_code for r in results) == [201, 409]
    assert next(r for r in results if r.status_code == 409).data["code"] == "TAKEN"
    assert scalar("SELECT count(*) FROM assignments") == 1
    assert scalar("SELECT count(*) FROM contracts") == 1


@pytest.mark.parametrize("attempt", range(5))
def test_one_driver_taps_twice_at_once(login, scalar, attempt):
    d3 = login("d3")
    results = race([(d3, ACCEPT), (d3, ACCEPT)])
    assert sorted(r.status_code for r in results) == [200, 201]
    assert scalar("SELECT count(*) FROM assignments") == 1


@pytest.mark.parametrize("attempt", range(5))
def test_one_driver_accepts_two_overlapping_calls_at_once(login, scalar, demo, attempt):
    other = new_request(login("shipper"), demo).data["request_id"]
    d3 = login("d3")
    results = race([(d3, ACCEPT), (d3, f"/api/calls/{other}/accept/")])
    assert sorted(r.status_code for r in results) == [201, 422]
    assert codes(next(r for r in results if r.status_code == 422)) == ["OVERLAP"]
    assert scalar("SELECT count(*) FROM assignments") == 1


def test_status_needs_both_signatures_and_goes_in_order(login, scalar):
    d3, shipper = login("d3"), login("shipper")
    base = f"/api/assignments/{d3.post(ACCEPT).data['assignment_id']}"

    def move(status):
        return d3.post(f"{base}/status/", {"status": status})

    contract = d3.get(f"{base}/contract/").data
    assert (contract["status"], contract["contract_fare_krw"]) == ("PENDING_SIGN", 110000)
    assert contract["terms"]["cargo"][0]["weight_kg"] == 2000
    sha = {"content_sha256": contract["content_sha256"]}

    assert move("LOADED").data["code"] == "CONTRACT_NOT_SIGNED"
    assert shipper.post(f"{base}/contract/sign/", {"content_sha256": "0" * 64}).data["code"] == "STALE_CONTRACT"
    assert shipper.post(f"{base}/contract/sign/", sha).data["signed_roles"] == ["SHIPPER"]
    assert move("LOADED").data["code"] == "CONTRACT_NOT_SIGNED"
    assert scalar("SELECT status FROM requests WHERE request_id='1041'") == "ASSIGNED"
    assert d3.post(f"{base}/contract/sign/", sha).data["status"] == "SIGNED"
    assert d3.post(f"{base}/contract/sign/", sha).status_code == 200

    assert move("COMPLETED").data["code"] == "INVALID_STATUS"
    assert move("LOADED").data["status"] == "LOADED"
    assert move("LOADED").status_code == 200
    assert d3.get("/api/me/").data["driver_status"] == "DRIVING"
    assert move("IN_TRANSIT").data["status"] == "IN_TRANSIT"
    assert move("COMPLETED").data["code"] == "RECEIPT_REQUIRED"
    confirm_receipt(base)
    done = move("COMPLETED").data
    assert done["status"] == "COMPLETED" and done["completed_at"]
    assert d3.get("/api/me/").data["driver_status"] == "READY"
    assert scalar("SELECT count(*) FROM transport_events") == 3


@pytest.mark.parametrize(
    "change, expected",
    [
        ("UPDATE drivers SET accepting_calls=false WHERE driver_id='D3'", ["OFF_DUTY"]),
        ("UPDATE driver_availability SET deadhead_km=30 WHERE driver_id='D3'", []),
        ("UPDATE driver_availability SET deadhead_km=30.001 WHERE driver_id='D3'", ["DISTANCE_LIMIT"]),
        ("UPDATE driver_availability SET deadhead_km=NULL WHERE driver_id='D3'", ["MISSING_DATA"]),
        # 상차 09:00, 접근 15분: 08:45 근무 시작은 통과하고 08:46은 늦다.
        ("UPDATE driver_availability SET available_from=available_from+interval '45 min' WHERE driver_id='D3'", []),
        ("UPDATE driver_availability SET available_from=available_from+interval '46 min' WHERE driver_id='D3'", ["TOO_EARLY"]),
        # 하차 완료 11:00: 근무 종료와 같으면 통과하고 1분 늦으면 제외한다.
        ("UPDATE driver_availability SET available_to=available_to-interval '60 min' WHERE driver_id='D3'", []),
        ("UPDATE driver_availability SET available_to=available_to-interval '61 min' WHERE driver_id='D3'", ["TOO_LATE"]),
        ("UPDATE vehicles SET vehicle_type='COLD' WHERE vehicle_id='V-D3'", ["TYPE"]),
    ],
)
def test_conditions_at_the_boundary(login, change, expected):
    with connection.cursor() as cursor:
        cursor.execute(change)
    response = login("d3").post(ACCEPT)
    if expected:
        assert response.status_code == 422, response.data
        assert codes(response) == expected
    else:
        assert response.status_code == 201, response.data


def test_reason_comes_from_the_schedule_that_covers_the_call(login, demo):
    """끝난 일정이나 다른 날의 일정이 진짜 이유를 가리지 않는다(#43)."""
    d3 = login("d3")
    day = Availability.objects.get(pk="AV-D3")

    def copy(pk, start, end, **extra):
        values = {f.attname: getattr(day, f.attname) for f in Availability._meta.concrete_fields}
        values |= {"availability_id": pk, "available_from": start, "available_to": end, "vehicle_id": "V-OTHER", **extra}
        Availability.objects.create(**values)

    def reasons():
        shown = codes_of(d3.get("/api/calls/").data[0])
        refused = d3.post(ACCEPT)
        assert (refused.status_code, codes(refused)) == (422, shown)  # 목록과 수락이 같은 이유를 말한다.
        return shown

    Availability.objects.filter(pk="AV-D3").update(deadhead_km=55)
    Vehicle.objects.create(vehicle_id="V-OTHER", vehicle_type="DRY", capacity_kg=3000, capacity_volume_m3=20)
    now = timezone.now()
    copy("AV-PAST", now - timedelta(hours=5), now - timedelta(minutes=5), deadhead_km=1)
    assert reasons() == ["DISTANCE_LIMIT"]
    copy("AV-OTHER", at(demo, 14) + timedelta(days=1), at(demo, 20) + timedelta(days=1), deadhead_km=1)
    assert reasons() == ["DISTANCE_LIMIT"]
    # 이유가 더 많아도 그 시간의 일정이 기준이다.
    Vehicle.objects.filter(pk="V-D3").update(capacity_kg=1)
    assert reasons() == ["CAPACITY", "DISTANCE_LIMIT"]
    # 끝난 일정만 있으면 일정을 등록하라고 안내한다.
    Availability.objects.exclude(pk="AV-PAST").filter(driver_id="D3").update(deleted_at=now)
    assert reasons() == ["MISSING_DATA"]


def test_call_list_agrees_with_accept_for_unapproved_driver(login):
    with connection.cursor() as cursor:
        cursor.execute("UPDATE drivers SET approval_status='SUSPENDED' WHERE driver_id='D3'")
    d3 = login("d3")
    call = d3.get("/api/calls/").data[0]
    assert call["can_accept"] is False
    assert codes_of(call) == ["NOT_APPROVED"]
    assert d3.post(ACCEPT).data["code"] == "NOT_APPROVED"


def test_early_completion_keeps_the_reserved_time(login, demo):
    """예정보다 일찍 끝내도 DB는 예약 시간을 비우지 않는다. 콜 목록도 같은 기준으로 보여 준다."""
    d3, shipper = login("d3"), login("shipper")
    base = f"/api/assignments/{d3.post(ACCEPT).data['assignment_id']}"
    sha = {"content_sha256": d3.get(f"{base}/contract/").data["content_sha256"]}
    for client in (d3, shipper):
        client.post(f"{base}/contract/sign/", sha)
    for status in ("LOADED", "IN_TRANSIT", "COMPLETED"):
        if status == "COMPLETED":
            confirm_receipt(base)
        assert d3.post(f"{base}/status/", {"status": status}).status_code == 200
    request_id = new_request(shipper, demo).data["request_id"]
    assert codes_of(d3.get("/api/calls/").data[0]) == ["OVERLAP"]
    response = d3.post(f"/api/calls/{request_id}/accept/")
    assert (response.status_code, codes(response)) == (422, ["OVERLAP"])

def test_direct_volume_missing_only_when_required(login, demo, scalar):
    from dispatch.models import Vehicle
    Vehicle.objects.filter(pk="V-D3").update(capacity_volume_m3=None)
    shipper = login("shipper")
    req = new_request(shipper, demo, volume_m3="1.0")
    assert req.status_code == 201, req.data
    rid = req.data["request_id"]
    denied = login("d3").post(f"/api/calls/{rid}/accept/")
    assert denied.status_code == 422
    assert "MISSING_DATA" in codes(denied)
    assert scalar("SELECT count(*) FROM assignments") == 0
    assert login("d3").post(ACCEPT).status_code == 201

def test_two_drivers_same_vehicle_different_requests(login, demo, scalar):
    with connection.cursor() as cursor:
        cursor.execute("UPDATE driver_availability SET vehicle_id='V-D3' WHERE driver_id='D1'")
    request_id = new_request(login("shipper"), demo).data["request_id"]
    results = race([(login("d1"), ACCEPT), (login("d3"), f"/api/calls/{request_id}/accept/")])
    assert sorted(r.status_code for r in results) == [201, 422], [r.data for r in results]
    assert "OVERLAP" in codes(next(r for r in results if r.status_code == 422))
    assert scalar("SELECT count(*) FROM assignments") == 1
