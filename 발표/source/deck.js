'use strict';
const byId=id=>document.getElementById(id);
const pages=Array.from(document.querySelectorAll('#slides>section'));
const qs=s=>Array.from(document.querySelectorAll(s));
const pad=n=>String(n).padStart(2,'0');
const demos={
  1042:[
    ['시간 비교','10시에는 후보가 없고, 10시 30분에는 한 명이 가능합니다.','comparison',null],
    ['추천 콜','상차를 10시 30분으로 바꾸자 기사 A에게 제안이 도착했습니다.','searching','offer'],
    ['수신 중단','기사 A가 콜을 끄자 화주 화면에서 추천이 보류됐습니다.','paused','off'],
    ['콜 복원','기한 안에 다시 켜자 같은 조건의 제안이 돌아왔습니다.','searching','on'],
    ['기사 수락','요청 1042가 양쪽 화면에서 계약 서명 단계로 넘어갔습니다.','signed-needed','accepted']
  ],
  1041:[
    ['직접 배차','화주가 올린 용인 출발 화물을 기사 D3가 선택했습니다.','open','detail'],
    ['계약 서명','수락한 구간과 운임을 양쪽 계약서에서 대조합니다.','contract','contract'],
    ['상차 준비','두 사람이 모두 서명하면 상차를 완료할 수 있습니다.','signed','ready'],
    ['상차 완료','화주가 상차 완료를 확인하고, 기사는 다음 단계를 선택합니다.','loaded','loaded'],
    ['운송 중','화주는 운송 단계와 배차 차량번호를 확인합니다.','transit','transit'],
    ['하차 완료','화주 화면에서 1041번 운송 완료를 확인했습니다.','delivered',null]
  ]
};
let current=1,activeId=0,step=0,record='';
function resize(){
  byId('stage').style.setProperty('--scale',Math.min(innerWidth/1600,innerHeight/900));
}
function imageAt(el,name){el.src=photos[name];}
qs('[data-ui]').forEach(el=>imageAt(el,el.dataset.ui));
qs('.rows,.steps,.outcomes,.phones,.covertext,.demos,.rates,.matrix,.results tbody,.people tbody').forEach(block=>{
  Array.from(block.children).forEach((e,i)=>e.style.setProperty('--d',(.07+(block.matches('.matrix')?i*.002:i*.085))+'s'));
});
function showDemo(){
  const steps=demos[activeId];
  step=Math.min(steps.length,Math.max(1,step));
  const [,title,s,d]=steps[step-1];
  byId('demoLabel').textContent='화면 기록 재생　 /　 요청 '+activeId+'　 /　 '+pad(step)+' － '+pad(steps.length);
  byId('demoTitle').textContent=title;
  byId('demoPics').classList.toggle('solo',!d);
  byId('driverPic').closest('figure').hidden=!d;
  imageAt(byId('shipperPic'),'shipper-'+activeId+'-'+s);
  if(d)imageAt(byId('driverPic'),'driver-'+activeId+'-'+d);
  byId('pick').replaceChildren(...steps.map((row,i)=>{
    const a=document.createElement('a');
    a.href='#d'+activeId+'-'+(i+1);
    a.textContent=pad(i+1)+'　'+row[0];
    if(step===i+1){a.className='chosen';a.setAttribute('aria-current','step')}
    return a;
  }));
}
function render(){
  const hash=location.hash;
  const demo=hash.match(/^#d(104[12])-(\d{1,2})$/);
  const report=hash.match(/^#e-(test|model|fare)$/);
  activeId=demo?Number(demo[1]):0;
  record=report?report[1]:'';
  const reportPage={model:9,fare:7,test:17};
  const num=Number(hash.match(/^#s?(\d+)$/)?.[1]||1);
  current=demo?18:report?reportPage[record]:Math.max(1,Math.min(num,pages.length));
  byId('demo').hidden=!demo;
  byId('evidence').hidden=!report;
  byId('stage').hidden=!!report;
  byId('nav').hidden=!!demo;
  byId('top').hidden=!!demo||current===1;
  const page=pages[current-1];
  pages.forEach(p=>p.classList.toggle('active',p===page&&!demo&&!report));
  byId('stage').className=page.classList.contains('night')?'dark':'';
  byId('stage').classList.toggle('front',current===1);
  byId('chapter').textContent=page.dataset.ch;
  byId('count').textContent=pad(current)+' / '+pages.length;
  byId('prev').disabled=current===1;
  byId('next').disabled=current===pages.length;
  byId('track').firstElementChild.style.width=current*100/pages.length+'%';
  if(demo){step=Number(demo[2]);showDemo()}
  if(report){
    byId('back').href='#s'+pad(current);
    qs('#evidence>article').forEach(p=>p.hidden=p.id!=='result-'+record);
    byId('evidence').scrollTop=0;
  }
  document.title='이음로 · '+(demo?'시연 '+activeId:report?'검증 자료':page.dataset.ch+'　'+pad(current)+'/'+pages.length);
  if(document.activeElement?.matches('a'))document.activeElement.blur();
}
function visit(dest){
  if(location.hash===dest)return;
  history.replaceState(null,'',dest);
  render();
}
function go(n){visit('#s'+pad(Math.max(1,Math.min(n,pages.length))))}
function move(dx){
  if(record)return;
  if(!activeId){go(current+dx);return}
  const n=step+dx;
  if(n<1||n>demos[activeId].length){go(18);return}
  visit('#d'+activeId+'-'+n);
}
document.addEventListener('click',e=>{
  const link=e.target.closest('a[href^="#"]');
  if(link&&!e.ctrlKey&&!e.metaKey&&!e.shiftKey){e.preventDefault();visit(link.hash)}
});
byId('next').onclick=()=>move(1);
byId('prev').onclick=()=>move(-1);
async function full(){
  try{if(document.fullscreenElement)await document.exitFullscreen();else await document.documentElement.requestFullscreen()}
  catch{byId('screen').textContent='F11'}
}
byId('screen').onclick=full;
addEventListener('keydown',e=>{
  if(e.altKey||e.ctrlKey||e.metaKey||e.repeat)return;
  const k=e.key.toLowerCase();
  if(k==='escape'&&(activeId||record)){go(current);return}
  if(k==='f'){full();return}
  if(record)return;
  if(k===' '&&e.target.matches('button:focus-visible'))return;
  if(k==='home'){go(1);return}
  if(k==='end'){go(pages.length);return}
  if(k==='r'){
    const p=pages[current-1];p.getAnimations({subtree:true}).forEach(a=>{a.currentTime=0;a.play()});return;
  }
  const dx={arrowright:1,arrowdown:1,pagedown:1,' ':1,arrowleft:-1,arrowup:-1,pageup:-1}[k];
  if(dx){e.preventDefault();move(dx)}
});
let touch;
addEventListener('touchstart',e=>{touch=e.target.closest('button,a')?null:e.touches[0]},{passive:true});
addEventListener('touchend',e=>{
  if(!touch||record)return;
  const x=e.changedTouches[0].clientX-touch.clientX,y=e.changedTouches[0].clientY-touch.clientY;
  if(Math.abs(x)>44&&Math.abs(x)>Math.abs(y)*1.5)move(-Math.sign(x));touch=null;
},{passive:true});
addEventListener('resize',resize);addEventListener('hashchange',render);
resize();render();
