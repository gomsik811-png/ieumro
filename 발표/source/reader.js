// Presentation and speaker view use the same line-by-line script, including offline.
function makePresenter(){
  let popup=null;
  function sync(page){
    if(popup&&!popup.closed)popup.postMessage({type:'ieumro-slide',page},location.origin==='null'?'*':location.origin);
  }
  function open(page){
    if(popup&&!popup.closed){sync(page);popup.focus();return true}
    const link=new URL(location.href);
    link.searchParams.set('view','script');
    popup=window.open(link.href,'_blank','popup=yes,width=910,height=820,resizable=yes,scrollbars=yes');
    return !!popup;
  }
  return {open,sync};
}
function openScriptReader(){
  const items=Array.from(document.querySelectorAll('section .cue'));
  const title=i=>items[i].querySelector('h4').textContent;
  const num=i=>String(i+1).padStart(2,'0');
  const el=id=>document.getElementById(id);
  const fromUrl=()=>Math.max(0,Math.min(items.length-1,Number(location.hash.match(/^#s(\d+)$/)?.[1]||1)-1));
  document.body.className='reading';
  document.body.innerHTML=`<div id="reader">
    <header><b>이음로 발표 대본</b><span>약 12분 30초</span>
      <select id="jump" aria-label="대본 선택"></select>
      <button id="showAll" aria-pressed="false">전체 보기</button>
    </header>
    <main id="scriptText"></main>
    <nav><button id="backCue">‹ 이전</button><div><span>다음 장</span><b id="upNext"></b></div><button id="nextCue">다음 ›</button></nav>
    </div>`;
  const main=el('scriptText'),jump=el('jump');
  let index=fromUrl(),all=false;
  const articles=items.map((cue,i)=>{
    jump.add(new Option(num(i)+'　'+title(i),String(i)));
    const article=document.createElement('article');
    article.innerHTML='<div class="readMeta"><strong>'+num(i)+' / '+items.length+'</strong><span>'+cue.dataset.time+'　·　'+cue.dataset.seconds+'초</span></div>';
    article.append(cue);main.append(article);
    return article;
  });
  function show(i,overview=false){
    if(!Number.isInteger(i)||i<0||i>=items.length)return;
    index=i;all=overview;
    document.body.classList.toggle('allCues',all);
    el('showAll').textContent=all?'한 장씩':'전체 보기';
    el('showAll').setAttribute('aria-pressed',String(all));
    jump.value=String(i);
    articles.forEach((a,n)=>a.classList.toggle('present',i===n));
    el('backCue').disabled=i===0;el('nextCue').disabled=i===items.length-1;
    el('upNext').textContent=i+1<items.length?num(i+1)+'　'+title(i+1):'질문과 답변';
    document.title=num(i)+' '+title(i)+' · 이음로 발표 대본';
    history.replaceState(null,'','#s'+num(i));
    if(all)articles[i].scrollIntoView({block:'start'});else window.scrollTo(0,0);
  }
  el('backCue').onclick=()=>show(index-1);
  el('nextCue').onclick=()=>show(index+1);
  el('showAll').onclick=()=>show(index,!all);
  jump.onchange=()=>{show(Number(jump.value));jump.blur()};
  window.addEventListener('message',e=>{
    if(window.opener&&e.source===window.opener&&e.origin===location.origin&&e.data?.type==='ieumro-slide')show(e.data.page);
  });
  window.addEventListener('hashchange',()=>show(fromUrl()));
  window.addEventListener('keydown',e=>{
    if(e.ctrlKey||e.altKey||e.metaKey||e.target===jump)return;
    const target={ArrowRight:index+1,ArrowLeft:index-1,Home:0,End:items.length-1}[e.key];
    if(target!=null){e.preventDefault();show(target)}
  });
  show(index);
}
