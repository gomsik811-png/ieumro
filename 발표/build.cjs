// node 발표/build.cjs — 시연 이미지, 시험 기록, 폰트를 단일 HTML에 포함합니다.
const fs=require('node:fs'), path=require('node:path');
const base=path.join(__dirname,'source');
const read=name=>fs.readFileSync(path.join(base,name),'utf8').replace(/^\uFEFF/,'').replace(/\r\n/g,'\n').trimEnd();
const image=name=>fs.readFileSync(path.join(base,name)).toString('base64');
const escape=s=>s.replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;');
function check(ok,msg){if(!ok)throw new Error(msg)}
const csv=name=>read(name).split('\n').slice(1).map(row=>row.split(','));
const num=x=>Number(x).toLocaleString('en-US');
const results=csv('evidence/model-summary.csv');
check(results.map(r=>r[3]).join()==='2292,2352,2566,2593,2624','추천 결과 재검토');
const modelNames=['거리순','팀 점수식','로지스틱 회귀','랜덤 포레스트','LightGBM'];
const bars=results.map((r,i)=>{
  check(+r[1]===10 && +r[2]===4716 && +(r[3]*100/r[2]).toFixed(2)===+r[4],'평가 분모 확인');
  return '<div><span>'+modelNames[i]+'</span><span>'+num(r[3])+'</span><b>'+Number(r[4]).toFixed(2)+'%</b><i style="--w:'+r[4]+'%"></i></div>';
}).join('');
const fares=csv('evidence/fare-summary.csv'),order=[0,3,5,4,1,2];
const methods=['차량별 중앙값','차량별 직선거리 회귀','차량별 도로거리 회귀','릿지 회귀 · 기본 변수 21개','릿지 회귀 · 도로 포함 28개','릿지 회귀 · 통행료 관련 제외 25개'];
check(fares.every(f=>+f[2]===164989 && +f[3]===5525)&&fares.map(r=>Math.round(r[4])).join()==='104372,39125,33164,46682,49923,47632','운임 오차 재확인');
const costs=order.map(i=>'<div><span>'+methods[i]+'</span><b class="won">'+num(Math.round(fares[i][4]))+'</b><i style="--w:'+100*fares[i][4]/105000+'%"></i></div>').join('');
const pairs=csv('pairs.csv');
const names=['상온식품','농산물','냉장식품','냉동식품','수산물','생활용품','가전','가구','기계','건축자재','비료사료','화학제품','위험물','기타'];
const types=pairs.slice(0,14).map(r=>r[3]);
const grid=new Map(pairs.map(r=>[r[1]+'/'+r[3],r]));
const glyph={ALLOW:'○',REVIEW:'△',DENY:'×'};
check(grid.size===196 && Object.keys(glyph).map(g=>pairs.filter(r=>r[6]===g).length).join()==='54,75,67','화물 분류 통계');
let matrix='<b>기존 ↓</b>'+names.map(t=>'<b class="toplab">'+t+'</b>').join('');
types.forEach((a,i)=>{
  matrix+='<b>'+names[i]+'</b>';
  for(const b of types){
    const r=grid.get(a+'/'+b),g=r[6];
    check(g===r[5] && g===grid.get(b+'/'+a)[6],'호환성 불일치');
    matrix+='<i class="'+g+'" title="'+r[2]+' / '+r[4]+'">'+glyph[g]+'</i>';
  }
});
const css='/* '+read('OFL.txt').replaceAll('*/','* /')+' */\n'+read('style.css').replace('@@font',()=>image('PretendardVariable.woff2'))+'\n'+read('legacy.css');
const photos={};
for(const f of fs.readdirSync(path.join(base,'ui')).filter(f=>/^[a-z0-9-]+\.png$/.test(f)).sort()){
  photos[f.slice(0,-4)]='data:image/png;base64,'+image('ui/'+f);
}
const stats=JSON.parse(read('evidence/totals.json'));
let evidence=read('evidence.html').replace(/\[\[([\w.-]+)\]\]/g,(_,file)=>escape(read('evidence/'+file)));
let html=read('deck.html');
for(const [slot,value] of Object.entries({
  '/*STYLE*/':css,'@@cover':'data:image/png;base64,'+image('cover.png'),
  '<!--MAP-->':read('korea.svg'),'<!--WBS-->':read('wbs.html'),
  '<!--EVIDENCE-->':evidence,'<!--MATRIX-->':matrix,'<!--MODELROWS-->':bars,'<!--FAREROWS-->':costs,
  '/*ASSETS*/':'const photos='+JSON.stringify(photos)+';', '/*JS*/':read('deck.js')
})){
  check(html.includes(slot),slot);
  html=html.replace(slot,()=>value);
}
html=html.replace(/\{\{(\w+)\}\}/g,(_,key)=>{check(stats[key],key);return escape(stats[key])});
check((html.match(/<section /g)||[]).length===20&&html.lastIndexOf('class="scene wbs"')>html.lastIndexOf('<section '),'WBS 위치');
check(!/대본|발표 메모|발표자|설명칸|view=script|\.env\b|C:\\Users|readerOpen|scriptWindow|cue-say|<aside|localhost|127\.0\.0\.1/.test(html),'비공개 자료 검토');
check((read('evidence/develop.txt').match(/\.\.\. ok$/gm)||[]).length===79,'팀 단위 시험');
check((read('evidence/cargo.txt').match(/\.\.\. ok$/gm)||[]).length===97,'혼적 단위 시험');
fs.mkdirSync(path.join(__dirname,'public'),{recursive:true});
fs.writeFileSync(path.join(__dirname,'public/index.html'),html+'\n');
console.log('20 slides | '+Object.keys(photos).length+' images | '+Buffer.byteLength(html)+' bytes');
