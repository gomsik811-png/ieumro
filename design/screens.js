// 이음로 화면 설계: 화면마다 HTML 문자열을 돌려준다. 데이터는 모두 시연용 가상 값이다.
const won = n => n.toLocaleString('ko-KR') + '원';
const hm = m => `${String(Math.floor(m / 60)).padStart(2, '0')}:${String(m % 60).padStart(2, '0')}`;
const span = m => [Math.floor(m / 60) && `${Math.floor(m / 60)}시간`, m % 60 && `${m % 60}분`].filter(Boolean).join(' ') || '0분';

const ROUTE = { from: '대전 대덕', fromHub: '오정농수산물도매시장', to: '부산 강서', toHub: '강동농협 APC', km: 260 };
// 기사 A(오세진)의 조건: 근무 10:20~15:10, 상차지까지 4km·10분, 냉장 1톤
const ME = { load: 15, drive: 210, unload: 15, near: 4, approach: 10, on: 620, off: 910, cap: 1000 };
const call = (id, start, kg, fare, more) => ({ id, ...ROUTE, ...ME, kind: 'COLD', item: '식품', start, kg, fare, ...more });
const CALLS = {
  1042: call(1042, 660, 800, 312000, { due: 590, why: '빈 차이고, 상차지와 가깝습니다' }),
  1044: call(1044, 630, 500, 280000, { due: 545, why: '빈 차이고, 상차지와 가깝습니다' }),
  1045: call(1045, 645, 900, 300000, { due: 560, why: '빈 차이고, 상차지와 가깝습니다' }),
  1046: call(1046, 650, 600, 295000),
  1047: call(1047, 660, 1500, 390000),
  1048: call(1048, 640, 700, 270000, { kind: 'DRY' }),
};
const RECS = [1044, 1045, 1042];   // 추천 콜. 점수순(70.9, 70.3, 67.3). 점수는 화면에 보여 주지 않는다
const DIRECT = [1046, [1047, '적재 한도 1,000kg 초과'], [1048, '차종이 맞지 않음']];   // 콜 목록(직접 배차)
const FEE = 0.05;   // 화면 예시용 중개 수수료율. 실제 요율은 정하지 않음
const end = c => c.start + c.load + c.drive + c.unload;

const sign = (c, size = '') => `<div class="sign ${size}"><div class="sign-in">
  <b>${c.from}</b><div class="way"><span>${c.km}km</span></div><b class="to">${c.to}</b>
  ${size === 's' ? '' : `<div class="hubs"><small>${c.fromHub}</small><small class="to">${c.toHub}</small></div>`}</div></div>`;

const day = c => {
  const t0 = c.start - c.approach, all = c.off - t0, pc = m => (m / all * 100).toFixed(2) + '%', e = end(c), free = c.off - e;
  return `<div class="day ${free < 30 ? 'tight' : ''}" role="img" aria-label="${hm(t0)} 출발, ${hm(c.start)} 상차, ${hm(e)} 하차 완료, ${hm(c.off)} 근무 종료까지 ${span(free)} 여유">
  <div class="bar"><i class="ap" style="width:${pc(c.approach)}"></i><i class="op" style="width:${pc(c.load)}"></i><i class="dr" style="width:${pc(c.drive)}"></i><i class="op" style="width:${pc(c.unload)}"></i><i class="fr" style="flex:1"></i></div>
  <div class="at"><span style="left:${pc(c.approach)}"><strong>${hm(c.start)}</strong>상차</span><span class="mid" style="${free < 80 ? 'right:84px' : `left:${pc(e - t0)}`}"><strong>${hm(e)}</strong>하차 완료</span><span class="end"><strong>${hm(c.off)}</strong>근무 끝</span></div></div>`;
};
// 추천 콜끼리 비교하도록 모든 카드가 같은 시간 축(근무 시작~끝)을 쓴다
const strip = c => { const pc = m => (m / (c.off - c.on) * 100).toFixed(2) + '%'; return `<div class="strip" role="img" aria-label="${hm(c.start - c.approach)} 출발, ${hm(end(c))} 하차 완료"><i style="width:${pc(c.start - c.approach - c.on)}"></i><i class="ap" style="width:${pc(c.approach)}"></i><i class="op" style="width:${pc(c.load)}"></i><i class="dr" style="width:${pc(c.drive)}"></i><i class="op" style="width:${pc(c.unload)}"></i></div>`; };
const due = (c, s = {}) => Math.max(0, c.due - (s.t || 0));
const left = (c, s) => { const n = due(c, s); return `<time data-due="${c.id}">응답 ${Math.floor(n / 60)}:${String(n % 60).padStart(2, '0')} 남음</time>`; };
const kind = c => `<span class="kind ${c.kind === 'COLD' ? 'cold' : ''}">${c.kind === 'COLD' ? '냉장' : '일반'}</span>`;
const deal = c => `<div class="deal"><p class="cargo">${kind(c)}${c.kg.toLocaleString()}kg<small>${c.item}, 적재 한도 ${c.cap.toLocaleString()}kg</small></p>
  <p class="fare"><b>${won(c.fare)}</b><small>km당 ${won(Math.round(c.fare / c.km))}</small></p></div>`;

const callCard = (c, { s = {}, buttons = true, rec = RECS.includes(c.id) } = {}) => `<article class="call" aria-label="요청 ${c.id}">
  ${rec ? `<div class="first"><span>추천 콜입니다.</span>${left(c, s)}</div>` : ''}
  ${sign(c)}<div class="in">${day(c)}${deal(c)}${c.why ? `<p class="why">${c.why}</p>` : ''}
  ${buttons ? `<div class="acts">${rec ? `<button class="btn" data-go="declined" data-id="${c.id}">거절</button>` : '<button class="btn" data-go="list">닫기</button>'}<button class="btn go" data-go="confirm" data-id="${c.id}">수락하기</button></div>` : ''}</div></article>`;

// 추천 콜 탭의 작은 카드. 세 건이 한 화면에 들어온다
const recCard = (c, s) => { const free = c.off - end(c); return `<article class="rec" aria-label="추천 콜, 요청 ${c.id}"><button class="see" data-call="${c.id}" aria-label="요청 ${c.id} 자세히 보기">${sign(c, 's')}
  <span class="row"><span><b>${hm(c.start)}</b> 상차, <b>${hm(end(c))}</b> 하차</span><b class="won">${won(c.fare)}</b></span>${strip(c)}
  <span class="row sub"><span>${kind(c)}${c.kg}kg</span><span class="${free < 30 ? 'tight' : ''}">근무 끝까지 ${span(free)} 여유</span></span></button>
  <div class="acts"><button class="btn sm" data-go="declined" data-id="${c.id}">거절</button><button class="btn go sm" data-go="confirm" data-id="${c.id}">수락하기</button>${left(c, s)}</div></article>`; };

const mini = (c, label) => `<button class="mini ${label ? 'off' : ''}" ${label ? 'disabled' : `data-call="${c.id}"`}>${sign(c, 's')}<span class="row"><span>${label || `${hm(c.start)} 상차, ${hm(end(c))} 하차`}</span><b>${won(c.fare)}</b></span>
  ${label ? '' : `<span class="row" style="padding-top:0"><span>${kind(c)}${c.kg}kg</span><span>근무 끝까지 ${span(c.off - end(c))} 여유</span></span>`}</button>`;

const openRecs = (s = {}) => s.taken ? [] : RECS.filter(id => !(s.gone || []).includes(id)).map(id => CALLS[id]).filter(c => due(c, s) > 0);
const nav = (on, s) => { const n = openRecs(s).length; return `<nav class="nav" aria-label="기사 메뉴">${[['home', '추천 콜'], ['list', '콜 목록'], ['trip', '내 운송'], ['money', '정산'], ['me', '내 정보']].map(([k, t]) => `<button data-go="${k}" ${k === on ? 'aria-current="page"' : ''}>${t}${k === 'home' && n ? `<em aria-label="${n}건">${n}</em>` : ''}</button>`).join('')}</nav>`; };
const head = (title, back) => `<div class="top">${back ? `<div class="bk"><button data-go="${back}">이전</button></div>` : ''}<h2>${title}</h2></div>`;
const truck = (on = true) => `<div class="top truck"><p><b>냉장 1톤, 빈 차</b>대전 대덕까지 4km</p><button class="sw" data-go="${on ? 'off' : 'home'}" aria-pressed="${on}">콜 받기<i></i></button></div>`;
const phone = inner => `<div class="phone">${inner}</div>`;
const pick = s => CALLS[s.id] || CALLS[1042];
const stamp = t => `<b>서명 완료</b>${t}`;

const DRIVER = {
  home: (s = {}) => {
    const list = openRecs(s);
    return phone(`${truck()}<div class="body">${s.lost ? `<p class="warn">다른 기사에게 배차되었습니다.</p>${mini(CALLS[s.lost], '마감됨')}` : ''}${list.length
      ? `<div class="cnt"><h3>추천 콜입니다.</h3><span>${list.length}건</span></div>${list.map(c => recCard(c, s)).join('')}`
      : s.taken ? '<div class="panel"><h3>운송이 확정되어 추천 콜을 마감했습니다</h3><p class="note" style="margin-bottom:14px">시간이 겹치는 콜은 받을 수 없습니다.</p><button class="btn go wide" data-go="trip">내 운송 보기</button></div>'
      : '<div class="panel"><h3>지금 받은 추천 콜이 없습니다</h3><p class="note" style="margin-bottom:14px">새 추천 콜이 오면 이 탭에 모아 보여 드립니다.</p><button class="btn wide" data-go="list">콜 목록에서 직접 고르기</button></div>'}</div>${nav('home', s)}`);
  },
  detail: (s = {}) => { const c = pick(s), rec = RECS.includes(c.id); return phone(`${head(rec ? '추천 콜 자세히 보기' : '콜 자세히 보기', rec ? 'home' : 'list')}<div class="body">${callCard(c, { s })}</div>${nav(rec ? 'home' : 'list', s)}`); },
  list: (s = {}) => phone(`${head('콜 목록')}<div class="body"><p class="note" style="padding:0 4px">화주가 직접 배차로 올린 화물입니다. 조건에 맞는 콜을 골라 수락하세요.</p>${DIRECT.map(d => Array.isArray(d) ? mini(CALLS[d[0]], d[1]) : s.taken ? mini(CALLS[d], '확정된 운송과 시간이 겹침') : mini(CALLS[d])).join('')}</div>${nav('list', s)}`),
  confirm: (s = {}) => {
    const A = pick(s), hit = openRecs(s).filter(c => c.id !== A.id && c.start - c.approach < end(A) && A.start - A.approach < end(c)).length;
    return phone(`${head('콜 자세히 보기', 'home')}<div class="body">${callCard(A, { s })}</div>
    <div class="shade"><div class="sheet" role="dialog" aria-modal="true" aria-labelledby="cf"><h2 id="cf">이 조건으로 운송할까요?</h2>${sign(A, 's')}
    <dl class="list"><div><dt>출발</dt><dd>${hm(A.start - A.approach)}까지 출발해야 합니다</dd></div><div><dt>상차</dt><dd>12월 24일 ${hm(A.start)}</dd></div><div><dt>화물</dt><dd>냉장 식품 ${A.kg}kg</dd></div><div class="sum"><dt>운임</dt><dd>${won(A.fare)}</dd></div></dl>
    <p class="note" style="margin-bottom:12px">수락하면 배차가 확정되고 계약서가 만들어집니다.${hit ? ` 시간이 겹치는 다른 추천 콜 ${hit}건은 마감됩니다.` : ''}</p>
    <div class="acts"><button class="btn" data-go="back">닫기</button><button class="btn go" data-go="contract">수락 확정</button></div></div></div>`); },
  contract: (s = {}) => { const A = pick(s); return phone(`${head('계약서 확인', s.signed ? 'trip' : '')}<div class="body"><p class="ok">배차가 확정되었습니다. 두 사람이 서명하면 상차할 수 있습니다.</p>
    <article class="paper"><header><h2>화물 운송 계약서</h2><p>시연용 문서<br>요청 ${A.id}, 1버전</p></header>${sign(A, 's')}
    <dl class="list" style="margin-top:8px"><div><dt>상차</dt><dd>12월 24일 ${hm(A.start)}<br>오정농수산물도매시장</dd></div><div><dt>하차</dt><dd>12월 24일 ${hm(end(A))} 예정<br>강동농협 APC</dd></div><div><dt>화물</dt><dd>냉장 식품 ${A.kg}kg</dd></div><div><dt>혼적</dt><dd>다른 화물과 함께 싣지 않음</dd></div><div><dt>차량</dt><dd>냉장 1톤, 부산 80바 0000</dd></div><div class="sum"><dt>계약 운임</dt><dd>${won(A.fare)}</dd></div></dl>
    <div class="seals"><div class="seal on"><span>화주</span>${stamp('10:12')}</div><div class="seal ${s.signed ? 'on' : ''}"><span>기사</span>${s.signed ? stamp('10:13') : '<b>서명 필요</b>아래에서 서명'}</div></div></article></div>
    <div class="foot">${s.signed ? '<button class="btn go wide" data-go="trip">내 운송으로 가기</button>' : '<button class="btn go wide" data-go="signed">계약서에 서명하기</button>'}</div>`); },
  trip: (s = {}) => {
    const A = pick(s), n = s.step ?? 1, st = ['서명 완료', '상차 완료', '운송 시작', '하차 완료'], tm = ['10:13', hm(A.start + 15), hm(A.start + 18), hm(end(A))], next = ['', '상차 완료하기', '운송 시작하기', '하차 완료하기'];
    const msg = ['', `${hm(A.start - A.approach)}까지 출발하세요`, '짐을 모두 실었습니다', '부산 강서로 이동 중입니다', '운송을 마쳤습니다'][n];
    return phone(`${head('내 운송')}<div class="body"><div class="panel" style="padding:8px 8px 14px">${sign(A)}<p style="padding:14px 8px 0;font-size:21px;font-weight:700;letter-spacing:-.02em">${msg}</p></div>
    <div class="panel"><ol class="steps">${st.map((t, i) => `<li class="${i < n ? 'd' : i === n ? 'n' : ''}"><span>${t}</span><time>${i < n ? tm[i] : i === 3 ? `${hm(end(A))} 예정` : ''}</time></li>`).join('')}</ol>
    ${s.cost ? '<p class="ok">대기료 20,000원을 보냈습니다. 화주 승인을 기다립니다.</p>' : '<button class="btn sm wide" data-go="cost">추가 비용 올리기</button>'}</div>
    <div class="panel"><dl class="list"><div><dt>계약 운임</dt><dd>${won(A.fare)}</dd></div><div><dt>화물</dt><dd>냉장 식품 ${A.kg}kg</dd></div></dl><button class="btn sm wide" data-go="contract2">계약서 보기</button></div></div>
    <div class="foot">${n < 4 ? `<button class="btn go wide" data-go="step">${next[n]}</button>` : '<button class="btn go wide" data-go="money">정산 보기</button>'}</div>${nav('trip', s)}`);
  },
  mix: () => phone(`${head('함께 실을 화물', 'trip')}<div class="body"><article class="call">${sign({ from: '천안', fromHub: '', to: '대구', toHub: '', km: 220 }, 's')}<div class="in">
    <div class="deal" style="margin:0;padding:0;border:0"><p class="cargo"><span class="kind">일반</span>500kg<small>식품, 요청 1061</small></p><p class="fare"><b>+75,000원</b><small>추가 비용 5,000원을 뺀 금액</small></p></div>
    <p class="why">부산 하차가 30분 늦어지지만 마감 16:00을 지킵니다</p>
    <h3 style="padding:14px 0 8px">실은 무게, 한도 5,000kg</h3><div class="segs">${[['서울에서 천안', 2000, 0], ['천안에서 대전', 3000, 500], ['대전에서 대구', 4500, 500], ['대구에서 부산', 3500, 0]].map(([n, b, a]) => `<div class="seg"><p><span>${n}</span><b>${(b + a).toLocaleString()}kg${b + a === 5000 ? ', 가득 참' : ''}</b></p><div class="g"><i style="width:${b / 50}%"></i><i class="add" style="width:${a / 50}%"></i></div></div>`).join('')}</div>
    <div class="acts"><button class="btn">거절</button><button class="btn go">함께 싣기</button></div></div></article>
    ${mini({ from: '대구', to: '부산', km: 100, fare: 57000, start: 800, load: 0, drive: 0, unload: 0, off: 0 }, '다음 제안, 1,000kg 일반')}
    <p class="note" style="padding:0 4px">하나를 수락하면 남은 무게와 시간을 다시 계산합니다.</p></div>${nav('trip', { taken: true })}`),
  money: (s = {}) => {
    const A = pick(s), ok = s.cost === 'ok', sum = A.fare + (ok ? 20000 : 0);
    if (s.step !== undefined && s.step < 4) return phone(`${head('정산')}<div class="body"><div class="panel"><h3>아직 정산할 운송이 없습니다</h3><p class="note">하차를 완료하면 정산액이 여기에 나타납니다.</p></div></div>${nav('money', s)}`);
    return phone(`${head('정산')}<div class="body"><div class="panel"><p class="note">12월 24일, 요청 ${A.id}</p><p class="fare" style="text-align:left;margin:2px 0 14px"><b style="font-size:36px">${won(sum)}</b><small>${ok ? '화주가 추가 비용을 승인했습니다' : s.cost ? '추가 비용은 승인되면 더해집니다' : '추가 비용이 없습니다'}</small></p>${sign(A, 's')}
    <dl class="list" style="margin-top:8px"><div><dt>계약 운임</dt><dd>${won(A.fare)}</dd></div>${s.cost ? `<div><dt>대기료, ${ok ? '승인됨' : '승인 전'}</dt><dd>${won(20000)}</dd></div>` : ''}<div class="sum"><dt>정산액</dt><dd>${won(sum)}</dd></div></dl></div><p class="note" style="padding:0 4px">중개 수수료는 화주가 따로 내며 이 금액에서 빼지 않습니다.</p><button class="btn wide" data-go="contract2">계약서 보기</button></div>${nav('money', s)}`);
  },
  cost: () => phone(`${head('추가 비용 올리기', 'trip')}<div class="body"><div class="panel form" style="display:block"><label>항목<select><option>대기료</option><option>수작업비</option><option>통행료</option></select></label><br><label>금액<input inputmode="numeric" value="20,000"></label><br><label>사유<input value="하차지에서 40분 대기"></label></div><p class="note" style="padding:0 4px">화주가 승인하면 정산액에 더해집니다.</p></div><div class="foot"><button class="btn go wide" data-go="costsent">화주에게 보내기</button></div>`),
  taken: () => DRIVER.home({ lost: 1042, gone: [1042] }),
  off: () => phone(`${truck(false)}<div class="body" style="justify-content:center"><div class="panel"><h3>콜 받기가 꺼져 있습니다</h3><p class="note" style="margin-bottom:14px">켜면 지금 위치와 차량에 맞는 콜을 보여 드립니다.</p><button class="btn go wide" data-go="home">콜 받기 켜기</button></div></div>${nav('home', { taken: true })}`),
  none: (s = {}) => phone(`${head('내 운송')}<div class="body"><div class="panel"><h3>진행 중인 운송이 없습니다</h3><p class="note" style="margin-bottom:14px">콜을 수락하면 여기에서 상차부터 하차까지 처리합니다.</p><button class="btn go wide" data-go="home">추천 콜 보기</button></div></div>${nav('trip', s)}`),
  me: (s = {}) => phone(`${head('내 정보')}<div class="body"><div class="panel"><h3>차량과 근무 시간</h3><dl class="list"><div><dt>차량</dt><dd>냉장 1톤</dd></div><div><dt>적재 한도</dt><dd>1,000kg</dd></div><div><dt>운행 구간</dt><dd>대전 대덕에서 부산 강서</dd></div><div><dt>근무 시간</dt><dd>10:20부터 15:10</dd></div><div><dt>선호하지 않는 도착지</dt><dd>부산</dd></div></dl></div></div>${nav('me', s)}`),
};

/* 화주 */
const ORD = {
  1042: ROUTE, 1041: { from: '용인', to: '화성', km: 55 }, 1043: { from: '광주 북구', to: '강릉', km: 420 },
};
const orders = (on, st) => `<aside><button class="btn wide" data-go="new">새 화물 등록</button>${[[1042, st[0], st[1]], [1041, '정산 완료', ''], [1043, '배차 보류', 'hold']].filter(o => on || o[0] !== 1042).map(([id, s, k]) => `<button class="ord" data-go="order${id}" ${id === on ? 'aria-current="true"' : ''}>${sign(ORD[id], 's')}<p><b>요청 ${id}</b><span class="st ${k}">${s}</span></p></button>`).join('')}</aside>`;
const SUB = { 1041: { ...ORD[1041], fromHub: '용인시농협조합공동사업법인', toHub: '화성시 농산물 산지유통센터' }, 1043: { ...ORD[1043], fromHub: '각화농산물도매시장', toHub: '강릉농협' } };
const desk = (on, st, main, right) => `<div class="desk"><header><b>이음로</b><span>화주 화면</span></header>${orders(on, st)}<main>${main}</main><aside class="right">${right}</aside></div>`;
const facts = (at, cargo = '냉장 식품 800kg', fare = 312000) => `<dl class="facts"><div><dt>상차</dt><dd>12월 24일 ${at}</dd></div><div><dt>화물</dt><dd>${cargo}</dd></div><div><dt>혼적</dt><dd>허용 안 함</dd></div><div><dt>운임</dt><dd>${won(fare)}</dd></div></dl>`;
const flow = n => `<div><h3>진행 단계</h3><ol class="steps">${['화물 등록', '기사 찾기', '계약 서명', '운송', '결제와 정산'].map((t, i) => `<li class="${i < n ? 'd' : i === n ? 'n' : ''}"><span>${t}</span></li>`).join('')}</ol></div>`;
const fareBox = `<div><h3>운임</h3><dl class="list"><div><dt>참고 운임</dt><dd>${won(312000)}</dd></div><div><dt>등록한 운임</dt><dd>${won(312000)}</dd></div></dl><p class="note">참고 운임은 시연용 기준으로 계산한 금액입니다.</p></div>`;

// 정산액 = 계약 운임 + 승인된 추가 비용, 화주 결제액 = 정산액 + 중개 수수료
const bill = (fare, extra = 0) => { const sum = fare + extra, fee = Math.round(sum * FEE); return { fare, extra, sum, fee, total: sum + fee }; };
const billBox = (b, cost) => `<div><h3>결제와 정산</h3><dl class="list"><div><dt>계약 운임</dt><dd>${won(b.fare)}</dd></div>${cost ? `<div><dt>추가 비용</dt><dd>${cost === 'ok' ? won(b.extra) : cost === 'no' ? '반려됨' : '승인 전'}</dd></div>` : ''}<div><dt>기사 정산액</dt><dd><b>${won(b.sum)}</b></dd></div><div><dt>중개 수수료<br><small>예시 ${FEE * 100}%, 요율 미정</small></dt><dd>${won(b.fee)}</dd></div><div class="sum"><dt>화주 결제액</dt><dd>${won(b.total)}</dd></div></dl></div>`;

const SHIPPER = {
  slots: () => desk(1042, ['시간 선택 필요', 'hold'], `<h2>10:00에는 가능한 기사가 없습니다</h2>${sign(ROUTE, 'l')}${facts('10:00')}
    <div class="open"><h3>다른 시각에는 가능합니다</h3><p class="note">시각을 고르기 전까지 상차 시각은 10:00으로 유지됩니다.</p><div class="slots"><div class="slot zero"><b>10:00</b><p>가능한 기사 없음</p><button class="btn sm wide" disabled>선택할 수 없음</button></div><div class="slot"><b>10:30</b><p>기사 1명</p><button class="btn sm wide" data-go="finding" data-at="10:30">10:30으로 찾기</button></div><div class="slot best"><b>11:00</b><p>기사 2명</p><button class="btn go sm wide" data-go="finding" data-at="11:00">11:00으로 찾기</button></div></div></div>
    <div class="open"><h3>10:00에 배차되지 않는 이유</h3><table class="tb"><tr><td>상차 시각까지 도착할 수 없음</td><td>2명</td></tr><tr><td>근무 시간 안에 끝낼 수 없음</td><td>1명</td></tr><tr><td>차종이 맞지 않음</td><td>1명</td></tr><tr><td>적재 한도 초과</td><td>1명</td></tr></table></div>`, flow(1) + fareBox),
  finding: (s = {}) => {
    const t = s.t ?? 43, two = s.at !== '10:30', half = !two, b = two && t >= 60, x = t < 60 ? t / 60 * 23.26 : 23.26 + Math.min(120, t - 60) / 120 * 46.51, wait = '응답 기다리는 중';
    const rows = half ? [['오세진', '빈 차, 상차지와 가까움', '4km', '40분', wait]] : [['한도윤', '빈 차, 선호 도착지', '9km', '2시간 30분', wait], ['오세진', '빈 차, 상차지와 가까움', '4km', '10분', b ? wait : `${60 - t}초 뒤 공개`]];
    return desk(1042, ['기사 찾는 중', ''], `<h2>잘 맞는 기사에게 먼저 공개했습니다</h2>${sign(ROUTE, 'l')}${facts(s.at || '11:00')}
    <div class="open"><h3>공개 순서</h3><p class="note">먼저 수락한 기사로 확정됩니다.${s.demo ? ' 시연에서는 실제보다 4배 빠르게 움직입니다.' : ''}</p><div class="lanes"><div class="now" style="left:${x}%"><span>${Math.floor(t / 60)}:${String(t % 60).padStart(2, '0')}</span></div><div class="lane on"><b>A등급 1명</b>바로 공개</div><div class="lane ${two ? b ? 'on' : '' : 'no'}"><b>B등급 ${two ? '1명' : '없음'}</b>${two ? '1분 뒤 공개' : '건너뜀'}</div><div class="lane no"><b>C등급 없음</b>건너뜀</div></div></div>
    <div class="open"><h3>조건에 맞는 기사 ${rows.length}명</h3><table class="tb"><tr><th>기사</th><th>추천 이유</th><th>상차지까지</th><th>운송 후 여유</th><th>상태</th></tr>${rows.map(r => `<tr><td><b>${r[0]}</b></td>${r.slice(1).map(v => `<td>${v}</td>`).join('')}</tr>`).join('')}</table></div>`, flow(1) + fareBox);
  },
  hold: (s = {}) => desk(1043, s.st || ['시간 선택 필요', 'hold'], `<h2>이 구간을 운행하는 기사가 없어 배차를 보류했습니다</h2>${sign(SUB[1043], 'l')}${facts('13:00', '일반 700kg', 500000)}
    <div class="open"><h3>확인한 시각</h3><table class="tb"><tr><th>상차 시각</th><th>가능한 기사</th><th>이유</th></tr>${['13:00', '13:30', '14:00'].map(h => `<tr><td><b>${h}</b></td><td>없음</td><td>운행 구간이 맞지 않음</td></tr>`).join('')}</table></div>`, flow(1)),
  done: (s = {}) => desk(1041, s.st || ['시간 선택 필요', 'hold'], `<h2>결제와 정산을 마쳤습니다</h2>${sign(SUB[1041], 'l')}${facts('09:00', '일반 2,000kg', 110000)}`, flow(5) + billBox(bill(110000))),
  contract: (s = {}) => { const at = s.at || '11:00', who = '오세진', done = at === '10:30' ? '14:30' : '15:00'; return desk(1042, [s.signed ? '서명 완료' : '서명 필요', ''], `<h2>먼저 수락한 ${who} 기사로 배차가 확정되었습니다</h2>${sign(ROUTE, 'l')}${facts(at)}
    <div class="open"><h3>배차된 기사</h3><table class="tb"><tr><th>기사</th><th>차량</th><th>차량번호</th><th>연락처</th><th>하차 예정</th></tr><tr><td><b>${who}</b></td><td>냉장 1톤</td><td>부산 80바 0000</td><td>010-0000-0000</td><td>${done}</td></tr></table></div>
    <p class="ok">두 사람이 모두 서명해야 기사가 상차를 완료할 수 있습니다.</p>`, flow(2) + `<div><h3>계약서</h3><article class="paper" style="border-left:1px solid var(--road-line);border-right:1px solid var(--road-line);border-bottom:1px solid var(--road-line)"><header><h2 style="font-size:19px">화물 운송 계약서</h2><p>시연용 문서<br>1버전</p></header><dl class="list"><div><dt>상차</dt><dd>12월 24일 ${at}</dd></div><div><dt>화물</dt><dd>냉장 식품 800kg</dd></div><div class="sum"><dt>계약 운임</dt><dd>${won(312000)}</dd></div></dl><div class="seals"><div class="seal ${s.signed ? 'on' : ''}"><span>화주</span>${s.signed ? stamp('10:12') : '<b>서명 필요</b>'}</div><div class="seal"><span>기사</span><b>서명 필요</b></div></div></article>
    <button class="btn go wide" style="margin-top:12px" data-go="${s.signed ? 'settle' : 'signed'}">${s.signed ? '운송 완료 화면 보기' : '계약서에 서명하기'}</button></div>`); },
  settle: (s = {}) => { const b = bill(312000, s.cost === 'ok' ? 20000 : 0); return desk(1042, [s.cost ? '결제 필요' : '승인 필요', ''], `<h2>${s.cost === 'ok' ? '추가 비용을 승인했습니다' : s.cost === 'no' ? '추가 비용을 반려했습니다' : '승인할 추가 비용이 1건 있습니다'}</h2>${sign(ROUTE, 'l')}${facts(s.at || '11:00')}
    <div class="open"><h3>기사가 올린 추가 비용</h3><table class="tb"><tr><th>항목</th><th>사유</th><th>금액</th><th></th></tr><tr><td><b>대기료</b></td><td>하차지에서 40분 대기</td><td><b>${won(20000)}</b></td><td style="text-align:right">${s.cost === 'ok' ? '<span class="st">승인됨</span>' : s.cost === 'no' ? '<span class="st hold">반려됨</span>' : '<button class="btn sm" data-go="no">반려하기</button> <button class="btn go sm" data-go="ok">승인하기</button>'}</td></tr></table></div>`,
    flow(4) + billBox(b, s.cost || 'wait') + (s.cost ? '<button class="btn go wide" data-go="pay">결제하러 가기</button>' : '<p class="note">추가 비용을 승인하거나 반려하면 결제할 수 있습니다.</p>')); },
  pay: (s = {}) => {
    const cost = s.cost || 'ok', b = bill(312000, cost === 'ok' ? 20000 : 0), tries = s.tries || [], ok = tries.at(-1) === 'ok', fail = tries.at(-1) === 'bad';
    return desk(1042, ok ? ['정산 완료', ''] : fail ? ['결제 실패', 'hold'] : ['결제 필요', ''], `<h2>${ok ? '결제와 정산을 마쳤습니다' : fail ? '결제가 승인되지 않았습니다' : `${won(b.total)}을 결제해 주세요`}</h2>${sign(ROUTE, 'l')}${facts(s.at || '11:00')}
    ${ok ? `<div class="open"><h3>결제한 금액은 이렇게 나뉩니다</h3><div class="split"><i style="flex:${b.sum}"></i><i class="fee" style="flex:${b.fee}"></i></div><div class="parts"><p><b>${won(b.sum)}</b>오세진 기사에게 정산</p><p><b>${won(b.fee)}</b>이음로 중개 수수료</p></div></div>`
      : `<div class="open">${fail ? '<p class="warn">카드사에서 승인을 거절했습니다. 돈은 빠져나가지 않았습니다. 다른 카드를 골라 다시 결제해 주세요.</p>' : ''}<h3>결제 수단</h3><p class="note">시연용 모의 결제입니다. 실제 돈은 오가지 않습니다.</p><div class="cards">${[['ok', '승인되는 시험 카드', '결제가 바로 승인됩니다'], ['bad', '거절되는 시험 카드', '결제 실패 화면을 확인할 때 씁니다']].map(([v, n, d]) => `<label><input type="radio" name="card${tries.length}" value="${v}" ${v === 'ok' ? 'checked' : ''}><span><b>${n}</b>${d}</span></label>`).join('')}</div><button class="btn go wide" data-go="charge">${won(b.total)} ${fail ? '다시 결제하기' : '결제하기'}</button></div>`}
    ${tries.length ? `<div class="open"><h3>결제 기록</h3><table class="tb"><tr><th>시각</th><th>결과</th><th>금액</th><th>모의 거래 번호</th></tr>${tries.map((r, i) => `<tr><td>15:${42 + i}</td><td><span class="st ${r === 'ok' ? '' : 'hold'}">${r === 'ok' ? '승인' : '승인 거절'}</span></td><td>${won(b.total)}</td><td>MOCK-1042-${i + 1}</td></tr>`).join('')}</table></div>` : ''}`, flow(ok ? 5 : 4) + billBox(b, cost)); },
  new: () => desk(0, ['배차 전', ''], `<h2>새 화물 등록</h2><form class="form" onsubmit="return false"><label>상차지<input value="오정농수산물도매시장"></label><label>하차지<input value="강동농협 APC"></label><label>희망 상차 시각<input value="12월 24일 10:00"></label><label>늦어도 이때까지<input value="12월 24일 11:00"></label><label>차종<select><option>냉장</option><option>일반</option></select></label><label>중량(kg)<input inputmode="numeric" data-kg value="800"></label><label>화물 종류<input value="식품"></label><label>운임(원)<input inputmode="numeric" data-fare value="312,000"><small>참고 운임 312,000원</small></label>
    <label class="chk full"><input type="checkbox"><span>다른 화물과 함께 실어도 됩니다<small>선택하지 않으면 혼적하지 않습니다.</small></span></label><button class="btn go full" type="button" data-go="slots">등록하고 기사 찾기</button></form>`,
    `<div><h3>기사에게 이렇게 보입니다</h3><div style="background:var(--road);margin:0 -20px;padding:12px 8px" data-preview>${callCard({ ...CALLS[1042], start: 600, why: '' }, { buttons: false, rec: false })}</div><p class="note" style="margin-top:12px">적재 한도와 근무 시간은 기사마다 달라 예시로 표시합니다.</p></div>`),
};
