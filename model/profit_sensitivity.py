"""Reproduce mixed-load profit sensitivity using the same evaluator as the service.

Run from the repo root: python -m model.profit_sensitivity
All altered fares/costs/times are hypothetical; this does not access a live DB or provider.
"""
import csv
from copy import deepcopy
from itertools import product
from pathlib import Path
from xml.sax.saxutils import escape

from backend.dispatch.lanes import ADD_ON_COST_KRW, ADD_ON_COST_PARTS
from .consolidation import evaluate_add_ons, recheck_add_on
from .consolidation_examples import at, scenario_input, scenario_after

OUT = Path(__file__).parent / "reports"
LANES = {"1061": ("CA", "DG"), "1062": ("DG", "BS")}


def base():
    payload = scenario_input()
    for row in payload["requests"]:
        if row["request_id"] in LANES:
            lane = LANES[row["request_id"]]
            row.update(additional_cost_krw=ADD_ON_COST_KRW[lane],
                       operating_costs=deepcopy(ADD_ON_COST_PARTS[lane]))
    return payload


def request(payload, rid):
    return next(row for row in payload["requests"] if row["request_id"] == rid)


def cost_change(row, fuel=0, toll=0, other=0):
    for key, delta in zip(("fuel_krw", "toll_krw", "other_krw"), (fuel, toll, other)):
        row["operating_costs"][key] += delta
    row["additional_cost_krw"] = sum(row["operating_costs"].values())


def cases():
    """Each case starts with the same independent input unless explicitly stated."""
    records = []

    def capture(group, case, data, time_value=0):
        result = evaluate_add_ons(data)
        for row in result["candidates"]:
            profit, detour = row["additional_profit_krw"], row["detour_min"]
            records.append(dict(group=group, case=case, request_id=row["request_id"],
                                fare_krw=row["additional_fare_krw"], cost_krw=row["additional_cost_krw"],
                                profit_krw=profit, eligible=row["eligible"], rank=row["rank"],
                                empty_delta_min=row["empty_delta_min"], detour_min=detour,
                                existing_slack_min=row["delivery_slack_min"],
                                time_value_krw_per_min=time_value,
                                # An illustrative opportunity cost, NOT a service value or additional invoice.
                                illustrative_profit_after_time_krw=(
                                    profit - max(0, detour) * time_value
                                    if profit is not None and detour is not None else None),
                                reason_codes="|".join(row["reason_codes"])))

    original = base()
    capture("baseline", "r3", original)
    capture("baseline", "r4_after_1061", scenario_after(original))
    # Test both orders without pretending this is a DB acceptance transaction.
    alternative = deepcopy(original)
    picked = recheck_add_on(alternative, trip_id="T6", base_route_revision=3,
                            request_id="1062", revision=1)
    assert picked["eligible"]
    order = request(alternative, "1062")
    alternative["requests"].remove(order)
    for key in ("additional_cost_krw", "operating_costs", "cost_source", "cost_calculated_at"):
        order.pop(key, None)
    alternative.update(batch_id="demo6-r4-alt", evaluated_at=at("07:05"))
    alternative["trip"]["current_route_revision"] = 4
    order["status"] = "ASSIGNED"
    alternative["trip"]["orders"].append(order)
    capture("baseline", "r4_after_1062", alternative)
    # Relative cost/price threshold with the full three existing orders.
    for fare in (60000, 77999, 78000, 78001, 100000):
        data = base()
        # Compare actual model behavior; other costs are held constant.
        request(data, "1062")["fare_krw"] = fare
        capture("fare_1062", str(fare), data)

    for fuel, toll, other in product((0, 5000, 10000), repeat=3):
        data = base()
        cost_change(request(data, "1061"), fuel, toll, other)
        capture("cost_1061_grid", f"fuel+{fuel};toll+{toll};other+{other}", data)

    # At equal incremental profit, use known empty-segment and time tie breaks.
    for increment in (17999, 18000, 18001, 75000, 75001):
        data = base()
        cost_change(request(data, "1061"), toll=increment)
        capture("cost_1061_boundary", str(increment), data)
    for fare in (77999, 78000, 78001):
        data = base()
        data["trip"]["orders"] = data["trip"]["orders"][1:2]
        data["requests"] = data["requests"][:2]
        request(data, "1061")["unload_min"] -= 1
        request(data, "1062")["fare_krw"] = fare
        capture("empty_tie", str(fare), data)

    # Change the additional cargo's loading and unloading times together.
    for extra in (0, 1, 4, 5, 6, 10, 15, 30):
        data = base()
        row = request(data, "1061")
        row["load_min"] += extra
        row["unload_min"] += extra
        capture("handling_1061_each_min", str(extra), data)
    # Change one existing road leg, not a provider prediction.
    for extra in (0, 5, 10, 11, 15, 20, 30):
        data = base()
        data["trip"]["segments"][1]["segment_min"] += extra
        capture("road_leg_2_extra_min", str(extra), data)
    for value in (0, 500, 1000, 2000, 2500):
        capture("illustrative_time_value", str(value), base(), time_value=value)
    # Same fixed cost for any chosen fare: loss is feasible in current policy.
    for fare in (4999, 5000, 5001):
        data = base()
        request(data, "1061")["fare_krw"] = fare
        capture("break_even_1061", str(fare), data)

    # Explicit missing cost and mismatch reject; zero total can be valid if explicit.
    for variant in ("missing_toll", "mismatch", "explicit_zero"):
        data = base()
        row = request(data, "1061")
        if variant == "missing_toll":
            row["operating_costs"]["toll_krw"] = None
        elif variant == "mismatch":
            row["additional_cost_krw"] += 1
        else:
            row["operating_costs"] = dict(fuel_krw=0, toll_krw=0, other_krw=0)
            row["additional_cost_krw"] = 0
        capture("cost_quality", variant, data)
    # Real-mode service currently has no cost provider, so model input without cost
    # must not rank. This changes provenance flags only, not actual real evidence.
    data = base()
    data["trip"].update(data_mode="REAL", route_source="ROAD")
    data["rule_version"] = "confirmed-v1"
    for row in data["trip"]["orders"] + data["requests"]:
        row["data_mode"] = "REAL"
    for row in data["requests"]:
        for key in ("additional_cost_krw", "operating_costs", "cost_source", "cost_calculated_at"):
            row.pop(key, None)
    capture("real_cost_unavailable", "missing", data)

    return records


def find(records, group, case, rid):
    return next(row for row in records if (row["group"], row["case"], row["request_id"]) == (group, str(case), rid))


def draw(records):
    # No JS or runtime dependency; SVG labels are intentionally explicit about synthetic data.
    svg = ['<svg xmlns="http://www.w3.org/2000/svg" width="940" height="610" viewBox="0 0 940 610">',
           '<title>혼적 추가 수익과 시간 민감도: 가상 시나리오</title>',
           '<rect width="940" height="610" fill="#f7fafc" rx="18"/>',
           '<g font-family="Malgun Gothic, Apple SD Gothic Neo, sans-serif">']

    def text(x, y, label, size=17, color="#174154", weight=400):
        svg.append(f'<text x="{x}" y="{y}" fill="{color}" font-size="{size}" font-weight="{weight}">{escape(str(label))}</text>')

    text(32, 43, "혼적 추천: 수익과 마감의 민감도", 28, weight=700)
    text(32, 71, "시연 입력 기반 가상 실험 · 장비·연료 실측값 아님 · 단위 원/분", 16)
    text(32, 110, "① 1061번 추가 운행비 증가 (1062번 순수익 57,000원 고정)", 20, weight=700)
    for i, increase in enumerate((17999, 18000, 18001)):
        row = find(records, "cost_1061_boundary", increase, "1061")
        y = 150 + i * 46
        text(36, y, f"비용 +{increase:,}")
        width = row["profit_krw"] / 200
        color = "#12766a" if row["rank"] == 1 else "#ba6d37"
        svg.append(f'<rect x="230" y="{y-18}" width="{width}" height="21" rx="4" fill="{color}"/>')
        winner = "1061" if row["rank"] == 1 else "1062"
        text(550, y, f'{row["profit_krw"]:,}원 · 1위 {winner}', 18, color, 700)
    text(32, 308, "② 1061번 상·하차 시간 각각 추가", 20, weight=700)
    for i, extra in enumerate((0, 4, 5, 6, 10)):
        row = find(records, "handling_1061_each_min", extra, "1061")
        y = 347 + i * 42
        text(36, y, f"각 +{extra}분")
        text(230, y, f'추가 소요 {row["detour_min"]}분')
        color = "#12766a" if row["eligible"] else "#a43836"
        text(450, y, f'기존 화물 여유 {row["existing_slack_min"]}분', 17, color)
        text(746, y, "통과" if row["eligible"] else "제외", 18, color, 700)
    text(32, 583, "순수익이 높더라도 중량·마감 위반은 먼저 제외한다. 동률일 때만 공차, 추가 시간으로 비교한다.", 16)
    svg.append("</g></svg>")
    return "\n".join(svg) + "\n"


def run(output=OUT):
    records = cases()
    output.mkdir(parents=True, exist_ok=True)
    with (output / "profit-sensitivity.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(records[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(records)
    (output / "profit-sensitivity.svg").write_text(draw(records), encoding="utf-8", newline="\n")
    return records


if __name__ == "__main__":
    rows = run()
    print(f"{len({(x['group'], x['case']) for x in rows})} cases, {len(rows)} candidate rows")
