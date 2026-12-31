"""시나리오 6의 최초 검사와 1061 반영 후 재검사를 나란히 검토하는 독립 HTML."""

from datetime import datetime, timedelta, timezone
from html import escape


_REASON = {
    "REVERSE_DIRECTION": "반대 방향", "SEGMENT_CAPACITY": "중량 초과",
    "SEGMENT_VOLUME": "부피 초과", "CARGO_INCOMPATIBLE": "품목 충돌",
    "TIME_WINDOW": "상차 지연", "DELIVERY_DEADLINE": "마감 초과",
    "CONSOLIDATION_NOT_ALLOWED": "동의 없음", "ROUTE_UNAVAILABLE": "경로 없음",
    "REVIEW_REQUIRED": "검토 필요",
}


def _time(value):
    return datetime.fromisoformat(value).astimezone(timezone(timedelta(hours=9))).strftime("%H:%M")


def _won(value):
    return f"{value:,}원" if value is not None else "미확인"


def _choice(candidate, order, selected):
    if candidate["eligible"]:
        label = f'{candidate["rank"]}순위'
    else:
        label = _REASON.get(candidate["reason_codes"][0], "제외")
    route = f'{escape(order["origin_hub_id"])} → {escape(order["destination_hub_id"])}'
    return f"""
      <button aria-pressed="{str(selected).lower()}">
        <span><b>{escape(order['request_id'])}</b> <strong>{route}</strong></span>
        <span class="tag {'yes' if candidate['eligible'] else ''}">{label}</span>
        <span>{order['weight_kg']:,}kg</span>
        <span>{_won(candidate['additional_profit_krw'])}</span>
      </button>"""


def _cargo(order):
    return " · ".join(dict.fromkeys(escape(item["cargo_category"] or "미분류") for item in order["items"]))


def _explain(issue, orders):
    if issue["code"] == "DELIVERY_DEADLINE":
        finish, limit = _time(issue["finished_at"]), _time(issue["deadline_at"])
        return (f'{escape(issue["request_id"])}번 하차가 {finish}에 끝납니다. '
                f'마감 {limit}보다 {-issue["slack_min"]}분 늦습니다.')
    if issue["code"] == "CARGO_INCOMPATIBLE" and "request_ids" in issue:
        pair = "과 ".join(f"{escape(rid)}번({_cargo(orders[rid])})" for rid in issue["request_ids"])
        return f"시연 규칙은 {pair}의 혼적을 허용하지 않습니다."
    if issue["code"] == "REVERSE_DIRECTION":
        order = orders[issue["request_id"]]
        start, end = escape(order["origin_hub_id"]), escape(order["destination_hub_id"])
        return f"기존 경로는 {end} → {start} 방향입니다. {start}에서 싣고 {end}에서 내리려면 되돌아가야 합니다."
    return escape(issue["detail"])


def _verdict(candidate, orders):
    if candidate["eligible"]:
        peak = max(candidate["proposed_segments"], key=lambda s: s["loaded_weight_kg"])
        path = f'{escape(peak["from_hub_id"])} → {escape(peak["to_hub_id"])}'
        return (f'<p class="verdict">{path} 구간에서 적재량이 {peak["loaded_weight_kg"]:,}kg으로 가장 많습니다. '
                '모든 주문을 마감까지 내릴 수 있습니다.</p>')
    issues = [_explain(issue, orders) for issue in candidate["issues"]]
    message = f'<p class="verdict fail">{issues[0]}</p>'
    if len(issues) > 1:
        rest = "".join(f"<li>{detail}</li>" for detail in issues[1:])
        message += f'<details><summary>다른 사유 {len(issues)-1}건</summary><ul>{rest}</ul></details>'
    return message


def _summary(candidate, orders, baseline):
    order = orders[candidate["request_id"]]
    route = f'{escape(order["origin_hub_id"])} → {escape(order["destination_hub_id"])}'
    cargo = _cargo(order)
    label = f'제안 {candidate["rank"]}순위' if candidate["eligible"] else "제안 제외"
    finish = _time(baseline["stops"][-1]["planned_departure_at"])
    stops = candidate["proposed_stops"]
    finish_text = f'{finish} → {_time(stops[-1]["planned_departure_at"])}' if stops else f'기존 {finish}'
    empty_delta = candidate["empty_delta_min"]
    empty = f"공차 주행 {-empty_delta}분 감소" if empty_delta else "공차 주행 변화 없음"
    change = f'{candidate["detour_min"]}분 추가 · {empty}' if stops else "추가 경로 없음"
    slack = candidate["delivery_slack_min"]
    margin = "비교 불가" if slack is None else f"{abs(slack)}분 " + ("여유" if slack >= 0 else "초과")
    fare = _won(candidate["additional_fare_krw"])
    cost = _won(candidate["additional_cost_krw"])
    return f"""
    <div class="row">
      <h2><span class="tag {'yes' if candidate['eligible'] else ''}">{label}</span> {route}</h2>
      <span>요청 {escape(order['request_id'])} · {cargo} {order['weight_kg']:,}kg</span>
    </div>
    {_verdict(candidate, orders)}
    <div class="metrics">
      <div>예상 추가 순수익<b>{_won(candidate['additional_profit_krw'])}</b>
        <small>운임 {fare} − 운행비 {cost}</small></div>
      <div>마지막 하차 완료<b>{finish_text}</b><small>{change}</small></div>
      <div>기존 주문 마감<b class="{'late' if slack is not None and slack < 0 else ''}">{margin}</b>
        <small>최소 여유 시간 기준</small></div>
    </div>"""


def _loads(candidate, baseline, limit):
    rows = []
    segments = candidate["proposed_segments"]
    for index, previous in enumerate(baseline["segments"]):
        path = f'{escape(previous["from_hub_id"])} → {escape(previous["to_hub_id"])}'
        start = previous["loaded_weight_kg"]
        extra, state = 0, ""
        display = f"기존 {start:,}kg"
        room = f'잔여 {previous["remaining_capacity_kg"]:,}kg'
        if segments:
            current = segments[index]
            weight = current["loaded_weight_kg"]
            remaining = current["remaining_capacity_kg"]
            extra = min(weight, limit) - start
            display = f"{start:,} → <strong>{weight:,}kg</strong>"
            room = f"잔여 {remaining:,}kg"
            if remaining < 0:
                room, state = f"{-remaining:,}kg 초과", "late"
            elif weight > start:
                state = "added"
        rows.append(f"""
          <div class="segment {state}">
            <b>{path}</b>
            <div class="track" aria-hidden="true">
              <i style="width:{start/limit:.3%}"></i><i style="width:{extra/limit:.3%}"></i>
            </div>
            <span>{display}</span><b>{room}</b>
          </div>""")
    return f"""
    <div class="row">
      <h3>구간별 적재량</h3>
      <div class="legend"><i></i>기존 {'<i></i>추가' if segments else ''} <b>한도 {limit:,}kg</b></div>
    </div>
    {''.join(rows)}"""


def _visit(stop):
    if not stop:
        return "—"
    return _time(stop["planned_arrival_at"]) + " – " + _time(stop["planned_departure_at"])


def _schedule(candidate, baseline, orders):
    rows = []
    stops = candidate["proposed_stops"]
    for index, previous in enumerate(baseline["stops"]):
        current = stops[index] if stops else None
        drops = []
        for action in (current or previous)["actions"]:
            if action["action_type"] != "DROPOFF":
                continue
            rid = action["request_id"]
            deadline = orders[rid]["delivery_deadline_at"]
            finish = action["finished_at"]
            late = deadline and datetime.fromisoformat(finish) > datetime.fromisoformat(deadline)
            state = "late" if late else "added" if rid == candidate["request_id"] else ""
            drops.append(f'<div class="{state}">{escape(rid)} · <b>{_time(finish)}</b> / {_time(deadline) if deadline else "—"}'
                         f'{" 초과" if late else ""}</div>')
        rows.append(f"""
          <tr><th scope="row">{escape(previous['hub_id'])}</th>
            <td>{_visit(previous)}</td><td>{_visit(current)}</td><td>{''.join(drops) or '—'}</td></tr>""")
    note = "추가했을 때의 주문별 하차 시각입니다." if stops else "추가 경로가 없어 기존 주문의 하차 시각을 표시합니다."
    return f"""
    <div class="row"><h3>방문 시각과 배송 마감</h3><span>도착 – 작업 완료</span></div>
    <table aria-label="방문지별 기존 시각과 추가 후 시각 비교">
      <thead><tr><th>방문지</th><th>기존</th><th>추가 후</th><th>주문 · 하차 완료 / 마감</th></tr></thead>
      <tbody>{''.join(rows)}</tbody>
    </table>
    <p class="note">{note} 한 곳에서 여러 주문을 차례로 처리할 수 있습니다.</p>"""


def _board(batch, trip, orders, initial):
    choices, panels = [], []
    baseline = batch["baseline"]
    candidates = sorted(batch["candidates"], key=lambda c: (c["rank"] or float("inf"), c["request_id"]))
    for index, candidate in enumerate(candidates):
        order = orders[candidate["request_id"]]
        choices.append(_choice(candidate, order, index == 0))
        panels.append(f"""
        <article {'' if index == 0 else 'hidden'}>
          {_summary(candidate, orders, baseline)}
          <section>{_loads(candidate, baseline, trip['capacity_kg'])}</section>
          <section>{_schedule(candidate, baseline, orders)}</section>
        </article>""")
    route = " → ".join(escape(stop["hub_id"]) for stop in baseline["stops"])
    count = sum(a["action_type"] == "PICKUP" for s in baseline["stops"] for a in s["actions"])
    return f"""
    <div class="board" {'' if initial else 'hidden'}>
      <div class="trip"><b>기사 {escape(batch['driver_id'])} · 확정 {count}건</b>
        <span>{route}</span><span>경로 {batch['base_route_revision']}차</span></div>
      <aside>
        <div class="row"><h3>추가 요청 {len(choices)}건</h3><span>예상 추가 순수익</span></div>
        <div role="group" aria-label="검사할 요청">{''.join(choices)}</div>
        <p>조건을 통과한 요청을 예상 추가 순수익이 큰 순서로 보여 줍니다.
          순수익이 같으면 빈 차로 달리는 시간, 그다음에는 운행이 늘어나는 시간이 짧은 순서입니다.</p>
      </aside>
      <div class="results" aria-live="polite">{''.join(panels)}</div>
    </div>"""


def render(data: dict) -> str:
    """모델이 계산한 두 경로 차수의 판정만 전환하며 서버 연결이나 실제 수락은 하지 않는다."""
    source = data["input"]
    trip = source["trip"]
    orders = {order["request_id"]: order for order in trip["orders"] + source["requests"]}
    initial, after = data["initial"], data["after"]
    tabs = "".join(
        f'<button aria-pressed="{str(index == 0).lower()}">{name} '
        f'<b>{len(batch["ranked_request_ids"])}건 제안</b></button>'
        for index, (name, batch) in enumerate((("처음 검사", initial), ("1061 수락 후", after)))
    )
    html = _HEADER + tabs + "</nav></header>" + _board(initial, trip, orders, True) + _board(
        after, trip, orders, False
    ) + _FOOTER
    return "\n".join(line.rstrip() for line in html.splitlines()) + "\n"


_HEADER = """<!doctype html>
<html lang="ko">
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>이음로 · 혼적 검사 | 시나리오 6</title>
<style>
*{box-sizing:border-box}
:root{--ink:#152f47;--dim:#526779;--line:#d9e2e9;--green:#006957;--mint:#e1f6ee;--red:#ac3525}
body{margin:0;background:#eff4f7;color:var(--ink);font:15px/1.5 system-ui,"Malgun Gothic",sans-serif;
     font-variant-numeric:tabular-nums;letter-spacing:-.025em;word-break:keep-all;overflow-wrap:anywhere}
main{max-width:1160px;margin:auto;padding:26px}
h1,h2,h3,p{margin:0}
h1{font-size:clamp(25px,3vw,32px);line-height:1.3;letter-spacing:-.05em}
h2{font-size:23px;display:flex;align-items:center;gap:12px}
h3{font-size:17px}
header,.row,.trip,nav,.brand,.legend{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
header,.row{justify-content:space-between}
.brand{color:var(--green);font-weight:700;font-size:14px;margin-bottom:5px}
.brand svg{width:25px;height:19px}
button{font:inherit;color:inherit;letter-spacing:inherit;cursor:pointer;background:white;
       border-radius:11px;border:1px solid var(--line);transition:background .18s}
button:hover{border-color:var(--green)}
button:focus-visible,summary:focus-visible{outline:3px solid #3775d7;outline-offset:2px}
nav button{font-size:14px;padding:12px 15px;font-weight:650}
nav b{margin-left:10px;color:var(--green)}
nav [aria-pressed=true]{background:var(--ink);color:white;border-color:var(--ink)}
nav [aria-pressed=true] b{color:#80efcd}
.board{display:grid;grid-template-columns:302px minmax(0,1fr);gap:16px}
.trip{grid-column:1/-1;margin-top:20px;padding:13px 18px;border:1px solid var(--line);
      border-radius:12px;background:#e4ebf1;font-size:14px;gap:16px}
.trip span:last-child{margin-left:auto;color:var(--dim);font-size:13px}
.row>span,.legend,aside p,.note,footer{font-size:13px;color:var(--dim)}
aside .row{padding:4px 2px 10px}
aside button{display:grid;grid-template-columns:1fr auto;width:100%;align-items:center;
             padding:14px 16px;text-align:left;gap:5px 10px;margin-bottom:8px}
aside button b{color:var(--dim);font-size:13px;margin-right:3px}
aside button span:nth-child(even){justify-self:end}
aside button span:nth-child(3),aside button span:last-child{color:var(--dim);font-size:14px}
aside button span:last-child{font-weight:600}
aside [aria-pressed=true]{box-shadow:inset 0 0 0 1px var(--green);background:#f2fffa;border-color:var(--green)}
.tag{font-size:13px;font-weight:700;color:var(--red);background:#fff0e9;
     line-height:1.5;border-radius:7px;padding:4px 9px}
.tag.yes,.verdict{background:var(--mint);color:var(--green)}
aside p{line-height:1.7;margin:16px 4px}
article{padding:20px 24px;border-radius:16px;background:white;border:1px solid var(--line)}
.verdict{margin:14px 0 0;font-size:14px;padding:11px 14px;font-weight:600;border-radius:8px}
.verdict.fail{color:#9c331e;background:#ffefe6}
details{margin:6px 0;font-size:13px;color:var(--dim)}
summary{cursor:pointer}
ul{margin:6px 0;padding-left:20px}
.metrics{display:grid;grid-template-columns:1.15fr 1fr .85fr;margin-top:16px}
.metrics div{color:var(--dim);font-size:13px;padding-left:18px;border-left:1px solid var(--line)}
.metrics div:first-child{padding:0;border:none}
.metrics b{display:block;font-size:20px;color:var(--ink)}
.metrics small{font-size:13px}
section{border-top:1px solid var(--line);padding-top:16px;margin-top:16px}
.legend i{height:10px;width:10px;border-radius:3px}
.legend i:nth-child(2),.legend b{margin-left:7px}
.segment{display:grid;grid-template-columns:92px 1fr 139px 90px;align-items:center;
         gap:12px;margin:14px 0 4px;font-size:14px}
.track{background:#e7eef2;display:flex;height:15px;border-radius:4px;overflow:hidden;position:relative}
.track i:first-child,.legend i:first-child{background:#395d7b}
.track i:last-child,.legend i:nth-child(2){background:#00ac88}
.segment span,.segment b:last-child{text-align:right}
.segment b:last-child{font-size:13px}
.segment:not(.added,.late) b:last-child{font-weight:500;color:var(--dim)}
.added{color:var(--green)}
.late,.metrics .late{color:var(--red);font-weight:700}
.late .track:after{content:"";position:absolute;right:0;width:5px;height:100%;background:#c44535}
table{border-collapse:collapse;width:100%;margin:12px 0 8px;font-size:14px;text-align:center}
thead{background:#eff4f7;color:var(--dim);font-size:13px}
td,th{padding:6px 4px;border-bottom:1px solid #e6edf2}
td:nth-child(2){color:var(--dim)}
td:nth-child(3){font-weight:650}
.note{margin-top:12px}
footer{margin:16px 2px}
[hidden]{display:none!important}
@media(max-width:980px){
  main{padding:18px}
  .board{grid-template-columns:244px minmax(0,1fr);gap:12px}
  aside button{padding:12px 9px;font-size:13px;gap:5px}
  aside button b,.tag{font-size:12px}
  .tag{padding:4px 6px}
  article{padding:16px}
  .metrics b{font-size:17px}
  .metrics div{padding-left:9px}
  .metrics small{font-size:12px}
  .segment{gap:8px;grid-template-columns:77px 1fr 123px 80px;font-size:13px}
  .segment b:last-child,.note,table,thead{font-size:12px}
}
@media(max-width:820px){
  .board{grid-template-columns:1fr}
  .trip{margin-top:12px;gap:6px 14px;padding:10px 14px}
  aside .row,aside p{display:none}
  aside [role=group]{display:flex;gap:5px}
  aside button{display:block;flex:1;min-width:0;padding:9px 1px;margin:0;text-align:center;border-radius:9px}
  aside button b{display:block;margin:0 0 5px;font-size:14px}
  aside strong,aside button span:nth-child(n+3){display:none}
  .tag{display:inline-block}
  nav{flex:1;justify-content:end}
}
@media(max-width:630px){
  main{padding:14px 10px}
  .board{gap:10px}
  nav{flex-basis:100%;gap:5px;margin-top:5px}
  nav button{flex:1;padding:10px 3px;font-size:13px}
  nav b{margin-left:4px}
  .trip{font-size:13px}
  .trip span:nth-child(2){order:3;width:100%}
  article{padding:14px 12px}
  h2{font-size:19px;gap:8px}
  .row{gap:4px}
  h3{font-size:15px}
  .verdict{font-size:13px;padding:9px 11px;margin-top:10px}
  .metrics{grid-template-columns:1.1fr 1fr;gap:10px;margin-top:12px}
  .metrics div{font-size:12px}
  .metrics div:first-child{grid-column:1/-1;display:flex;align-items:baseline;gap:4px 8px;flex-wrap:wrap}
  .metrics div:nth-child(2){padding-left:0;border:none}
  .metrics b{font-size:16px}
  .legend,.row>span{font-size:12px}
  .segment{grid-template-columns:1fr auto auto;margin-top:12px;gap:4px 8px}
  .track{grid-row:2;grid-column:1/-1;height:12px}
  section{padding-top:12px;margin-top:13px}
  td,th{padding:6px 1px}
  td:last-child{width:38%}
  .note,footer{font-size:12px}
}
@media(max-width:400px){
  .tag,table,thead{font-size:11px}
  .tag{padding:4px 2px}
  .segment,.segment b:last-child{font-size:12px}
  nav button{font-size:12px}
}
@media(prefers-reduced-motion:reduce){button{transition:none}}
</style>
<main>
  <header>
    <div>
      <div class="brand">
        <svg viewBox="0 0 26 20" fill="none" stroke="currentColor" stroke-width="2.5" aria-hidden="true">
          <path d="M7 16h10a3 3 0 0 0 0-6H9a3 3 0 0 1 0-6h10"/>
          <circle cx="4" cy="16" r="2.5"/><circle cx="22" cy="4" r="2.5"/>
        </svg> 이음로　/　혼적 검사 · 시나리오 6
      </div>
      <h1>함께 실을 화물</h1>
    </div>
    <nav aria-label="혼적 검사 단계">"""


_FOOTER = """
  <footer>내부 검증용 가상 데이터 · 시각은 한국 기준입니다. 저장된 검사 결과만 보여 주며 실제 배차를 변경하지 않습니다.</footer>
</main>
<script>
function bind(buttons, panels) {
  buttons.forEach((button, index) => {
    button.onclick = () => {
      buttons.forEach((item, i) => item.setAttribute("aria-pressed", i === index));
      panels.forEach((panel, i) => panel.hidden = i !== index);
    };
  });
}
const boards = document.querySelectorAll(".board");
bind(document.querySelectorAll("nav button"), boards);
boards.forEach(board => bind(board.querySelectorAll("aside button"), board.querySelectorAll("article")));
</script>
</html>
"""
