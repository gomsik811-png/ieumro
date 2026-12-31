"""공유 시연 ZIP의 기본 요청 3건을 내부 검증용 독립 HTML로 표시한다."""

from datetime import datetime, timedelta, timezone
from html import escape


_HUB = {"YI": "용인", "HS": "화성", "DJ": "대전", "BS": "부산", "GJ": "광주 북구", "GN": "강릉"}
_LABEL = {
    "ROUTE": "다른 노선", "TYPE": "차종 불일치", "CAPACITY": "적재 초과",
    "CARGO_DIMENSIONS": "화물 크기·배치 불가",
    "CARGO_PLACEMENT_REVIEW": "적재 배치 확인 필요",
    "TOO_EARLY": "도착 불가", "TOO_LATE": "완료 지연", "OVERLAP": "일정 겹침",
    "MISSING_DATA": "정보 부족", "OFF_DUTY": "콜 중지", "DISTANCE_LIMIT": "거리 초과",
}
# 아래 설명은 시연 자료의 drivers.csv를 바탕으로 작성한 사례별 해설이다.
_NOTES = {
    "1041": [
        ("D3 · 적재 가능", "최대 3,000kg을 실을 수 있어 요청 중량 2,000kg을 충족합니다."),
        ("D1 · 적재 초과", "차량의 적재 한도가 1,000kg이라 같은 노선이어도 운송할 수 없습니다."),
    ],
    "1042": [
        ("A · 10:30 도착", "10:20에 근무를 시작해 상차지까지 10분 걸립니다."),
        ("B · 11:00 도착", "10:40에 근무를 시작해 상차지까지 20분 걸립니다."),
        ("C · 13:50 근무 종료", "10시에 바로 실어도 하차를 마치면 14시입니다. 근무 시간을 10분 넘깁니다."),
    ],
    "1043": [
        ("F · 반대 방향", "요청은 광주에서 강릉으로 가지만, 기사는 강릉에서 광주로 갑니다."),
        ("시간만 바꾸면 될까요?", "등록된 기사 중 광주에서 강릉으로 가는 기사가 없어 세 시각 모두 후보가 없습니다."),
    ],
}


def _time(value, fmt="%H:%M"):
    return datetime.fromisoformat(value).astimezone(timezone(timedelta(hours=9))).strftime(fmt)


def _match(slot):
    return sorted(slot["eligible_ids"]) == sorted(slot["expected_ids"])


def _ids(ids):
    return " · ".join(map(escape, sorted(ids))) or "없음"


def _card(slot, index):
    time = _time(slot["pickup_at"])
    count = len(slot["eligible_ids"])
    return f"""
    <button class="slot" type="button" aria-pressed="{str(index == 0).lower()}">
      <span><b>{time}</b> 상차</span>
      <strong>{count}<small>명</small></strong>
      <span>하차 완료 <b>{_time(slot['expected_unload_at'])}</b></span>
      <span class="{'pass' if _match(slot) else 'fail'}">
        기준 {len(slot['expected_ids'])}명 · {'일치' if _match(slot) else '불일치'}
      </span>
    </button>"""


def _detail(slot, index):
    changes = []
    for key, label in [("added_ids", "새 후보"), ("lost_ids", "제외된 후보")]:
        if slot[key]:
            changes.append(f"{label} {_ids(slot[key])}")
    delta = "첫 시각" if not index else "직전 대비 " + (", ".join(changes) or "변동 없음")
    return f"""
    <div class="detail" {'' if not index else 'hidden'}>
      <b>{_time(slot['pickup_at'])} 후보</b> {_ids(slot['eligible_ids'])}
      <span>{delta}</span><span>기준 후보 {_ids(slot['expected_ids'])}</span>
    </div>"""


def _matrix(slots):
    columns = [{d["driver_id"]: d for d in s["drivers"]} for s in slots]

    def other_route(key):
        return all(key not in col or col[key]["primary_reason"] == "ROUTE" for col in columns)

    ids = sorted(set().union(*columns), key=lambda k: (other_route(k), k))
    headers = "".join(f'<th scope="col">{_time(s["pickup_at"])}</th>' for s in slots)
    rows = []
    for key in ids:
        cells = []
        for col in columns:
            if key not in col:
                cells.append("<td>미조회</td>")
                continue
            reason = col[key]["primary_reason"]
            codes = " · ".join(_LABEL[c] for c in col[key]["reason_codes"])
            style = "yes" if not reason else "other" if reason == "ROUTE" else ""
            remaining = col[key]["remaining_min"]
            if reason == "TOO_LATE" and remaining < 0:
                label = f"{-remaining}분 초과"
            else:
                label = _LABEL[reason] if reason else f"가능 +{remaining}분"
            cells.append(f'<td class="{style}" title="{codes or label}">{label}</td>')
        rows.append(f'<tr><th scope="row">{escape(key)}</th>{"".join(cells)}</tr>')
    return f"""<table aria-label="기사별 상차 시각 판정">
      <thead><tr><th scope="col">기사</th>{headers}</tr></thead>
      <tbody>{''.join(rows)}</tbody>
    </table>"""


def _panel(report, selected):
    request, slots = report["request"], report["slots"]
    vehicle = {"DRY": "일반", "COLD": "냉장"}[request["required_type"]]
    duration = sum(request[k] for k in ("load_min", "drive_min", "unload_min"))
    notes = "".join(f'<dt>{name}</dt><dd>{note}</dd>' for name, note in _NOTES[request["request_id"]])
    return f"""
    <section {'' if selected else 'hidden'}>
      <div class="line">
        <h2>상차 시각별 후보</h2>
        <p>{vehicle} {request['weight_kg']:,}kg · 상하차 포함 {duration}분</p>
      </div>
      <div class="slots">{''.join(_card(s, i) for i, s in enumerate(slots))}</div>
      <div aria-live="polite">{''.join(_detail(s, i) for i, s in enumerate(slots))}</div>
      <p class="guide">시각을 누르면 아래 표에서 해당 열이 강조됩니다.
        요청의 상차 시각은 {_time(request['selected_pickup_at'])} 그대로입니다.</p>
      <div class="grid">
        <div>
          <h2>기사별 조건 검사</h2>
          {_matrix(slots)}
          <p>‘가능’ 옆 숫자는 하차 후 남는 근무 시간입니다. 제외된 칸에 마우스를 올리면 모든 사유가 보입니다.</p>
        </div>
        <aside>
          <h2>판정 근거</h2>
          <dl>{notes}</dl>
        </aside>
      </div>
      <footer>평가 시각 {_time(report['evaluated_at'], '%Y.%m.%d %H:%M')} KST · 공유 시연 자료의 가상 기사 기준
      <br>후보 수는 운송 조건을 충족하는 기사 수입니다. 제안 발송과 실제 배차는 진행하지 않습니다.</footer>
    </section>"""


def render(reports: list[dict]) -> str:
    """기준 인원과 기사 ID를 함께 대조한다. 외부 리소스나 서버가 필요 없다."""
    slots = [slot for report in reports for slot in report["slots"]]
    matched = sum(map(_match, slots))
    tabs, panels = [], []
    for report in reports:
        request = report["request"]
        key = request["request_id"]
        route = f'{_HUB[request["origin_hub_id"]]} → {_HUB[request["destination_hub_id"]]}'
        selected = key == "1042"
        tabs.append(f'<button type="button" aria-pressed="{str(selected).lower()}">'
                    f'<span>#{escape(key)}</span>{route}</button>')
        panels.append(_panel(report, selected))
    return f"""<!doctype html>
<html lang="ko">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>이음로 · 기사 조건 검사와 시간대 비교</title>
<style>{_CSS}</style>
<main>
  <header class="line">
    <div><b>이음로　/　내부 검증용</b><h1>기사 조건 검사와 시간대 비교</h1></div>
    <div class="badge {'pass' if matched == len(slots) else 'fail'}">
      후보 수와 기사 ID 일치　<strong>{matched} / {len(slots)}</strong>
    </div>
  </header>
  <nav aria-label="요청 선택">{''.join(tabs)}</nav>
{''.join(panels)}
</main>
<script>{_JS}</script>
</html>
"""


_JS = """
const panels = document.querySelectorAll("section");
const tabs = document.querySelectorAll("nav button");
tabs.forEach((tab, i) => tab.addEventListener("click", () => {
  tabs.forEach((button, j) => button.setAttribute("aria-pressed", i === j));
  panels.forEach((panel, j) => panel.hidden = i !== j);
}));
panels.forEach(panel => {
  const buttons = panel.querySelectorAll(".slot");
  const details = panel.querySelectorAll(".detail");
  function choose(i) {
    buttons.forEach((button, j) => button.setAttribute("aria-pressed", i === j));
    details.forEach((detail, j) => detail.hidden = i !== j);
    panel.querySelectorAll("tr").forEach(row => {
      Array.from(row.cells).forEach((cell, j) => cell.classList.toggle("active", j === i + 1));
    });
  }
  buttons.forEach((button, i) => button.addEventListener("click", () => choose(i)));
  choose(0);
});
"""


_CSS = """
*{box-sizing:border-box}
[hidden]{display:none!important}
body{margin:0;background:#f3f6f9;color:#182d44;font:15px/1.5 system-ui,"Malgun Gothic",sans-serif;
     font-variant-numeric:tabular-nums;letter-spacing:-.02em;word-break:keep-all}
main{max-width:1070px;margin:auto;padding:30px}
h1,h2,p,dl,dd{margin:0}
header b{color:#00695c;font-size:14px}
h1{font-size:clamp(22px,3vw,31px);letter-spacing:-.06em;margin-top:4px}
h2{font-size:18px;letter-spacing:-.04em}
p,footer,dd,.detail span{color:#50637a;font-size:14px}
.line,.detail{display:flex;align-items:center;justify-content:space-between;gap:6px;flex-wrap:wrap}
.badge{border-radius:10px;font-weight:600;padding:9px 15px;font-size:14px}
.badge strong{font-size:18px;vertical-align:middle}
.pass{background:#daf4ed;color:#006450}
.fail{background:#ffe2da;color:#9e290e}
nav,.slots{display:grid;grid-auto-columns:minmax(0,1fr);grid-auto-flow:column;gap:10px}
nav{margin:22px 0 12px}
button{font:inherit;border:1px solid #cfdae4;border-radius:11px;background:white;color:inherit;
       cursor:pointer;letter-spacing:inherit;transition:background .16s}
button:hover{border-color:#00695c}
button:focus-visible{outline:3px solid #3469de;outline-offset:2px}
nav button{padding:12px 6px;font-weight:650}
nav span{display:inline-block;opacity:.8;margin-right:12px;font-size:13px}
nav [aria-pressed=true]{background:#182d44;border-color:#182d44;color:white}
section{background:white;padding:24px;border-radius:17px;box-shadow:0 3px 20px #14253f08}
.slots{margin-top:13px}
.slot{display:grid;grid-template-columns:1fr auto;align-items:center;gap:4px;
      color:#50637a;text-align:left;padding:13px 16px;font-size:13px}
.slot b,.slot strong{color:#182d44}
.slot span:first-child b{font-size:20px}
.slot strong{font-size:26px;text-align:right}
.slot small{font-size:15px;margin-left:3px}
.slot span:last-child{border-radius:5px;font-weight:600;padding:2px 6px;text-align:center}
.slot[aria-pressed=true]{border-color:#007665;background:#f0fbf8;box-shadow:inset 0 0 0 1px #007665}
.slot[aria-pressed=true] strong{color:#006450}
.detail{background:#f3f6f9;border-radius:8px;padding:11px 15px;margin-top:10px;justify-content:flex-start;gap:12px}
.detail span:last-child{margin-left:auto}
.guide,table+p{font-size:13px;margin-top:9px}
.grid{display:grid;grid-template-columns:minmax(0,1.85fr) minmax(235px,1fr);gap:26px;margin-top:24px}
table{width:100%;border-collapse:collapse;text-align:center;table-layout:fixed;margin-top:11px;font-size:14px}
th,td{padding:7px 0;border-bottom:1px solid #e3eaf0}
tr th:first-child{width:14%}
thead th{background:#f3f6f9}
td{color:#455871}
.other{color:#657484}
.active{background:#eff9f7}
thead .active{background:#00695c;color:white}
.yes{color:#006450;font-weight:750;background:#d8f7ea}
aside{padding:18px 22px;border-radius:12px;background:#f3f6f9;align-self:start}
dt{font-weight:700;margin:15px 0 4px;color:#00695c}
dd{line-height:1.65}
footer{border-top:1px solid #e3eaf0;padding-top:14px;margin-top:20px;font-size:13px}
@media(max-width:880px){
  .slot{grid-template-columns:1fr;text-align:center;padding:8px 4px}
  .slot strong{text-align:center}
  .grid{grid-template-columns:1fr}
  nav span{display:block;margin:0}
}
@media(max-width:640px){
  main{padding:15px 9px}
  .badge{font-size:13px;padding:3px 9px}
  .badge strong{font-size:15px}
  nav{margin:12px 0 8px}
  nav,.slots{gap:5px}
  nav button{font-size:13px;padding:8px 0}
  section{padding:15px 10px}
  .slot{font-size:12px}
  .slot span:first-child b{font-size:16px}
  .slot span:last-child{padding:3px 0;font-size:11px}
  .detail{padding:9px 11px;gap:6px;font-size:14px}
  .detail span,table{font-size:12px}
  .grid{gap:14px;margin-top:15px}
}
"""
