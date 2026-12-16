// node 발표/build.cjs  — 외부 라이브러리 없이 발표 파일 하나로 묶습니다.
const fs=require('node:fs'),path=require('node:path');
const src=path.join(__dirname,'source'), out=path.join(__dirname,'public');
const read=(file)=>fs.readFileSync(path.resolve(src,file),'utf8');
const b64=file=>fs.readFileSync(path.join(src,file)).toString('base64');
const csv=f=>read('../../모델비교/'+f+'.csv').trim().split(/\r?\n/).slice(1).map(r=>r.split(','));
const runs=csv('runs'), scores=csv('summary').map(([name,n,N,k,p])=>{
  const a=runs.filter(r=>r[1]===name);
  const sum=i=>a.reduce((s,r)=>s+Number(r[i]),0);
  if(a.length!==10||+N!==4716||+n!==10||sum(2)!==+N||sum(3)!==+k||Number((100*k/N).toFixed(2))!==+p) throw Error('실험 표 재확인');
  return {name,n:+n,N:+N,k:+k,p:+p,per:a.map(r=>Number(r[4]))};
});
// 점수식은 김명현의 모델 실험 브랜치에서 같은 요청으로 계산한 회차별 결과입니다.
const scoreRuns=csv('score_runs'), sumOf=i=>scoreRuns.reduce((s,r)=>s+Number(r[i]),0);
if(scoreRuns.length!==10||scoreRuns.some((r,i)=>r[2]!==runs.filter(v=>v[1]==='LightGBM')[i][2]||r[0]!==runs.filter(v=>v[1]==='LightGBM')[i][0]))throw Error('점수식 실험 표 재확인');
scores.splice(1,0,{name:'기사 점수식',n:10,N:sumOf(2),k:sumOf(3),p:Number((100*sumOf(3)/sumOf(2)).toFixed(2)),per:scoreRuns.map(r=>Number(r[4]))});
if(scores.map(s=>s.k).join()!=='2292,2352,2566,2593,2624')throw Error("수락 건수가 바뀌었습니다. 차이와 대본을 새 결과에 맞게 확인해 주세요.");
const map=read('korea.svg').replace(/<\?xml.*?\?>/g,'').trim();
if(!['1041','1042','1043'].every(id=>map.includes('route'+id)))throw Error('지도 경로 누락');
// 마지막 장의 간트차트는 docs/이음로_WBS.csv에서 만듭니다.
const wbs=read('../../docs/이음로_WBS.csv').replace(/^\uFEFF/,'').trim().split(/\r?\n/).map(l=>[...l.matchAll(/(?:^|,)(?:"((?:[^"]|"")*)"|([^,]*))/g)].map(m=>m[1]?.replaceAll('""','"')??m[2]));
const gantt=()=>{
  const [head,...rows]=wbs, sum=rows.pop(), days=head.slice(10).map(h=>h.match(/^(.+) \((\d\d)\/(\d\d)\)$/).slice(1));
  if(rows.length!==22||[head,sum,...rows].some(r=>r.length!==head.length))throw Error('WBS 표를 확인하세요.');
  const color={'기획':'#64748b','데이터':'#0d9488','추천':'#2563eb','서비스':'#7c3aed','통합·마무리':'#475569'};
  const kind=d=>d[0]==='D'?'':d==='주말'?'off':'free';
  const body=rows.map((r,i)=>{
    if(!color[r[1]])throw Error('WBS 업무 영역 확인: '+r[1]);
    return '<tr style="--c:'+color[r[1]]+'"'+(i&&rows[i-1][1]!==r[1]?' class="first"':'')+'><td>'+r[0]+'</td><td class="name">'+r[2]+'</td><td>'+r[3]+'</td><td>'+r[4]+'</td>'+r.slice(10).map((v,j)=>'<td class="'+(v?'on':kind(days[j][0]))+'">'+v+'</td>').join('')+'</tr>';
  }).join('');
  return '<table><colgroup><col style="width:42px"><col style="width:286px"><col style="width:70px"><col style="width:70px"></colgroup><thead><tr><th rowspan="2">ID</th><th rowspan="2">업무명</th><th rowspan="2">주담당</th><th rowspan="2">부담당</th>'
    +days.map(([d])=>'<th class="'+kind(d)+'">'+({'주말':'','공휴일':'휴일'}[d]??d)+'</th>').join('')+'</tr><tr>'
    +days.map(([d,m,n])=>'<th class="'+kind(d)+'">'+(n==='01'?+m+'/'+ +n:+n)+'</th>').join('')+'</tr></thead><tbody>'+body
    +'</tbody><tfoot><tr><td colspan="4">일자별 예정 업무 수</td>'+sum.slice(10).map(v=>'<td>'+v+'</td>').join('')+'</tr></tfoot></table>'
    +'<div class="wbsKey">'+Object.entries(color).map(([k,c])=>'<span style="--c:'+c+'"><i></i>'+k+'</span>').join('')+'<span>● 예정 업무　 12월 14일 시작　 1월 9일 보강　 1월 11일 최종 발표 예정</span></div>';
};
const cues=JSON.parse(read('cues.json'));
const escapeHtml=s=>s.replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;');
const fmt=n=>String(n).padStart(2,'0');
const stamp=t=>fmt(Math.floor(t/60))+':'+fmt(t%60);
let count=0,elapsed=0;
const script=['# 이음로 발표 대본','', '2026년 12월 17일 두 번째 멘토링　·　약 12분 30초　·　28장','',
  '**발표 전**　발표 창에서 `P`로 대본 창을 열고, 청중에게는 발표 창만 공유한다.','',
  '**조작**　`F` 전체 화면　`←` `→` 이동　`M` 목차　`R` 다시 보기　`N` 화면에 메모 표시','',
  '**핵심 시연**　5장 상차 시간　/　10장 다시 매칭　/　13장 차량 상태　/　15장 자동 배차　/　16장 화주 화면　/　19장 모델 비교　/　23장 혼적 검사','',
  '**행동**으로 표시한 줄에서는 화면을 조작하거나 잠시 쉰다. 나머지 문장만 읽는다.',''];
const template=read('deck.html').replace(/<!--LINES-->/g,()=>{
  const c=cues[count++], start=stamp(elapsed);
  elapsed+=c.seconds;
  if(!c.lines.some(l=>l[0]==='do')||!c.lines.some(l=>l[0]==='say')) throw Error('대본 누락 '+count);
  script.push('---','','## '+fmt(count)+'　'+c.title,'','**'+start+' ~ '+stamp(elapsed)+'**　'+c.seconds+'초','');
  const lines=c.lines.map(([type,line])=>{
    script.push((type==='do'?'> **행동**　':'')+line,'');
    return '<li class="cue-'+type+'">'+(type==='do'?'<b>행동</b>':'')+'<span>'+escapeHtml(line)+'</span></li>';
  });
  return '<div class="cue" data-time="'+start+' ~ '+stamp(elapsed)+'" data-seconds="'+c.seconds+'"><h4>'+escapeHtml(c.title)+'</h4><ol>'+lines.join('')+'</ol></div>';
});
if(count!==28||count!==cues.length||elapsed!==759||count!==(template.match(/<section /g)||[]).length)throw Error('장수와 대본 시간을 확인하세요.');
const html=template.replace('/*STYLES*/',()=>read('style.css')+'\n'+read('comparison.css')+'\n'+read('reader.css')+'\n'+read('design.css'))
  .replace('/*DECK_JS*/',()=>read('reader.js')+'\n'+read('deck.js'))
  .replace('/*RESULTS*/',()=>JSON.stringify(scores))
  .replace('<!--MAP-->',()=>map)
  .replace('<!--WBS-->',gantt)
  .replace('<!--CREDITS-->',()=>read('map-source.txt').trim().replaceAll('&','&amp;').replaceAll('<','&lt;'))
  .replace('/*LICENSE*/',()=>read('OFL.txt').replaceAll('*/','* /'))
  .replace('__FONT__',()=>b64('PretendardVariable.woff2'))
  .replace('__SENDY__',()=>b64('sendy.jpg'))
  .replace('__ONECALL__',()=>b64('onecall.jpg'))
  .replace(/__UI_(\w+?)__/g,(_,k)=>b64('ui/'+k+'.webp'))
  .replace('__COVER__',()=>b64('cover.png'));
if(/__FONT__|__COVER__|__UI_/.test(html)) throw Error('빌드 오류');
fs.mkdirSync(out,{recursive:true});fs.writeFileSync(path.join(out,'index.html'),html);
fs.writeFileSync(path.join(__dirname,'발표자 메모.md'),script.join('\n'));
console.log('발표/public/index.html',Buffer.byteLength(html),'bytes');
