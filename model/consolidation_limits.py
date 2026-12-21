"""시나리오 6의 중량 30건과 작업 시간 2,116건을 원본 계산기로 재현한 비교 그림."""

from itertools import combinations, groupby
from xml.sax.saxutils import escape

from .consolidation import evaluate_add_ons
from .consolidation_examples import OUT, at, scenario_input


def sweep():
    data = scenario_input()
    trip = data["trip"]
    request = data["requests"][0]
    data["requests"] = [request]

    def evaluate():
        return evaluate_add_ons(data)["candidates"][0]

    load_grid = []
    for unloading in range(46):
        line = []
        for loading in range(46):
            request.update(load_min=loading, unload_min=unloading)
            result = evaluate()
            if result["eligible"] != (loading + unloading <= 40):
                raise ValueError(f"시간 불일치 {loading}, {unloading}")
            line.append(result["eligible"])
        load_grid.append(line)

    request.update(load_min=15, unload_min=15, preferred_at=at("08:00"),
                   selected_pickup_at=at("08:00"), latest_at=at("16:00"))
    routes = []
    for a, b in combinations(range(len(trip["stops"])), 2):
        origin, destination = (trip["stops"][i]["hub_id"] for i in (a, b))
        request.update(origin_hub_id=origin, destination_hub_id=destination)
        limit = 5000 - max([2000, 3000, 4500, 3500][a:b])
        passes = []
        for kg in (limit - 1, limit, limit + 1):
            request["weight_kg"] = request["items"][0]["weight_kg"] = kg
            result = evaluate()
            if result["eligible"] != (kg <= limit) or result["remaining_capacity_kg"] != limit:
                raise ValueError(f"중량 불일치 {origin} → {destination}, {kg}")
            passes.append(result["eligible"])
        routes.append((f"{origin} → {destination}", limit, passes))
    return load_grid, routes


def render(grid, routes):
    count = sum(map(sum, grid))
    total = sum(map(len, grid))
    parts = ['<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1080 592" width="1080" height="592">',
             '<title>1061번 상하차 시간과 열 가지 운송 구간의 중량 한도 검사</title>',
             '<rect width="1080" height="592" fill="#f2f6f8"/>',
             '<g font-family="Malgun Gothic, Apple SD Gothic Neo, sans-serif" fill="#142f47">']

    def text(x, y, value, size=16, color="#142f47", anchor="start", weight=500):
        parts.append(f'<text x="{x}" y="{y}" font-size="{size}" fill="{color}" text-anchor="{anchor}" '
                     f'font-weight="{weight}">{escape(str(value))}</text>')

    def rect(x, y, w, h, color):
        parts.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" fill="{color}"/>')

    rect(20, 20, 470, 552, "#fff")
    rect(506, 20, 554, 552, "#fff")
    text(48, 65, "상하차에 몇 분까지 쓸 수 있을까?", 23, weight=700)
    text(48, 99, "1061번 · 15시 20분부터 마감까지 40분", 17)
    text(48, 129, "하차 시간(분)", 14, "#526779")
    for y, row in enumerate(grid):
        x = 0
        for passed, group in groupby(row):
            n = len(list(group))
            rect(86 + x * 8, 501 - 8 * y, n * 8, 8, "#007963" if passed else "#ffe1d5")
            x += n
    for pos in (0, 10, 20, 30, 40, 45):
        text(75, 510 - 8 * pos, pos, 14, anchor="end")
        text(90 + 8 * pos, 530, pos, 14, anchor="middle")
    text(269, 555, "상차 시간(분)", 15, anchor="middle")
    text(153, 438, f"통과 {count:,}건", 19, "#ffffff", "middle", 700)
    text(367, 204, f"제외 {total - count:,}건", 19, "#9c3722", "middle", 700)
    text(534, 65, "구간별로 몇 kg까지 더 실을 수 있을까?", 23, weight=700)
    text(534, 99, "기존 주문 3건 · 차량 한도 5,000kg", 17)
    rect(534, 126, 496, 38, "#e9f0f4")
    text(546, 151, "운송 구간", 15)
    for x, label in zip((744, 831, 910, 991), ("추가 한도", "−1kg", "한도", "+1kg")):
        text(x, 151, label, 15, anchor="middle")
    for n, (route, kg, cases) in enumerate(routes):
        y = 191 + n * 35
        text(546, y, route)
        text(777, y, f"{kg:,}kg", 16, anchor="end", weight=700)
        for x, passed in zip((831, 910, 991), cases):
            text(x, y, "통과" if passed else "제외", 16, "#006957" if passed else "#ad3923", "middle", 700)
        rect(534, y + 10, 496, 1, "#e2ebf1")
    text(534, 546, "각 구간에서 가장 여유가 적은 지점을 기준으로 계산했습니다.", 15, "#526779")
    return "\n".join(parts + ["</g>", "</svg>", ""])


if __name__ == "__main__":
    grid, routes = sweep()
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "limits.svg").write_text(render(grid, routes), encoding="utf-8", newline="\n")
    print(f"time: {sum(map(sum, grid))}/{sum(map(len, grid))}, weight: "
          f"{sum(sum(row[2]) for row in routes)}/{3 * len(routes)}")
