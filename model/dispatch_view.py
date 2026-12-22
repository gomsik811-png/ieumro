"""1042번 DB 시험 결과를 네트워크 없이 재생하는 내부 검토 화면."""

import json


def render(data: dict) -> str:
    """시험에서 저장한 단계만 표시한다. 브라우저에서 배차를 다시 계산하지 않는다."""
    if not data["cases"] or any(not case["steps"] for case in data["cases"]):
        raise ValueError("각 시나리오에 기록된 단계가 필요합니다.")
    payload = json.dumps(data["cases"], ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    return _HTML.replace("__CASES__", payload.replace("<", r"\u003c"))


_HTML = """<!doctype html>
<html lang="ko">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>이음로 · 등급별 공개와 재매칭</title>
<style>
*{box-sizing:border-box}
body{margin:0;color:#182d44;background:#f3f6f9;font:15px/1.55 system-ui,"Malgun Gothic",sans-serif;
     font-variant-numeric:tabular-nums;letter-spacing:-.025em;word-break:keep-all;overflow-wrap:anywhere}
main{max-width:1080px;margin:auto;padding:28px}
h1,h2,h3,p{margin:0}
h1{font-size:clamp(24px,3.3vw,32px);letter-spacing:-.055em}
h2{font-size:20px}
h3{font-size:17px}
header,.line,.controls,.summary,.notice{display:flex;gap:10px;align-items:center;flex-wrap:wrap}
header,.line,.summary{justify-content:space-between}
header b,.eyebrow{color:#00695c;font-size:14px}
.route{padding:9px 14px;border-radius:10px;font-weight:650;background:#daf4ed;color:#006450}
button{font:inherit;color:inherit;background:white;cursor:pointer;border:1px solid #cfdae4;
       font-weight:650;border-radius:10px;letter-spacing:inherit;padding:8px 13px;transition:background .17s}
button:hover:not(:disabled){border-color:#007665}
button:focus-visible{outline:3px solid #306adc;outline-offset:2px}
button:disabled{opacity:.45;cursor:default}
nav{display:grid;grid-template-columns:repeat(auto-fit,minmax(135px,1fr));gap:8px;margin:20px 0 12px}
nav button{padding:11px 7px;font-size:14px}
nav button[aria-pressed=true]{background:#182d44;color:white;border-color:#182d44}
section{border-radius:18px;background:white;padding:24px;box-shadow:0 4px 20px #14253f08}
p,footer,.meta,.legend,.driver span{color:#53687d;font-size:14px}
#note{margin:5px 0 16px}
.controls{gap:6px;font-size:14px}
#play{background:#00695c;border-color:#00695c;color:white;min-width:95px}
#steps{display:flex;flex-wrap:wrap;gap:6px;margin:10px 0}
#steps button{flex:1 0 64px;padding:8px 4px;font-size:14px;background:#f4f7fa;border:1px solid #e3eaf0}
#steps button[aria-pressed=true]{border-color:#007665;background:#e0f7f0;color:#005a4d;
                                 box-shadow:inset 0 0 0 1px #007665}
.notice{border-radius:10px;padding:13px 16px;background:#edf6f5;color:#163946;flex-wrap:nowrap}
#time{font-size:20px;font-weight:750;color:#00695c;flex:none;white-space:nowrap}
#event{font-weight:600;padding-left:13px;border-left:1px solid #b7d5d1}
.summary{display:grid;grid-template-columns:1fr 1fr 1.3fr 1fr 1fr;margin:17px 0 22px;gap:0}
.summary div{border-right:1px solid #dfe7ee;padding:0 16px}
.summary div:first-child{padding-left:0}
.summary div:last-child{border:none}
.summary b{display:block;font-size:19px}
.summary span{font-size:13px;color:#50637a}
.legend{font-size:13px}
.legend i{display:inline-block;height:10px;width:10px;border:2px solid #557288;border-radius:50%;margin-right:3px}
.legend i:last-of-type{margin-left:12px;background:#008574;border-color:#008574;border-radius:2px}
.track,.axis{display:grid;grid-template-columns:202px minmax(0,1fr) 116px;gap:22px;align-items:center}
.track{min-height:64px;padding:9px 0;border-top:1px solid #e4ebf1}
.axis{margin:11px 0 4px;color:#63768a;font-size:12px}
.axis div{display:flex;justify-content:space-between}
.driver b,.driver span{display:block}
.driver span{font-size:13px}
.rail{position:relative;height:10px;border-radius:6px;background:#e7edf2}
.rail:before{content:"";position:absolute;left:var(--opening);height:100%;width:var(--duration);
             background:#008574;border-radius:5px;transition:width .35s}
.rail:after{content:"";position:absolute;top:-2px;left:var(--opening);width:10px;height:10px;
            border:2px solid #557288;border-radius:50%;background:white;transform:translateX(-50%)}
.needle{position:absolute;left:var(--now);width:2px;top:-9px;height:28px;background:#16334a;z-index:1;
        transition:left .35s}
.result{font-size:13px;padding:6px 3px;text-align:center;border-radius:8px;font-weight:700;
        color:#526579;background:#eff3f7}
.result[data-state=OPEN]{background:#d7f5ec;color:#005c4f}
.result[data-state=PAUSED]{background:#fff1d3;color:#79530b}
.result[data-state=ACCEPTED]{background:#00695c;color:white}
.result[data-state=REJECTED],.result[data-state=EXPIRED],.result[data-state=INELIGIBLE]{
    background:#fff1e0;color:#94510c}
.empty{margin:12px 0;background:#f3f6f9;padding:22px;text-align:center;border-radius:9px}
footer{border-top:1px solid #dfe7ee;padding-top:13px;font-size:13px}
@media(max-width:760px){
  main{padding:16px 10px}
  section{padding:16px}
  .route{font-size:13px;padding:6px 10px}
  nav{grid-template-columns:repeat(3,minmax(0,1fr));gap:5px;margin:14px 0 10px}
  nav button{font-size:13px;padding:8px 4px}
  .track,.axis{grid-template-columns:116px minmax(0,1fr) 94px;gap:14px}
  .summary div{padding:0 6px;text-align:center}
  .summary b{font-size:15px}
  #note{font-size:13px}
}
@media(max-width:520px){
  .line{gap:6px}
  .controls{width:100%;font-size:13px}
  .controls button{flex:1;padding:8px}
  #steps button{font-size:13px;flex-basis:54px}
  #time{font-size:16px}
  .notice{padding:10px 11px;display:block}
  #event{display:block;border:0;font-size:14px;padding:0}
  .summary{margin:15px 0;grid-template-columns:1fr 1fr 1.2fr .8fr .8fr}
  .summary div{padding:0 2px}
  .summary span{font-size:11px}
  .summary b{font-size:13px}
  .track,.axis{grid-template-columns:minmax(0,1fr) 90px;gap:7px 14px}
  .axis div{grid-column:1/-1}
  .driver b,.driver span{display:inline;font-size:12px}
  .driver b{margin-right:5px}
  .track{padding:10px 0 16px}
  .rail{grid-column:1/-1;grid-row:2;margin:3px 7px 0}
  .result{font-size:12px;padding:4px}
  .legend,footer{font-size:12px}
}
@media(prefers-reduced-motion:reduce){*{transition:none!important}}
</style>
<main>
  <header>
    <div><b>이음로　/　내부 검증용 · DEMO</b><h1>등급별 공개와 재매칭</h1></div>
    <div class="route">요청 1042　대전 → 부산　냉장 800kg</div>
  </header>
  <nav aria-label="검증 시나리오"></nav>
  <section>
    <div class="line">
      <h2 id="title"></h2>
      <div class="controls">
        <button id="prev">이전</button><button id="play">자동 재생</button><button id="next">다음</button>
      </div>
    </div>
    <p id="note"></p>
    <div id="steps" role="group" aria-label="발송 시점 기준 경과 시간"></div>
    <div class="notice" aria-live="polite" aria-atomic="true"><span id="time"></span><span id="event"></span></div>
    <div class="summary">
      <div><span>요청 차수</span><b id="revision"></b></div>
      <div><span>상차 시각</span><b id="pickup"></b></div>
      <div><span>요청 상태</span><b id="status"></b></div>
      <div><span>배차</span><b id="assignments"></b></div>
      <div><span>계약</span><b id="contracts"></b></div>
    </div>
    <div class="line"><h3>기사별 제안 상태</h3>
      <div class="legend"><i></i>공개 예정 시점 <i></i>응답 가능했던 구간</div>
    </div>
    <div id="chart"></div>
    <footer>발송 시각을 0초로 두고 DB에 기록된 단계만 재생합니다. 세로선은 선택한 시점입니다.
      <br>점수와 등급은 내부 확인용입니다. 기사에게는 추천 이유만 안내합니다.</footer>
  </section>
</main>
<script type="application/json" id="cases">__CASES__</script>
<script>
const $ = selector => document.querySelector(selector);
const cases = JSON.parse($("#cases").textContent);
const node = (tag, text, cls = "") => {
  const el = document.createElement(tag);
  el.textContent = text;
  el.className = cls;
  return el;
};
const states = {WAITING:"공개 대기", OPEN:"응답 가능", PAUSED:"수신 중단", ACCEPTED:"수락 · 확정", REJECTED:"거절",
  EXPIRED:"기한 만료", TAKEN:"다른 기사 확정", INELIGIBLE:"조건 미충족", REVISED:"시간 변경", OVERLAP:"일정 겹침"};
const statusNames = {OPEN:"등록", ON_HOLD:"배차 보류", OFFERING:"응답 대기", ASSIGNED:"배차 확정"};
const time = sec => sec < 0 ? (-sec)+"초 전" : sec+"초";
let current, index, timer;
function stop() {
  clearInterval(timer);
  timer = null;
  $("#play").textContent = "자동 재생";
}
function select(which) {
  stop();
  current = cases[which];
  [...$("nav").children].forEach((el,i) => el.setAttribute("aria-pressed", i === which));
  $("#title").textContent = current.title;
  $("#note").textContent = current.note;
  $("#steps").replaceChildren(...current.steps.map((step,i) => {
    const button = node("button",time(step.sec));
    button.title = step.event;
    button.onclick = () => { stop(); show(i); };
    return button;
  }));
  show(0);
}
function show(i) {
  index = i;
  const step = current.steps[i];
  if (i === current.steps.length-1) stop();
  $("#prev").disabled = i === 0;
  $("#next").disabled = i === current.steps.length-1;
  $("#play").disabled = current.steps.length === 1;
  [...$("#steps").children].forEach((el,j) => el.setAttribute("aria-pressed", i === j));
  $("#time").textContent = time(step.sec);
  $("#event").textContent = step.event;
  $("#revision").textContent = step.revision+"차";
  $("#pickup").textContent = step.pickup;
  $("#status").textContent = statusNames[step.status] || step.status;
  for (const key of ["assignments","contracts"]) $("#"+key).textContent = step[key]+"건";
  const chart = $("#chart");
  if (!step.offers.length) {
    chart.replaceChildren(node("p","이 단계에는 생성된 제안이 없습니다.","empty"));
    return;
  }
  const total = Math.max(1,...current.steps.flatMap(s => [s.sec,...s.offers.map(o => o.opens)]));
  const percent = sec => Math.min(100,Math.max(0,sec/total*100))+"%";
  chart.style.setProperty("--now",percent(step.sec));
  const axis = node("div","","axis");
  const ticks = node("div","");
  for (const sec of [0,total/2,total]) ticks.append(node("span",time(sec)));
  axis.append(node("span",""),ticks);
  chart.replaceChildren(axis);
  for (const offer of step.offers) {
    const {driver,score,grade,opens,state} = offer;
    const track = node("div","","track");
    const info = node("div","","driver");
    const rating = grade ? grade+"등급 · "+score+"점" : "등급 없음";
    const rail = node("div","","rail");
    const closed = current.steps.slice(0,i+1).find(s => s.revision === step.revision &&
       s.offers.some(o => o.driver === driver && !["OPEN","WAITING","PAUSED"].includes(o.state)));
    const notShown = state === "INELIGIBLE" || (closed && closed.sec < opens);
    const label = notShown ? "공개 취소" : state === "WAITING" ? "공개 예정" : state === "PAUSED" ? "일시 중단" : "공개";
    info.append(node("b","기사 "+driver),node("span",rating+" · "+time(opens)+" "+label));
    rail.style.setProperty("--opening",percent(opens));
    rail.style.setProperty("--duration",percent((closed?.sec ?? step.sec)-opens));
    rail.append(node("span","","needle"));
    const text = state === "TAKEN" && closed && closed.sec < opens ? "공개 전 마감" : states[state] || state;
    const badge = node("span",text,"result");
    badge.dataset.state = state;
    track.append(info,rail,badge);
    chart.append(track);
  }
}
$("#next").onclick = () => { stop(); show(index+1); };
$("#prev").onclick = () => { stop(); show(index-1); };
$("#play").onclick = () => {
  if (timer) return stop();
  if (index === current.steps.length-1) show(0);
  $("#play").textContent = "일시 정지";
  timer = setInterval(() => show(index+1), 2400);
};
cases.forEach((item,i) => {
  const tab = node("button",item.title);
  tab.onclick = () => select(i);
  $("nav").append(tab);
});
select(Math.max(0,cases.findIndex(c => c.key === "normal")));
</script>
</html>
"""
