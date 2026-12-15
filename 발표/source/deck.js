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
const routeBtns=many('[data-route]');
function highlight(route){
  routeBtns.forEach(b=>{const hit=b.dataset.route===String(route);setActive(b,hit);$('route'+b.dataset.route).classList.toggle('dim',!!route&&!hit)});
}
routeBtns.forEach(b=>b.onclick=()=>highlight(b.getAttribute('aria-pressed')==='true'?'':b.dataset.route));
const mini=$('map').querySelector('svg').cloneNode(true);
mini.setAttribute('viewBox','133 178 355 286');mini.setAttribute('aria-label','대전에서 부산까지의 시연 구간');many('desc,title,#route1041,#route1043',mini).forEach(e=>e.remove());mini.querySelector('#route1042').removeAttribute('id');$('miniMap').append(mini);
const drivers=[
 {name:'A',start:630,end:910,limit:1000,km:4},
 {name:'B',start:660,end:1050,limit:1200,km:9},
 {name:'C',start:540,end:1080,limit:1500,route:false},
 {name:'D',start:540,end:1080,limit:1500,van:false},
 {name:'E',start:540,end:1080,limit:700},
 {name:'F',start:540,end:830,limit:1200}
];
function gate(d,t){return [d.route!==false,d.van!==false,d.limit>=800,d.start<=t&&d.end>=t+240]}
function eligible(t){return drivers.filter(d=>gate(d,t).every(Boolean))}
const scriptWindow=makePresenter();
function previewSlot(t){
 const count=eligible(t).length;
 many('[data-slot]').forEach(b=>{setActive(b,+b.dataset.slot===t);b.querySelector('span').textContent='후보 '+eligible(+b.dataset.slot).length+'명'});
 $('slotDetail').textContent=clock(t)+' 상차 기준';
 $('slotAnswer').textContent=count?'도착 예정 '+clock(t+240):'가장 이른 상차 10:30';
 const output=$('slotAnswer').parentElement;
 output.classList.toggle('warn',!count);resumeEffect(output);
}
function previewWorker(name){
 many('[data-worker]').forEach(b=>setActive(b,b.dataset.worker===name));
 const driver=drivers.find(d=>d.name===name),spare=driver.end-900;
 $('endShift').textContent=clock(driver.end);
 $('shiftDetail').textContent=name+' 기사 배송 후 여유';
 $('spareTime').textContent=(spare>=60?Math.floor(spare/60)+'시간 ':'')+spare%60+'분';
 resumeEffect($('spareTime').parentElement);
}
many('[data-slot]').forEach(b=>b.onclick=()=>previewSlot(+b.dataset.slot));
many('[data-worker]').forEach(b=>b.onclick=()=>previewWorker(b.dataset.worker));
many('[data-capture]').forEach(b=>b.onclick=()=>panel(b.dataset.capture));
previewSlot(600);previewWorker('B');
function setTime(t){
 many('[data-t]').forEach(b=>setActive(b,+b.dataset.t===t));
 document.querySelector('.schedule').style.setProperty('--start',(t-600)/480*100+'%');
 const em=many('.haul em');em[0].textContent=clock(t)+' 출발';em[1].textContent=clock(t+240)+' 도착';
 drivers.slice(0,2).forEach(d=>{
  const ok=gate(d,t).every(Boolean), s=$('avail'+d.name);s.textContent=ok?'가능':'근무 전';s.className=ok?'yes':'no';
  s.previousElementSibling.classList.toggle('ok',ok);
 });
 $('timeResult').textContent=({600:'10시에는 두 기사 모두 근무를 시작하기 전입니다.',630:'10시 반에 출발하면 A 기사가 오후 2시 반까지 운송할 수 있습니다.',660:'11시에는 두 기사 모두 오후 3시까지 운송할 수 있습니다.'})[t];
 resumeEffect($('timeResult'));
}
many('[data-t]').forEach(b=>{b.querySelector('small').textContent='후보 '+eligible(+b.dataset.t).length+'명';b.onclick=()=>{clearFx();setTime(+b.dataset.t)}});
function showTiming(){setTime(reduced.matches?630:600);if(!reduced.matches){delay(2050,()=>setTime(630));delay(5150,()=>setTime(660))}}
$('checks').innerHTML=drivers.map(d=>{
 const test=gate(d,660), ok=test.every(Boolean), values=[test[0]?'운행 가능':'구간 불일치',test[1]?'보유':'차종 불일치',d.limit.toLocaleString('ko-KR')+'kg',clock(d.end)];
 return '<tr class="'+(ok?'good':'')+'"><td>'+d.name+' 기사</td>'+values.map((x,i)=>'<td class="'+(test[i]?'':'fail')+'">'+x+'</td>').join('')+'<td class="'+(ok?'pass':'')+'">'+(ok?'후보':'제외')+'</td></tr>';
}).join('');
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
let useModel=true, ranking=[], queue=[], mode='ready', turn=0;
function rank(model){
 useModel=model;setActive($('priorityModel'),model);setActive($('priorityDistance'),!model);
 $('kmOut').textContent=$('km').value+'km';
 ranking=eligible(660).map(d=>{
   const km=d.name==='A'?4:+$('km').value, fav=d.name==='B'&&$('fav').checked, spare=d.end-900;
   return {name:d.name,km,fav,spare,score:100*scoreLightGBM([km,1500,spare,800/d.limit,Number(fav)])};
 }).sort((a,b)=>(model?b.score-a.score:0)||a.km-b.km);
 ranking.forEach((v,i)=>{
   const el=$('person'+v.name);el.classList.toggle('first',!i);el.style.transform='translateY('+(i*110)+'px)';
   el.innerHTML='<b>'+(i+1)+'순위</b><strong>'+v.name+'</strong><span>'+v.km+'km</span><span>'+v.spare+'분</span><span>'+(v.fav?'선호':'미등록')+'</span><span>'+v.score.toFixed(1)+'점</span>';
 });
 const first=ranking[0];$('rankText').textContent=(model?'모델 점수 '+first.score.toFixed(1)+'점인 ': '상차지에서 '+first.km+'km 떨어진 ')+first.name+' 기사에게 먼저 제안합니다.';
 resetOffer();
}
function baseRank(){clearFx();$('fav').checked=true;$('km').value=9;rank(true)}
$('resetRank').onclick=baseRank;
$('priorityModel').onclick=()=>{clearFx();rank(true)};$('priorityDistance').onclick=()=>{clearFx();rank(false)};
$('fav').onchange=$('km').oninput=()=>{clearFx();rank(useModel)};
function resetOffer(){queue=ranking.map(d=>d.name);mode='ready';turn=0;offerView()}
function offerView(){
 const who=queue[turn], trace=queue.slice(0,turn).map(n=>n+' 기사 거절');
 const next={ready:['추천 완료',who+' 기사 우선','제안 대기','화주가 제안을 보내면\n운송 조건을 확인합니다.',''],
 offered:['제안 중',who+' 기사 응답 대기',who+' 기사','대전에서 부산까지\n냉장 800kg\n11:00 출발, 15:00 도착','<button data-act="decline" class="decline">거절</button><button data-act="accept">수락</button>'],
 accepted:['배차 확정',who+' 기사 배정',who+' 기사 수락','요청 1042번으로\n배차 한 건을 확정했습니다.',''],
 exhausted:['배차 보류','모든 후보가 거절','남은 후보 없음','화주에게 배차 보류 사유를\n표시합니다.','']}[mode];
 ['shipState','shipWho','driverTitle','driverBody'].forEach((id,i)=>$(id).textContent=next[i]);
 $('actions').innerHTML=next[4];$('lineLog').textContent=['요청 1042',...trace,({ready:'상차 시간 11:00 선택',offered:who+' 기사에게 제안',accepted:who+' 기사 수락',exhausted:'배차 보류'})[mode]].join('　/　');
 $('miniMap').style.opacity=mode==='accepted'?1:.76;$('miniMap').classList.toggle('accepted',mode==='accepted');
 $('send').hidden=mode!=='ready';$('send').textContent=mode==='ready'?who+' 기사에게 제안':'';
 const phone=document.querySelector('.phone');phone.classList.remove('buzz');void phone.offsetWidth;
 if(mode==='offered')phone.classList.add('buzz');
 for(const id of ['shipState','driverTitle','lineLog'])resumeEffect($(id));
}
function respond(a){
 if(mode==='ready'&&a==='send')mode='offered';
 else if(mode==='offered'&&a==='accept')mode='accepted';
 else if(mode==='offered'&&a==='decline'){turn++;if(turn===queue.length)mode='exhausted'}
 else return;
 offerView()
}
function stopDemo(){clearFx();$('auto').textContent='▷　자동 시연';$('auto').setAttribute('aria-pressed','false')}
$('send').onclick=()=>{stopDemo();respond('send')};
$('actions').onclick=e=>{stopDemo();respond(e.target.dataset.act)};
$('replay').onclick=()=>{stopDemo();resetOffer()};
$('auto').onclick=()=>{
 if($('auto').getAttribute('aria-pressed')==='true'){stopDemo();return}
 resetOffer();$('auto').textContent='Ⅱ　시연 멈춤';setActive($('auto'),true);
 delay(900,()=>respond('send'));delay(3350,()=>respond('decline'));delay(6000,()=>{respond('accept');stopDemo()});
};
seq('.dialogue>div',.21);seq('.route-list>button');seq('.slotbar>button');seq('#checks tr',.12);seq('.weeks>div',.17);seq('.people>div');seq('.response>div',.27);seq('.questions>p',.29);
many('.database').forEach((el,i)=>{el.style.setProperty('--delay',.36+.45*i+'s')});
setTime(630);showChart(false);baseRank();
function pageFromHash(){
 const name=location.hash.slice(1);
 if(/^s\d+$/.test(name))return Math.max(0,Math.min(pages.length-1,Number(name.slice(1))-1));
 // Keep links to the original 12-slide deck working, notably #9 for the dispatch demo.
 const legacy=Number(name)||1;
 return Number.isInteger(legacy)?Math.min(pages.length-1,Math.max(0,legacy-1+(legacy>2?2:0))):0;
}
function go(index,restart=false){
 if(index<0||index>=pages.length||index===current&&!restart)return;
 clearFx();closePanel();const page=pages[index];
 if(current>=0)pages[current].classList.remove('on');
 current=index;stage.classList.toggle('dark',page.classList.contains('night'));stage.classList.toggle('front',index===0);
 $('top').hidden=!index;$('chapter').textContent=page.dataset.ch;
 $('counter').textContent=fmt(index+1)+' / '+pages.length;$('track').firstElementChild.style.width=((index+1)/pages.length*100)+'%';
 $('previous').disabled=index===0;$('next').disabled=index===pages.length-1;
 if(page.classList.contains('customer'))previewSlot(600);
 if(page.classList.contains('courier'))previewWorker('B');
 if(page.querySelector('.routes'))highlight('');
 if(page.querySelector('.clocks'))showTiming();
 if(page.querySelector('.results'))showChart(false);
 if(page.querySelector('.ranking')){baseRank();if(!reduced.matches){rank(false);delay(2250,()=>rank(true))}}
 if(page.querySelector('.handoff')){stopDemo();resetOffer()}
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
window.addEventListener('beforeprint',()=>{clearFx();setTime(630);showChart(false);baseRank()});
go(pageFromHash());
}
