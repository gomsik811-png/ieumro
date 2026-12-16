// node 발표/build.cjs  — 외부 라이브러리 없이 발표 파일 하나로 묶습니다.
const fs=require('node:fs'),path=require('node:path');
const src=path.join(__dirname,'source'), out=path.join(__dirname,'public');
const read=(file)=>fs.readFileSync(path.resolve(src,file),'utf8');
const b64=file=>fs.readFileSync(path.join(src,file)).toString('base64');
const cues=JSON.parse(read('cues.json'));
const escapeHtml=s=>s.replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;');
const fmt=n=>String(n).padStart(2,'0');
const stamp=t=>fmt(Math.floor(t/60))+':'+fmt(t%60);
let count=0,elapsed=0;
const script=['# 이음로 발표 대본','', '2026년 12월 17일 두 번째 멘토링　·　약 5분　·　15장','',
  '**발표 전**　발표 창에서 `P`로 대본 창을 열고, 청중에게는 발표 창만 공유한다.','',
  '**조작**　`F` 전체 화면　`←` `→` 이동　`M` 목차　`R` 다시 보기　`N` 화면에 메모 표시','',
  '**핵심 시연**　4장 시각 변경　/　6장 차량 상태　/　8장 자동 배차　/　12장 혼적 검사','',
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
if(count!==15||count!==cues.length||elapsed!==300||count!==(template.match(/<section /g)||[]).length)throw Error('장수와 대본 시간을 확인하세요.');
const html=template.replace('/*STYLES*/',()=>read('style.css')+'\n'+read('comparison.css')+'\n'+read('reader.css')+'\n'+read('design.css'))
  .replace('/*DECK_JS*/',()=>read('reader.js')+'\n'+read('deck.js'))
  .replace('/*LICENSE*/',()=>read('OFL.txt').replaceAll('*/','* /'))
  .replace('__FONT__',()=>b64('PretendardVariable.woff2'))
  .replace('__COVER__',()=>b64('cover.png'));
if(/__FONT__|__COVER__|\/\*DECK_JS\*\/|<!--[A-Z]+-->/.test(html)) throw Error('빌드 오류');
fs.mkdirSync(out,{recursive:true});fs.writeFileSync(path.join(out,'index.html'),html);
fs.writeFileSync(path.join(__dirname,'발표자 메모.md'),script.join('\n'));
console.log('발표/public/index.html',Buffer.byteLength(html),'bytes');
