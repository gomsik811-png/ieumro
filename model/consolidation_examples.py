"""기획서 시나리오 6. 실제 고객, 경로, 비용 또는 운수 규정이 아닌 고정 시연 입력."""

from copy import deepcopy
import csv
import json
from pathlib import Path


OUT = Path(__file__).parent / "fixtures" / "consolidation"


def at(clock):
    return f"2026-12-29T{clock}:00+09:00"


def _order(rid, origin, destination, kg, volume, start, latest, deadline, fare, cost=None, category="식품"):
    row = dict(
        request_id=rid, revision=1, current_revision=1, data_mode="DEMO",
        status="ASSIGNED" if cost is None else "OPEN",
        origin_hub_id=origin, destination_hub_id=destination, required_type="DRY",
        allow_consolidation=True, weight_kg=kg, volume_m3=volume,
        items=[dict(cargo_category=category, quantity=kg // 100, weight_kg=kg,
                    volume_m3=volume, length_m=1.0, width_m=1.0, height_m=0.5)],
        preferred_at=at(start), selected_pickup_at=at(start), latest_at=at(latest),
        delivery_deadline_at=at(deadline), load_min=15, unload_min=15, fare_krw=fare,
    )
    if cost is not None:
        row.update(additional_cost_krw=cost, cost_source="DEMO_FIXED", cost_calculated_at=at("06:50"))
    return row


def scenario_input():
    orders = [
        _order("1051", "서울", "부산", 2000, 10, "08:00", "08:30", "16:00", 230000),
        _order("1052", "천안", "대구", 1000, 5, "09:30", "10:30", "14:30", 130000),
        _order("1053", "대전", "부산", 1500, 7.5, "10:30", "11:30", "16:00", 150000),
    ]
    requests = [
        _order("1061", "천안", "대구", 500, 2.5, "09:00", "12:00", "18:00", 80000, 5000),
        _order("1062", "대구", "부산", 1000, 5, "12:00", "15:00", "18:00", 60000, 3000),
        _order("1063", "천안", "대구", 501, 2.5, "09:00", "12:00", "18:00", 82000, 5000),
        _order("1064", "대구", "대전", 300, 1.5, "12:00", "15:00", "18:00", 50000, 5000),
        _order("1065", "대전", "부산", 200, 1, "10:00", "13:00", "18:00", 40000, 3000, "화학제품"),
    ]
    trip = dict(
        trip_id="T6", driver_id="G", vehicle_id="G-5T", current_route_revision=3,
        status="PLANNED", has_loaded_event=False, approval_status="APPROVED", accepting_calls=True,
        data_mode="DEMO", route_source="DEMO", vehicle_type="DRY", capacity_kg=5000,
        capacity_volume_m3=30, cargo_bay_length_m=7, cargo_bay_width_m=2.3, cargo_bay_height_m=2.3,
        door_width_m=2.2, door_height_m=2.1, available_from=at("07:00"), available_to=at("18:00"),
        start_at=at("08:00"), next_pickup_at=None, transfer_min=None, has_overlap=False,
        stops=[{"hub_id": name} for name in ("서울", "천안", "대전", "대구", "부산")],
        segments=[dict(segment_min=t, segment_km=km)
                  for t, km in [(80, 90), (60, 75), (120, 150), (90, 110)]],
        orders=orders,
    )
    return dict(
        batch_id="demo6-r3", evaluated_at=at("07:00"), trip=trip, requests=requests,
        rule_version="demo6-v1",
        rules=[dict(cargo_category_a="식품", cargo_category_b="식품", decision="ALLOW"),
               dict(cargo_category_a="식품", cargo_category_b="화학제품", decision="DENY")],
    )


def scenario_after(payload):
    """시연에서만 같은 원가 가정으로 경로 차수를 갱신한다. 실제 수락·비용 산정은 서버 담당."""
    from .consolidation import recheck_add_on

    chosen = recheck_add_on(payload, trip_id="T6", base_route_revision=3, request_id="1061", revision=1)
    if not chosen["eligible"]:
        raise ValueError("시연 전제인 1061번 통과가 충족되지 않음")
    updated = deepcopy(payload)
    updated.update(batch_id="demo6-r4", evaluated_at=at("07:05"))
    trip = updated["trip"]
    trip["current_route_revision"] += 1
    order = next(r for r in updated["requests"] if r["request_id"] == chosen["request_id"])
    updated["requests"].remove(order)
    order["status"] = "ASSIGNED"
    for key in ("additional_cost_krw", "operating_costs", "cost_source", "cost_calculated_at"):
        order.pop(key, None)
    trip["orders"].append(order)
    return updated


def scenario():
    from .consolidation import evaluate_add_ons

    data = scenario_input()
    return dict(input=data, initial=evaluate_add_ons(data), after=evaluate_add_ons(scenario_after(data)))


def main():
    from .consolidation_view import render

    data = scenario()
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "scenario6.json").write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    (OUT / "혼적검사.html").write_text(render(data), encoding="utf-8", newline="\n")
    with (OUT / "요청별판정.csv").open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(["경로 차수", "요청", "순위", "판정", "운임(원)", "추가 비용(원)", "추가 순수익(원)",
                         "추가 시간(분)", "기존 최소 여유(분)", "구간별 적재량(kg)", "판정 코드", "사유"])
        for stage in (data["initial"], data["after"]):
            for r in stage["candidates"]:
                writer.writerow([stage["base_route_revision"], r["request_id"], r["rank"],
                                 "통과" if r["eligible"] else "제외", r["additional_fare_krw"],
                                 r["additional_cost_krw"], r["additional_profit_krw"], r["detour_min"],
                                 r["delivery_slack_min"],
                                 " / ".join(str(s["loaded_weight_kg"]) for s in r["proposed_segments"]),
                                 " · ".join(r["reason_codes"]), " ".join(i["detail"] for i in r["issues"])])
            print(stage["base_route_revision"], stage["ranked_request_ids"])


if __name__ == "__main__":
    main()
