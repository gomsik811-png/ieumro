if (new URLSearchParams(location.search).get('view')==='script') {
  openScriptReader();
} else {
startDeck();
}
function startDeck(){
"use strict";
const $=id=>document.getElementById(id), many=(sel,el=document)=>Array.from(el.querySelectorAll(sel));
const stage=$('stage'), pages=many('main>section'), reduced=matchMedia('(prefers-reduced-motion: reduce)');
const fmt=n=>n.toString().padStart(2,'0'), clock=t=>fmt(Math.floor(t/60))+':'+fmt(t%60);
let current=-1, timers=[], panelKind='', lastFocus;
function resumeEffect(el){el.classList.remove('pop');void el.offsetWidth;el.classList.add('pop')}
function delay(ms,f){timers.push(setTimeout(f,ms))}
function clearFx(){timers.forEach(clearTimeout);timers=[]}
function seq(sel,step=.115){many(sel).forEach((el,i)=>{el.classList.add('stagger');el.style.setProperty('--delay',(.13+i*step)+'s')})}
function setActive(el,b){el.setAttribute('aria-pressed',String(b))}
function resize(){stage.style.setProperty('--scale',Math.min(innerWidth/1600,innerHeight/900))}
window.addEventListener('resize',resize);resize();
const scriptWindow=makePresenter(), won=n=>n.toLocaleString('ko-KR')+'원';
// 기획서 v0.7의 요청 1042와 기사 샘플. 모든 시각은 자정부터 센 분입니다.
const drivers=[
 {name:'B',type:'COLD',arrive:660,end:1050,limit:1000,km:9,state:40,prefer:10},
 {name:'A',type:'COLD',arrive:630,end:910,limit:1000,km:4,state:40,prefer:0},
 {name:'H',type:'COLD',arrive:655,end:945,limit:1000,km:26,state:10,prefer:5,extra:true},
 {name:'C',type:'COLD',arrive:550,end:830,limit:1000},
 {name:'D',type:'DRY',arrive:552,end:1080,limit:3000},
 {name:'E',type:'COLD',arrive:548,end:1080,limit:500}
];
const TRIP=240,WEIGHT=800;
function reason(d,t){
 if(d.type!=='COLD')return 'TYPE';
 if(d.limit<WEIGHT)return 'CAPACITY';
 if(d.arrive>t)return 'TOO_EARLY';
 return t+TRIP>d.end?'TOO_LATE':'';
}
const base=drivers.filter(d=>!d.extra).sort((a,b)=>a.name<b.name?-1:1);
const count=t=>base.filter(d=>!reason(d,t)).length;
const why={TOO_EARLY:'상차 시각까지 도착 불가',TOO_LATE:'근무 시간 안에 완료 불가',TYPE:'차종 불일치',CAPACITY:'적재 한도 초과'};
// 기획 의도: 기존 서비스 비교, 시연 노선, 시간표
function comparePreview(t){
 const n=count(t);
 many('[data-pslot]').forEach(b=>{setActive(b,+b.dataset.pslot===t);b.querySelector('span').textContent='후보 '+count(+b.dataset.pslot)+'명'});
 $('pSlotDetail').textContent=clock(t)+' 상차 기준';
 $('pSlotAnswer').textContent=n?'하차 완료 '+clock(t+TRIP):'가장 이른 상차 10:30';
 const output=$('pSlotAnswer').parentElement;
 output.classList.toggle('warn',!n);resumeEffect(output);
}
many('[data-pslot]').forEach(b=>b.onclick=()=>comparePreview(+b.dataset.pslot));
function previewWorker(name){
 many('[data-worker]').forEach(b=>setActive(b,b.dataset.worker===name));
 const driver=drivers.find(d=>d.name===name),spare=driver.end-900;
 $('endShift').textContent=clock(driver.end);
 $('shiftDetail').textContent='기사 '+name+' 배송 후 여유';
 $('spareTime').textContent=(spare>=60?Math.floor(spare/60)+'시간 ':'')+spare%60+'분';
 resumeEffect($('spareTime').parentElement);
}
many('[data-worker]').forEach(b=>b.onclick=()=>previewWorker(b.dataset.worker));
many('[data-capture]').forEach(b=>b.onclick=()=>panel(b.dataset.capture));
const routeBtns=many('[data-route]');
function highlight(route){
  routeBtns.forEach(b=>{const hit=b.dataset.route===String(route);setActive(b,hit);$('route'+b.dataset.route).classList.toggle('dim',!!route&&!hit)});
}
routeBtns.forEach(b=>b.onclick=()=>highlight(b.getAttribute('aria-pressed')==='true'?'':b.dataset.route));
function setTime(t){
 many('[data-t]').forEach(b=>setActive(b,+b.dataset.t===t));
 document.querySelector('.clocks:not(.release) .schedule').style.setProperty('--start',(t-600)/480*100+'%');
 const em=many('.haul em');em[0].textContent=clock(t)+' 상차';em[1].textContent=clock(t+240)+' 완료';
 base.slice(0,2).forEach(d=>{
  const ok=!reason(d,t), s=$('avail'+d.name);s.textContent=ok?'가능':'근무 전';s.className=ok?'yes':'no';
  s.previousElementSibling.classList.toggle('ok',ok);
 });
 $('timeResult').textContent=({600:'10시에는 두 기사 모두 근무를 시작하기 전입니다.',630:'10시 반에 출발하면 기사 A가 오후 2시 반까지 운송할 수 있습니다.',660:'11시에는 두 기사 모두 오후 3시까지 운송할 수 있습니다.'})[t];
 resumeEffect($('timeResult'));
}
many('[data-t]').forEach(b=>{b.querySelector('small').textContent='후보 '+count(+b.dataset.t)+'명';b.onclick=()=>{clearFx();setTime(+b.dataset.t)}});
function showTiming(){setTime(reduced.matches?630:600);if(!reduced.matches){delay(2050,()=>setTime(630));delay(5150,()=>setTime(660))}}
let picked=600,revision=1;
function previewSlot(t){
 picked=t;const n=count(t),sent=revision>1;
 many('[data-slot]').forEach(b=>{setActive(b,+b.dataset.slot===t);b.querySelector('span').textContent='후보 '+count(+b.dataset.slot)+'명'});
 $('revision').textContent=sent?'2차수 · '+clock(t)+' 상차':'1차수 · 희망 10:00';
 $('slotDetail').textContent=clock(t)+' 상차 기준';
 $('slotAnswer').textContent=n?'하차 완료 '+clock(t+TRIP):'가장 이른 상차 10:30';
 $('rematch').hidden=!n;$('rematch').disabled=sent;$('rematch').textContent=sent?'다시 매칭하는 중':'이 시각으로 다시 매칭';
 many('[data-slot]').forEach(b=>b.disabled=sent&&+b.dataset.slot!==t);
 $('slotLog').textContent=sent?'요청 1042　/　상차 시각을 '+clock(t)+'으로 변경　/　요청 번호 유지':'요청 1042　/　비교하는 동안 상차 시각은 10:00 그대로입니다.';
 many('#progress li').forEach((el,i)=>{el.className=i===0?'done':i===1?'now':''});
 $('reasonTitle').textContent=clock(t)+' 제외 사유';
 const tally={};base.forEach(d=>{const r=reason(d,t);if(r)tally[r]=(tally[r]||0)+1});
 $('reasonList').innerHTML=Object.entries(tally).map(([k,v])=>'<div><dt>'+why[k]+'</dt><dd>'+v+'명</dd></div>').join('');
 $('slotAnswer').closest('.protoResult').classList.toggle('warn',!n);
 resumeEffect($('slotAnswer').parentElement);resumeEffect($('reasonList'));
}
function resetSlot(){revision=1;previewSlot(600)}
many('[data-slot]').forEach(b=>b.onclick=()=>previewSlot(+b.dataset.slot));
$('rematch').onclick=()=>{revision=2;previewSlot(picked)};
$('checks').innerHTML=drivers.map(d=>{
 const r=reason(d,660), bad={TYPE:0,CAPACITY:1,TOO_EARLY:2,TOO_LATE:3}[r];
 return '<tr class="'+(r?'':'good')+'"><td>기사 '+d.name+'</td>'+[d.type==='COLD'?'냉장':'일반',d.limit.toLocaleString('ko-KR')+'kg',clock(d.arrive),clock(d.end)].map((x,i)=>'<td class="'+(i===bad?'fail':'')+'">'+x+'</td>').join('')+'<td class="'+(r?'':'pass')+'">'+(r?'제외':'후보')+'</td><td>'+(r||'')+'</td></tr>';
}).join('');
// 비교 실험: 한 명씩 제안하던 방식의 모델 결과
function showChart(spread){
 setActive($('total'),!spread);setActive($('spread'),spread);
 $('bars').innerHTML=stats.map((s,i)=>{
  const plot=spread?s.per.map((p,j)=>'<span class="dot" title="'+(j+1)+'회 '+p.toFixed(2)+'%" style="--x:'+((p-40)*5)+'%;--y:'+(14+(j%5)*10)+'px;--delay:'+(.04*j)+'s"></span>').join(''):'<i style="--w:'+(s.p/60*100)+'%;--delay:'+(.08+i*.14)+'s"></i>';
  return '<div class="barrow"><span>'+s.name+'</span><div class="bar" style="background-size:'+(spread?25:33.3333)+'% 100%">'+plot+'</div><strong>'+s.p.toFixed(2)+'%</strong></div>';
 }).join('');
 $('axis').innerHTML='<div>'+(spread?[40,45,50,55,60]:[0,20,40,60]).map(n=>'<span>'+n+'%</span>').join('')+'</div>';
 document.querySelector('.charttop h3').textContent=spread?'회차별 분포와 합산 수락률':'첫 제안 수락률';
}
$('spread').onclick=()=>showChart(true);$('total').onclick=()=>showChart(false);
let useModel=true, ranking=[];
function rank(model){
 useModel=model;setActive($('priorityModel'),model);setActive($('priorityDistance'),!model);
 $('kmOut').textContent=$('km').value+'km';
 ranking=base.filter(d=>!reason(d,660)).map(d=>{
   const km=d.name==='A'?4:+$('km').value, fav=d.name==='B'&&$('fav').checked, spare=d.end-900;
   return {name:d.name,km,fav,spare,score:100*scoreLightGBM([km,1200,spare,800/d.limit,Number(fav)])};
 }).sort((a,b)=>(model?b.score-a.score:0)||a.km-b.km);
 ranking.forEach((v,i)=>{
   const el=$('person'+v.name);el.classList.toggle('first',!i);el.style.transform='translateY('+(i*110)+'px)';
   el.innerHTML='<b>'+(i+1)+'순위</b><strong>'+v.name+'</strong><span>'+v.km+'km</span><span>'+v.spare+'분</span><span>'+(v.fav?'선호':'비선호')+'</span><span>'+v.score.toFixed(1)+'점</span>';
 });
 const first=ranking[0];$('rankText').textContent=model?'모델 점수로는 '+first.score.toFixed(1)+'점인 기사 '+first.name+'가 먼저 나옵니다.':'거리로는 '+first.km+'km 떨어진 기사 '+first.name+'가 먼저 나옵니다.';
}
function baseRank(){clearFx();$('fav').checked=true;$('km').value=9;rank(true)}
$('resetRank').onclick=baseRank;
$('priorityModel').onclick=()=>{clearFx();rank(true)};$('priorityDistance').onclick=()=>{clearFx();rank(false)};
$('fav').onchange=$('km').oninput=()=>{clearFx();rank(useModel)};
// 기사 점수 = 차량 상태 40 + 거리 25 + 시간 여유 20 + 적재율 5 + 도착지 선호 10
const items=[['차량 상태',40,'#00765f'],['상차지 거리',25,'#5fae9f'],['시간 여유',20,'#e86931'],['적재율',5,'#8a9da9'],['도착지 선호',10,'#ffb978']];
function points(d,state=d.state){return [state,25*Math.max(0,1-d.km/30),20*Math.min(1,(d.end-660-TRIP)/120),5*WEIGHT/d.limit,d.prefer]}
const total=p=>Math.round(p.reduce((a,b)=>a+b,0)*10)/10, grade=n=>n>=70?'A':n>=40?'B':'C';
$('legend').innerHTML=items.map(([n,m,c])=>'<li><i style="--c:'+c+'"></i>'+n+' '+m+'</li>').join('');
const ranked=drivers.slice(0,3);
$('scores').innerHTML=ranked.map(d=>'<div class="scoreRow" id="score'+d.name+'"><span>기사 '+d.name+'</span><div class="stack">'+items.map(i=>'<i style="--c:'+i[2]+'"></i>').join('')+'</div><strong></strong></div>').join('');
function showScore(state){
 many('[data-state]').forEach(b=>setActive(b,+b.dataset.state===state));
 ranked.forEach(d=>{const p=points(d,d.name==='B'?state:d.state),row=$('score'+d.name);
  many('i',row).forEach((el,i)=>{el.style.setProperty('--w',p[i]+'%');el.title=items[i][0]+' '+p[i].toFixed(1)+'점'});
  row.querySelector('strong').textContent=total(p).toFixed(1)});
 const n=total(points(drivers[0],state)), label={40:'빈 차',25:'예약이 있는 차',20:'함께 싣는 차',10:'운송 중인 차'}[state];
 $('scoreWho').textContent='기사 B, '+label;$('scoreGrade').textContent=grade(n)+'등급';$('scoreTotal').textContent=n.toFixed(1)+'점';
 $('scoreText').textContent=state===40?'기사 A가 더 가깝지만, 시간 여유는 10분뿐입니다.':'다른 조건은 같고 차량 상태만 바꿨습니다.';
 resumeEffect($('scoreTotal'));
}
many('[data-state]').forEach(b=>b.onclick=()=>showScore(+b.dataset.state));
function showRelease(step){
 many('[data-step]').forEach(b=>setActive(b,+b.dataset.step===step));
 const pct=s=>s/240*100+'%', done=step===80, now=done?80:step;
 document.querySelector('.release .schedule').style.setProperty('--now',pct(now));
 const set=(n,from,to,cls,txt,state,yes)=>{const el=$('open'+n);el.style.setProperty('--l',pct(from));el.style.setProperty('--w',pct(to-from));el.className='avail '+cls;el.textContent=txt;const s=$('state'+n);s.textContent=state;s.className=yes?'yes':'no'};
 set('B',0,done?80:240,done?'':'ok',done?'공개':'수락할 수 있음',done?'마감':'응답 대기',!done);
 set('A',60,done?80:240,done?'win':step?'ok':'wait',done?'수락':step?'수락할 수 있음':'1분 뒤 공개',done?'배차 확정':step?'응답 대기':'공개 전',step>0);
 set('H',180,240,'wait',done?'공개 안 함':'3분 뒤 공개',done?'마감':'공개 전',false);
 $('releaseText').textContent={0:'91.5점인 기사 B에게만 먼저 보입니다.',60:'67.3점인 기사 A도 이제 수락할 수 있습니다.',80:'점수는 기사 B가 더 높지만, 먼저 수락한 기사 A로 확정합니다.'}[step];
 resumeEffect($('releaseText'));
}
many('[data-step]').forEach(b=>b.onclick=()=>{clearFx();showRelease(+b.dataset.step)});
function playRelease(){showRelease(reduced.matches?80:0);if(!reduced.matches){delay(2600,()=>showRelease(60));delay(5600,()=>showRelease(80))}}
// 모의 배차: 공개된 기사만 응답할 수 있고, 먼저 수락한 1명으로 확정한다.
let phase=0,offers={};
const tiers=[['A등급','B'],['B등급','A'],['C등급','H']], opened=()=>tiers.slice(0,phase).map(x=>x[1]);
const winner=()=>Object.keys(offers).find(n=>offers[n]==='ACCEPTED');
function resetOffer(){phase=0;offers={B:'WAIT',A:'WAIT',H:'WAIT'};offerView()}
function openNext(){if(phase<3){offers[tiers[phase][1]]='PENDING';phase++}else Object.keys(offers).forEach(n=>{if(offers[n]==='PENDING')offers[n]='EXPIRED'})}
const closed=()=>phase===3&&!winner()&&!Object.values(offers).includes('PENDING');
function respond(name,action){
 if(offers[name]!=='PENDING')return;
 if(action==='accept'){Object.keys(offers).forEach(n=>{if(offers[n]==='PENDING'||offers[n]==='WAIT')offers[n]=offers[n]==='WAIT'?'HIDDEN':'TAKEN'});offers[name]='ACCEPTED'}
 else{offers[name]='REJECTED';if(opened().every(n=>offers[n]==='REJECTED')&&phase<3)openNext()}
 offerView(name);
}
function offerView(changed){
 const win=winner(), hold=closed(), state=win?'배차 확정':hold?'배차 보류':phase?'기사 응답 대기':'매칭 중';
 $('shipState').textContent=state;$('shipState').classList.toggle('hold',hold);$('shipWho').textContent=win?'기사 '+win+' 배정, 계약서 작성':hold?'다른 시간대를 안내합니다.':phase?tiers[phase-1][0]+'까지 공개했습니다.':'후보 3명을 찾았습니다.';
 const word={WAIT:'공개 전',PENDING:'응답 대기',REJECTED:'거절',ACCEPTED:'수락',TAKEN:'마감',HIDDEN:'공개 안 함',EXPIRED:'응답 기한 지남'};
 $('tierList').innerHTML=tiers.map(([g,n])=>'<div class="tier '+(offers[n]==='ACCEPTED'?'win':offers[n]==='PENDING'?'open':'')+'"><b>'+g+'</b><span>기사 '+n+'</span><em>'+word[offers[n]]+'</em></div>').join('');
 $('lineLog').textContent='요청 1042　/　'+(win?'기사 '+win+' 먼저 수락':hold?'수락한 기사 없음':phase?['','0분, A등급 공개','1분, B등급 공개','3분, C등급 공개'][phase]:'상차 시각 11:00');
 $('send').hidden=!!win||hold;$('send').textContent=['매칭 시작','1분 지남','3분 지남','응답 기한 끝내기'][phase];
 many('[data-phone]').forEach(el=>{
  const n=el.dataset.phone,s=offers[n],first=n==='B';
  const v={WAIT:['콜 대기 중','새로운 콜이 공개되면\n여기에 표시합니다.'],
   PENDING:['대전에서 부산',(first&&phase===1?'먼저 보여 드리는 콜\n':'')+'냉장 800kg\n11:00 ~ 15:00\n312,000원'],
   REJECTED:['거절했습니다','다른 콜을 기다립니다.'],ACCEPTED:['배차 확정','계약서를 확인하고\n서명해 주세요.'],
   TAKEN:['마감된 콜','다른 기사에게\n배차되었습니다.'],HIDDEN:['콜 대기 중','새로운 콜이 공개되면\n여기에 표시합니다.'],EXPIRED:['마감된 콜','응답 시간이 지나\n수락할 수 없습니다.']}[s];
  const h=el.querySelector('h3'),before=h.textContent;h.textContent=v[0];el.querySelector('p').textContent=v[1];
  el.querySelector('.actions').innerHTML=s==='PENDING'?'<button data-act="decline" class="decline">거절</button><button data-act="accept">수락</button>':'';
  el.classList.remove('buzz');void el.offsetWidth;if(s==='PENDING'&&before!==v[0])el.classList.add('buzz');if(before!==v[0])resumeEffect(h);
 });
 resumeEffect($('shipState'));resumeEffect($('lineLog'));
}
function stopDemo(){clearFx();$('auto').textContent='▷　자동 시연';$('auto').setAttribute('aria-pressed','false')}
$('send').onclick=()=>{stopDemo();openNext();offerView()};
many('[data-phone]').forEach(el=>el.querySelector('.actions').onclick=e=>{const b=e.target.closest('[data-act]');if(b){stopDemo();respond(el.dataset.phone,b.dataset.act)}});
$('replay').onclick=()=>{stopDemo();resetOffer()};
$('auto').onclick=()=>{
 if($('auto').getAttribute('aria-pressed')==='true'){stopDemo();return}
 resetOffer();$('auto').textContent='Ⅱ　시연 멈춤';setActive($('auto'),true);
 const next=()=>{openNext();offerView()};
 delay(900,next);delay(3600,next);delay(6300,()=>{respond('A','accept');stopDemo()});
};
function showFee(ok){many('[data-fee]').forEach(b=>setActive(b,(b.dataset.fee==='1')===ok));$('feeState').textContent=ok?'화주 승인':'반려, 사유 기록';$('settleSum').textContent=won(312000+(ok?20000:0));resumeEffect($('settleSum'))}
many('[data-fee]').forEach(b=>b.onclick=()=>showFee(b.dataset.fee==='1'));
const segments=[['서울 → 천안',2000,0],['천안 → 대전',3000,1],['대전 → 대구',4500,1],['대구 → 부산',3500,0]];
function showLoad(add){
 many('[data-add]').forEach(b=>setActive(b,+b.dataset.add===add));
 // 막대는 한도 5,000kg이 100%다.
 $('segments').innerHTML=segments.map(([n,w,on],i)=>{const sum=w+(on?add:0);return '<div class="barrow '+(sum>5000?'over':'')+'"><span>'+n+'</span><div class="bar"><i style="--w:'+w/50+'%;--delay:'+(.08+i*.12)+'s"></i>'+(on?'<i class="add" style="--w:'+add/50+'%;--delay:'+(.5+i*.12)+'s"></i>':'')+'</div><strong>'+sum.toLocaleString('ko-KR')+'kg</strong></div>'}).join('');
 const ok=Math.max(...segments.map(s=>s[1]+s[2]*add))<=5000;
 document.querySelector('.loads .finding').classList.toggle('bad',!ok);
 $('addWho').textContent=ok?'1061번, 천안에서 대구':'1063번, 천안에서 대구';$('addResult').textContent=ok?'함께 싣기 가능':'제안에서 제외';
 $('addWeight').textContent=(4500+add).toLocaleString('ko-KR')+'kg';$('addText').textContent=ok?'가장 무거운 대전에서 대구 구간이 한도와 같아 통과합니다.':'대전에서 대구 구간이 한도를 1kg 넘습니다.';
 resumeEffect($('addWeight'));
}
many('[data-add]').forEach(b=>b.onclick=()=>showLoad(+b.dataset.add));
seq('.dialogue>div',.21);seq('.route-list>button');many('.database').forEach((el,i)=>{el.style.setProperty('--delay',.36+.45*i+'s')});
seq('.change>div',.1);seq('#checks tr',.1);seq('.steps li',.15);seq('.slotbar>button');seq('.weeks>div',.17);seq('.people>div');seq('.response>div',.2);seq('.questions>p',.29);
['.states','.erd','.system'].forEach(k=>many(k+' .node').forEach((el,i)=>el.style.setProperty('--delay',.2+.09*i+'s')));
many('#scores .stack').forEach((r,j)=>many('i',r).forEach((el,i)=>el.style.setProperty('--delay',.2+.1*j+.07*i+'s')));
function settle(){comparePreview(600);previewWorker('B');setTime(630);showChart(false);baseRank();resetSlot();showScore(40);showRelease(80);resetOffer();showFee(true);showLoad(500)}
settle();
function pageFromHash(){
 const n=Number(location.hash.match(/^#s?(\d+)$/)?.[1]||1);
 return Math.max(0,Math.min(pages.length-1,n-1));
}
function go(index,restart=false){
 if(index<0||index>=pages.length||index===current&&!restart)return;
 clearFx();closePanel();const page=pages[index];
 if(current>=0)pages[current].classList.remove('on');
 current=index;stage.classList.toggle('dark',page.classList.contains('night'));stage.classList.toggle('front',index===0);
 $('top').hidden=!index;$('chapter').textContent=page.dataset.ch;
 $('counter').textContent=fmt(index+1)+' / '+pages.length;$('track').firstElementChild.style.width=((index+1)/pages.length*100)+'%';
 $('previous').disabled=index===0;$('next').disabled=index===pages.length-1;
 if(page.classList.contains('customer'))comparePreview(600);
 if(page.classList.contains('courier'))previewWorker('B');
 if(page.querySelector('.routes'))highlight('');
 if(page.querySelector('.clocks:not(.release)'))showTiming();
 if(page.querySelector('#bars'))showChart(false);
 if(page.querySelector('.ranking')){baseRank();if(!reduced.matches){rank(false);delay(2250,()=>rank(true))}}
 if(page.querySelector('.shipper'))resetSlot();
 if(page.querySelector('.scoring'))showScore(40);
 if(page.querySelector('.release'))playRelease();
 if(page.querySelector('.handoff')){stopDemo();resetOffer()}
 if(page.querySelector('.settle'))showFee(true);
 if(page.querySelector('.loads'))showLoad(500);
 void stage.offsetWidth;page.classList.add('on');
 if(location.hash!=='#s'+fmt(index+1))history.replaceState(null,'','#s'+fmt(index+1));
 scriptWindow.sync(index);
 document.title=(index===0?'전국 화물 기사 매칭 서비스':page.dataset.menu)+' | '+(index+1)+' / '+pages.length;
}
function closePanel(){if(!$('dialog').hidden){$('dialog').hidden=true;panelKind='';lastFocus?.focus({preventScroll:true})}}
function panel(kind){
 if(kind===panelKind){closePanel();return}
 lastFocus=document.activeElement;panelKind=kind;const menu=kind==='menu';
 const shot=kind==='sendy'||kind==='onecall';
 $('dialog').classList.toggle('capture',shot);
 const aside=pages[current].querySelector('aside');
 $('dialogTitle').textContent=menu?'발표 목차':shot?(kind==='sendy'?'센디 공식 홈페이지의 운송 예약 화면':'원콜 차주용 앱의 화물 상세보기'):fmt(current+1)+'　'+pages[current].dataset.menu+'　·　'+aside.querySelector('.cue').dataset.seconds+'초';
 if(shot){
  const img=$(kind).cloneNode();img.removeAttribute('id');$('panelBody').replaceChildren(img);
 }else $('panelBody').innerHTML=menu?'<div class="index">'+pages.map((p,i)=>'<button class="'+(i===current?'selected':'')+'" data-idx="'+i+'"><b>'+fmt(i+1)+'</b>'+p.dataset.menu+'</button>').join('')+'</div><div class="keyhelp">← → 장 이동　　F 전체 화면　　P 대본 새 창　　N 발표 메모　　R 다시 보기<br>Home 첫 장　　End 마지막 장　　Esc 닫기　　터치 화면은 좌우로 넘기세요.</div>':
 aside.querySelector('.cue').outerHTML+'<details><summary>발표 근거와 출처</summary>'+aside.querySelector('cite').outerHTML+$('credits').innerHTML+'</details>';
 $('dialog').hidden=false;document.querySelector('.panel').scrollTop=0;$('close').focus({preventScroll:true})
}
$('dialog').onclick=e=>{const b=e.target.closest('[data-idx]');if(b){closePanel();go(+b.dataset.idx)}else if(e.target===$('dialog'))closePanel()};
$('close').onclick=closePanel;
$('overview').onclick=()=>panel('menu');$('notes').onclick=()=>panel('notes');
$('readerOpen').onclick=()=>{if(!scriptWindow.open(current)&&panelKind!=='notes')panel('notes')};
$('next').onclick=()=>go(current+1);$('previous').onclick=()=>go(current-1);$('replayFx').onclick=()=>go(current,true);
async function full(){try{if(document.fullscreenElement)await document.exitFullscreen();else await document.documentElement.requestFullscreen()}catch{$('fullscreen').textContent='F11로 전체 화면'}}
$('fullscreen').onclick=full;document.addEventListener('fullscreenchange',()=>{$('fullscreen').textContent=document.fullscreenElement?'화면 복귀':'전체 화면';resize()});
addEventListener('keydown',e=>{
 if(e.altKey||e.metaKey||e.ctrlKey)return;
 const k=e.key.toLowerCase();
 if(k==='escape'){closePanel();return}
 if(k==='p'){e.preventDefault();if(!e.repeat)$('readerOpen').click();return}
 if(k==='m'||k==='n'){panel(k==='m'?'menu':'notes');return}
 if(panelKind){
  if(k==='tab'){const focusable=many('button,summary,details[open] a',$('dialog')), i=focusable.indexOf(document.activeElement);
    e.preventDefault();focusable[(i+(e.shiftKey?-1:1)+focusable.length)%focusable.length].focus()}
  return
 }
 if(k==='f'){full();return} if(k==='r'){go(current,true);return}
 if(e.target.matches('input[type=range]')&&['arrowleft','arrowright','arrowup','arrowdown','home','end'].includes(k))return;
 if(k===' '&&e.target.matches('input,button:focus-visible'))return;
 const target=({arrowright:current+1,arrowdown:current+1,pagedown:current+1,' ':current+1,arrowleft:current-1,arrowup:current-1,pageup:current-1,home:0,end:pages.length-1})[k];
 if(target!==undefined){e.preventDefault();if(!e.repeat)go(target)}
});
let x0,y0, wheelLock=0;
stage.addEventListener('touchstart',e=>{if(panelKind||e.target.closest('input,button')){x0=null;return}x0=e.touches[0].clientX;y0=e.touches[0].clientY},{passive:true});
stage.addEventListener('touchend',e=>{if(x0==null||panelKind)return;const dx=e.changedTouches[0].clientX-x0,dy=e.changedTouches[0].clientY-y0;if(Math.abs(dx)>50&&Math.abs(dx)>Math.abs(dy)*1.4)go(current-Math.sign(dx));x0=null},{passive:true});
stage.addEventListener('wheel',e=>{if(panelKind||e.ctrlKey||Math.abs(e.deltaY)<32||Date.now()-wheelLock<800)return;wheelLock=Date.now();go(current+Math.sign(e.deltaY))},{passive:true});
window.addEventListener('hashchange',()=>go(pageFromHash()));
window.addEventListener('beforeprint',()=>{clearFx();settle()});
go(pageFromHash());
}
