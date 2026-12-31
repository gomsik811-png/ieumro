"""가상 시연 입력과 추천 결과를 담은 독립 HTML 검토 화면을 만든다."""

import json

from .io_examples import DEST, scenario_1042
from .recommendation import recommend
from .demo_data import make_cases


def render() -> str:
    cases = [{"input": p, "output": recommend(p), "expected": expected}
             for p, expected in make_cases()]
    extra = scenario_1042()
    cases.append({"input": extra, "output": recommend(extra), "expected": None})
    data = json.dumps(cases, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    return _HTML.replace("__CASES__", data.replace("<", r"\u003c"))


_HTML = r"""<!doctype html>
<html lang="ko">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>이음로 · 추천 입출력 검토</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#f3f5f8;color:#172943;font:15px/1.55 system-ui,"Malgun Gothic",sans-serif;
 font-variant-numeric:tabular-nums;word-break:keep-all}main{max-width:1130px;margin:auto;padding:25px}
h1,h2,h3,p{margin:0}h1{font-size:clamp(23px,3vw,32px);letter-spacing:-.06em;margin:8px 0 3px}
h2{font-size:23px;letter-spacing:-.04em}h3{font-size:16px;margin:20px 0 9px}
header{margin:0 0 22px}header b{color:#006956}small,.note,header p{font-size:13px;color:#52667c}
.layout{display:grid;grid-template-columns:228px minmax(0,1fr);gap:21px}
nav{display:flex;flex-direction:column;gap:7px}button{font:inherit;text-align:left;border:1px solid #d9e1eb;
 border-radius:11px;background:white;color:inherit;padding:11px 15px;cursor:pointer}
button:hover,button:focus-visible,summary:focus-visible{outline:2px solid #08786d;outline-offset:1px}
button[aria-pressed=true]{color:white;background:#163154;border-color:#163154}
button[aria-pressed=true] small{color:#c6e2fb}button b,button small,.line{display:flex;justify-content:space-between;gap:6px;flex-wrap:wrap}
button b{font-size:17px}button i{font-style:normal;color:#00765f}button[aria-pressed=true] i{color:#6cffe0}
section{background:white;border:1px solid #dee5ef;border-radius:16px;padding:20px 24px;min-width:0}
.line{align-items:center}.label{font-weight:700;color:#006755;font-size:13px}
.facts{display:flex;gap:15px;flex-wrap:wrap;justify-content:space-between;margin:12px 0;padding:13px 17px;
 background:#eef4f9;border-radius:11px}.facts b{display:block;font-size:17px}
.actor{display:grid;grid-template-columns:72px minmax(0,1fr) 74px;align-items:center;gap:12px;
 border-top:1px solid #e3e8ef;padding:12px 0}.actor strong{text-align:right;font-size:21px}
.actor strong small{display:block;font-weight:600;color:#006755}
.bar,.legend,.chip{display:flex;align-items:center}.bar{overflow:hidden;background:#edf1f6;height:12px;border-radius:5px;margin:0 0 5px}
.bar span{height:100%}.legend{gap:5px 13px;flex-wrap:wrap;margin:6px 0 12px}.chip{gap:4px}
.chip i{width:10px;height:10px;border-radius:3px}.empty{background:#fff5e6;padding:12px 14px;border-radius:9px;color:#804105}
table{border-collapse:collapse;width:100%;font-size:14px}td,th{border-bottom:1px solid #e3e8ef;padding:8px 6px;text-align:left}
th{font-size:13px;color:#52667c;font-weight:500}td:first-child,td:last-child{white-space:nowrap}
td:last-child,th:last-child{text-align:right}td:last-child{color:#52667c}.late{color:#a13d1a}
.steps{display:grid;grid-template-columns:repeat(auto-fit,minmax(126px,1fr));gap:8px;margin:10px 0}
.steps p{padding:9px 12px;background:#eef4f9;font-size:13px;border-radius:8px}
.steps b{display:block;font-size:15px}.steps p:nth-child(3){color:#006653;background:#ddf6eb}
.steps p:last-child{color:#647286;background:#f4f5f7}
details{margin-top:11px}summary{cursor:pointer;font-weight:650;color:#174876;padding:6px 0}
pre{background:#132a44;color:#e3f1f9;border-radius:10px;padding:16px;max-height:380px;overflow:auto;white-space:pre-wrap;
 overflow-wrap:anywhere;font:13px/1.55 ui-monospace,Consolas,monospace}footer{margin:16px 0 0}
@media(max-width:800px){.layout{display:block}nav{display:grid;grid-template-columns:repeat(4,1fr);margin-bottom:15px}
 main{padding:16px}button{padding:7px 9px}button b{font-size:15px}button small{font-size:12px}section{padding:16px}}
@media(max-width:610px){nav{grid-template-columns:repeat(2,1fr)}.facts{display:grid;grid-template-columns:1fr 1fr;gap:9px}
 h2{font-size:20px}.actor{grid-template-columns:50px minmax(0,1fr) 50px;gap:7px}.actor strong{font-size:17px}
 .actor,td{font-size:13px}td,th{padding:7px 3px}.legend{gap:5px 8px}button{padding:5px 10px}.actor small{font-size:12px}}
</style>
<main>
<header>
 <b>이음로　/　추천 입출력 검토</b>
 <h1>상차 시각별 추천 결과</h1>
 <p>가상 데이터로 계산한 팀 검토용 화면입니다. 점수와 등급은 내부에서만 쓰며, 배차는 서버가 유효한 수락을 먼저 처리한 기사로 확정합니다.</p>
</header>
<div class="layout">
 <nav aria-label="상차 시각별 사례"></nav>
 <section>
  <div id="report" aria-live="polite"></div>
  <details><summary>입력 JSON 보기</summary><pre id="input"></pre></details>
  <details><summary>출력 JSON 보기</summary><pre id="output"></pre></details>
 </section>
</div>
<footer class="note">일반 사례는 공유 시연 자료의 예상 기사 목록과 대조합니다. 별도 시연은 기사 A~E와 운송 중인 기사 H를 평가합니다. 모든 시각은 한국 시각입니다.</footer>
</main>
<script type="application/json" id="cases">__CASES__</script>
<script>
const cases = JSON.parse(document.querySelector('#cases').textContent);
const cities = {YI:'용인',HS:'화성',DJ:'대전',BS:'부산',GJ:'광주 북구',GN:'강릉'};
const reason = {TOO_EARLY:'상차 시각까지 도착 불가',TOO_LATE:'근무 종료 초과',TYPE:'차종 불일치',
 CAPACITY:'적재 한도 초과',CARGO_DIMENSIONS:'화물 크기·배치 불가',CARGO_PLACEMENT_REVIEW:'적재 배치 확인 필요',ROUTE:'운행 구간 불일치'};
const parts = [['state','차량 상태','#1555a1'],['distance','거리','#058676'],['slack','여유','#eea336'],
 ['load','적재율','#9758ac'],['preference','선호','#729ac9']];
const hm = iso => iso.slice(11,16);
const route = r => cities[r.origin_hub_id]+' → '+cities[r.destination_hub_id];
const num = n => n.toLocaleString('ko-KR');
const nav = document.querySelector('nav');
const report = document.querySelector('#report');
const slack = n => n == null ? '—' : n < 0 ? '<span class="late">'+(-n)+'분 초과</span>' : n+'분 여유';
function card(c){
 const bar = parts.map(([k,name,color])=>`<span style="width:${c.score_parts[k]}%;background:${color}"></span>`).join('');
 const text = parts.map(([k,name])=>name+' '+num(c.score_parts[k])).join(' · ');
 return `<div class="actor">
   <b>기사 ${c.driver_id}<br><small>${c.deadhead_km}km</small></b>
   <div><div class="bar" title="${text}" role="img" aria-label="${text}">${bar}</div>
    ${c.recommend_reasons.join(' · ')}<br><small>하차 후 ${slack(c.remaining_min)} · 적재 한도 ${num(c.feature_snapshot.capacity_kg)}kg</small></div>
   <strong>${c.score.toFixed(1)}<small>${c.grade}등급</small></strong></div>`;
}
function show(i){
 const {input,output,expected}=cases[i], req=input.request, run=output.run;
 const yes=output.candidates.filter(c=>c.eligible), no=output.candidates.filter(c=>!c.eligible);
 const ok=JSON.stringify(yes.map(c=>c.driver_id).sort())===JSON.stringify(expected);
 const label=expected===null ? '기사 H 추가 · 별도 시연' : ok ? '예상 후보와 일치' : '예상 후보와 다름';
 const legend=parts.map(([key,name,color])=>`<span class="chip"><i style="background:${color}"></i>${name}</span>`).join('');
 const excluded=no.map(c=>`<tr><td>기사 ${c.driver_id}</td>
    <td>${c.reason_codes.map(r=>reason[r]||r).join(' · ')}</td><td>${slack(c.remaining_min)}</td></tr>`).join('');
 const total=req.load_min+req.drive_min+req.unload_min;
 report.innerHTML=`<div class="line"><small>요청 ${req.request_id} · ${req.revision}차 · ${input.purpose==='PREVIEW'?'시간대 미리보기':'상차 시각 선택 후'}</small>
  <span class="label">${label}</span></div>
  <div class="line"><h2>${route(req)}</h2><b>${req.required_type==='COLD'?'냉장':'일반'} ${num(req.weight_kg)}kg · ${num(req.fare_krw)}원</b></div>
  <div class="facts"><div><small>평가 시각</small><b>${hm(run.evaluated_at)}</b></div>
   <div><small>상차 시각</small><b>${hm(run.pickup_at)}</b></div>
   <div><small>하차 완료 예정</small><b>${hm(output.expected_unload_at)}</b></div>
   <div><small>추천 가능 기사</small><b>${run.eligible_count}명 / ${output.candidates.length}명</b></div></div>
  <p class="note">상차 ${req.load_min}분 + 주행 ${req.drive_min}분 + 하차 ${req.unload_min}분 = 총 ${total}분</p>
  <h3>추천 후보 ${yes.length}명</h3>
  ${yes.length ? `<small class="legend">${legend}</small>${yes.map(card).join('')}
   <p class="note">총점은 합산 후 소수 첫째 자리로 반올림합니다. A등급은 70점 이상, B등급은 40점 이상 70점 미만, C등급은 40점 미만입니다.</p>`
   : '<div class="empty">모든 조건을 통과한 기사가 없어 점수와 등급을 매기지 않았습니다.</div>'}
  ${expected===null ? `<h3>기사 A가 먼저 수락한 경우</h3>
  <div class="steps"><p><b>발송 즉시</b>기사 B에게 공개</p><p><b>60초</b>기사 A도 수락 가능</p>
  <p><b>80초 · 확정</b>기사 A 수락</p><p><b>180초 예정</b>기사 H에게 미공개</p></div>
  <p class="note">모의 DB 시험에서 기사 A는 공개 후 20초 만에 수락했습니다. B와 H의 제안은 80초에 함께 마감됐습니다.</p>` : ''}
  <h3>제외된 기사 ${no.length}명</h3>
  <table><thead><tr><th>기사</th><th>제외 사유</th><th>근무 종료 기준</th></tr></thead><tbody>${excluded}</tbody></table>
  <p class="note" style="margin-top:12px">시간 여유는 근무 종료 시각에서 예상 하차 완료 시각을 뺀 값입니다. 여유가 있어도 다른 조건을 충족해야 합니다.</p>`;
 for (const key of ['input','output']) document.getElementById(key).textContent=JSON.stringify(cases[i][key],null,2);
 Array.from(nav.children).forEach((b,j)=>b.setAttribute('aria-pressed',i===j));
}
cases.forEach(({input,output,expected},i)=>{
 const b=document.createElement('button');
 b.innerHTML=`<small>${input.request.request_id}<span>${expected===null?'기사 H 추가':route(input.request)}</span></small>
  <b>${hm(input.pickup_at)}<i>${output.run.eligible_count}명</i></b>`;
 b.onclick=()=>show(i);
 nav.append(b);
});
show(cases.length-1);
</script>
</html>
"""


if __name__ == "__main__":
    DEST.mkdir(parents=True, exist_ok=True)
    target = DEST / "검토화면.html"
    target.write_text(render(), encoding="utf-8", newline="\n")
    print(target.name)
