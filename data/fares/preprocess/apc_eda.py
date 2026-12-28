"""APC market fare preprocessing & EDA. No API calls or training. Python 3.10+."""
from __future__ import annotations
import argparse, json, sqlite3, os, sys, tempfile, time
from pathlib import Path
from contextlib import closing
from datetime import datetime, timezone, timedelta
import pandas as pd
import numpy as np

HOME=Path(__file__).resolve().parent
DESK=Path.home()/'Desktop'
KST=timezone(timedelta(hours=9))
CLASSES={'1톤':1,'1.4톤':1,'2.5톤':2,'3.5톤':2,'5톤':2,'11톤':4,'14톤':4,'18톤':4,'22톤':5,'25톤':5}
SUPPLEMENT={'1톤미만':1,'5톤축':4,'5톤플러스':2}
REASONS={'1톤미만':'1종 대리값(경차 6종 미수집)','5톤축':'3축 가정','5톤플러스':'기본 5톤 가정'}
CLASSES.update(SUPPLEMENT)
RID='노선ID'
BID='왕복그룹ID'
W='평균운임원'
X='직선거리km'
R='도로거리km'
T='예상소요시간분'
F='통행료원'
C='추정통행차종'
V='차량조합'
Y=['최소운임원',W,'최대운임원']
KEY=['기준월',RID,'톤수','차종']
LABELS=['0–30','30–50','50–100','100–150','150–200','200–250','250–300','300–400','400+']
EDGES=[0,30,50,100,150,200,250,300,400,np.inf]
def stamp():
    return datetime.now(KST).isoformat(timespec='seconds')
def check(condition,msg):
    if not condition: raise ValueError(msg)
def snapshot(p):
    if not p.is_file():raise FileNotFoundError(p)
    db=sqlite3.connect(p.resolve().as_uri()+'?mode=ro',uri=True,timeout=10)
    try:
        db.execute("pragma query_only=on")
        db.execute("begin")
        check(db.execute('pragma quick_check').fetchone()==('ok',),'DB 무결성 오류')
        return db
    except Exception:
        db.close()
        raise

def read_inputs(a,meta):
    cols=['출발센터ID','출발센터명','출발도로명주소','출발위도','출발경도',
          '도착센터ID','도착센터명','도착도로명주소','도착위도','도착경도','톤수','차종','기준월',*Y,'조회시각UTC']
    if a.csv:
        meta.update(source='병합 CSV',fare_snapshot=stamp())
        metrics=[R,T,F,'경로제공사','경로조회시각KST','상태']
        wide=[f'{c}종_{k}' for c in range(1,6) for k in metrics]
        raw=pd.read_csv(a.csv,encoding='utf-8-sig',low_memory=False,usecols=cols+wide)
        raw=raw.loc[raw['기준월']==a.month].copy()
        f=raw[cols].copy()
        raw[RID]=raw['출발센터ID'].str.strip()+'>'+raw['도착센터ID'].str.strip()
        uniq=raw[[RID]+wide].drop_duplicates()
        check(not uniq[RID].duplicated().any(),'같은 방향의 경로 값이 서로 다릅니다.')
        parts=[]
        for c in range(1,6):
            t=uniq[[RID]+[f'{c}종_{k}' for k in metrics]].copy()
            t.columns=[RID]+metrics
            t[C]=c
            parts.append(t)
        roads=pd.concat(parts,ignore_index=True)
        roads[C]=roads[C].astype('Int64')
        meta['road_keys']=len(roads)
        meta['last_fare']=str(f['조회시각UTC'].max())
        del raw
    else:
        with closing(snapshot(a.fares)) as db:
            meta.update(source='SQLite',fare_snapshot=stamp())
            f=pd.read_sql_query("""SELECT o.code,o.name,o.address,b.lat,b.lon,d.code,d.name,d.address,e.lat,e.lon,
                m.tonnage,m.vehicle,m.month,m.min_won,m.avg_won,m.max_won,q.fetched_at
                FROM rates m LEFT JOIN routes r USING(pair_index)
                LEFT JOIN localities o ON o.code=r.origin LEFT JOIN localities d ON d.code=r.destination
                LEFT JOIN centers b ON b.code=r.origin LEFT JOIN centers e ON e.code=r.destination
                LEFT JOIN quotes q USING(pair_index,tonnage,vehicle)
                WHERE m.month=? ORDER BY m.pair_index,m.tonnage,m.vehicle""",db,params=(a.month,))
            f.columns=cols
            meta['no_data'],meta['mismatch']=map(int,db.execute("""SELECT count(*),count(case when message like '%범위 불일치%' then 1 end)
                FROM quotes WHERE status='no_data'""").fetchone())
            meta['skips']=db.execute('select count(*) from route_issues').fetchone()[0]
            meta['last_fare']=str(f['조회시각UTC'].max())
        with closing(snapshot(a.routes)) as db:
            meta['road_snapshot']=stamp()
            roads=pd.read_sql_query('SELECT id,c,km,mins,toll,provider,stamp,status FROM results',db)
            roads.columns=[RID,C,R,T,F,'경로제공사','경로조회시각KST','상태']
            roads[C]=pd.to_numeric(roads[C],errors='raise').astype('Int64')
            check(not roads.duplicated([RID,C]).any(),'중복 경로 키')
            meta['road_keys']=len(roads)
    check(len(f)>0,'기준월 운임이 없습니다.')
    f=f.reset_index(drop=True)
    meta['month']=a.month
    meta['raw']=len(f)
    for col in ['출발센터ID','도착센터ID','톤수','차종']:
        f[col]=f[col].fillna('').astype(str).str.strip()
    o,d=f['출발센터ID'],f['도착센터ID']
    f[RID]=o+'>'+d
    f[BID]=o.where(o<d,d)+'-'+d.where(o<d,o)
    f['보완매핑']=f['톤수'].isin(SUPPLEMENT).astype('int8')
    f['통행차종근거']=f['톤수'].map(REASONS).fillna('기본 톤수 추정')
    if roads is not None:
        f[C]=f['톤수'].map(CLASSES).astype('Int64')
        n=len(f)
        active=roads[roads[RID].isin(f[RID])&roads['상태'].eq('ok')&roads[C].between(1,5)]
        meta['all5']=int(active.groupby(RID)[C].nunique().eq(5).sum())
        meta['ok_keys']=len(active)
        meta['route_directions']=active[RID].nunique()
        meta['last_route']=str(active['경로조회시각KST'].max()) if len(active) else ''
        f=f.merge(roads,how='left',on=[RID,C],validate='many_to_one')
        check(len(f)==n,'병합행 불일치')
    else:
        f[C]=pd.to_numeric(f[C],errors='coerce').where(lambda x:x.isin([1,2,3,4,5])).astype('Int64')
    return f,roads

def clean(f,meta):
    for k in [*Y,R,T,F,'출발위도','출발경도','도착위도','도착경도']:
        f[k]=pd.to_numeric(f[k],errors='coerce').astype('float64').replace([np.inf,-np.inf],np.nan)
    coords=pd.Series(True,index=f.index)
    for side in ['출발','도착']:
        coords &= f[side+'위도'].between(32,40)&f[side+'경도'].between(124,132)
        parts=f[side+'도로명주소'].fillna('').str.split()
        f[side+'시도']=parts.str[0]
        f[side+'시군구']=parts.str[:2].str.join(' ').where(parts.str.len()>=2)
    lat1,lon1,lat2,lon2=[np.radians(f[k]) for k in ['출발위도','출발경도','도착위도','도착경도']]
    a=np.sin((lat1-lat2)/2)**2+np.cos(lat1)*np.cos(lat2)*np.sin((lon1-lon2)/2)**2
    f[X]=(12742*np.arcsin(np.sqrt(a.clip(0,1)))).round(3)
    ids=f[['출발센터ID','도착센터ID','차종','톤수']].ne('').all(axis=1)&f['출발센터ID'].ne(f['도착센터ID'])
    fares=(f[Y].gt(0)&f[Y].mod(1).eq(0)).all(axis=1)&f[Y[0]].le(f[W])&f[W].le(f[Y[2]])
    f['제외사유']=np.select([~ids,~fares,~coords|~f[X].gt(0)],['식별자','운임범위','좌표'],'')
    good=f[f['제외사유']=='']
    dup=good[good.duplicated(KEY,keep=False)]
    if len(dup):
        conflict=dup.groupby(KEY)[Y+['출발위도','출발경도','도착위도','도착경도']].transform('nunique').gt(1).any(axis=1)
        f.loc[dup.index[conflict],'제외사유']='충돌중복'
        f.loc[dup.index[~conflict&dup.duplicated(KEY)],'제외사유']='동일중복'
    rejected=f[f['제외사유']!=''].copy()
    f=f[f['제외사유']==''].drop(columns='제외사유').copy()
    check(len(f)>0 and not f.duplicated(KEY).any(),'유효한 고유 운임이 없습니다.')
    f[Y]=f[Y].astype('int64')
    f[V]=f['톤수']+' '+f['차종']
    f['명목톤수']=pd.to_numeric(f['톤수'].str.extract(r'^(\d+(?:\.\d+)?)톤',expand=False),errors='coerce').mask(f['톤수'].str.contains('미만'))
    for name,col,pat in [('냉장','차종','냉장'),('냉동','차종','냉동'),('리프트','차종','리프트'),('축차표기','톤수','축'),('플러스표기','톤수','플러스')]:
        f[name]=f[col].str.contains(pat,regex=False).astype('int8')
    for k in ['위도','경도']:
        f[k+'차이']=(f['도착'+k]-f['출발'+k]).round(8)
    for k in ['시도','시군구']:
        f['동일'+k]=f['출발'+k].eq(f['도착'+k]).astype('Int8').where(f[['출발'+k,'도착'+k]].notna().all(axis=1))
    f['직선구간']=pd.cut(f[X],EDGES,right=False,labels=LABELS)
    f['상태']=f['상태'].fillna('pending')
    ok=f['상태'].eq('ok')
    valid=f[R].gt(0)&f[T].gt(0)&f[F].ge(0)&f[F].mod(1).eq(0)
    suspect=(f[R]+.3 < f[X]*.98)|(f[R]*60/f[T].where(f[T]>0)>140)
    f['경로판정']=np.select([f[C].isna(),f['상태'].eq('pending'),~ok,~valid,suspect],
                      ['차종미확정','수집대기','조회실패','값오류','경로검토'],'사용가능')
    review=f[f['경로판정'].isin(['조회실패','값오류','경로검토'])][KEY+[X,C,R,T,F,'상태','경로판정']].copy()
    eligible=f['경로판정']=='사용가능'
    f.loc[~eligible,[R,T,F]]=np.nan
    f['우회율']=(f[R]/f[X]).round(4)
    f['평균속도kmh']=(60*f[R]/f[T]).round(3)
    f['통행료원km']=(f[F]/f[R]).round(3)
    f['도로구간']=pd.cut(f[R],EDGES,right=False,labels=LABELS)
    f[F]=f[F].astype('Int64')
    f['출처']='카고링크 시장운임 예상값'
    meta.update(valid=len(f),excluded=len(rejected),directions=f[RID].nunique(),pairs=f[BID].nunique(),
                sites=len(set(f['출발센터ID'])|set(f['도착센터ID'])),combos=f[V].nunique(),
                road_rows=int(eligible.sum()),matched=f.loc[eligible,RID].nunique(),zero=int(f[F].eq(0).sum()),
                states={k:int(v) for k,v in f['경로판정'].value_counts().items()})
    return f,rejected,review

def summarize(f,groups):
    return f.groupby(groups,observed=True,dropna=False).agg(
        운임행=(W,'size'),방향수=(RID,'nunique'),평균원=(W,'mean'),중앙값원=(W,'median'),
        하위10원=(W,lambda s:s.quantile(.1)),상위90원=(W,lambda s:s.quantile(.9)),
        직선거리중앙km=(X,'median'),도로연결행=(R,'count')).reset_index().round(2)

def analyse(f,meta):
    road=f[f['경로판정']=='사용가능'].copy()
    # Pair observations by month AND direction, before aggregating differences.
    one=f[f['톤수']=='1톤'].pivot(index=['기준월',RID],columns='차종',values=W)
    premiums=[]
    if '카고' in one:
        for kind in ['냉장탑','냉동탑','윙바디','탑','리프트']:
            if kind not in one:continue
            p=one[['카고',kind]].dropna()
            if not len(p):continue
            delta=p[kind]-p['카고']
            premiums.append([kind,len(p),delta.mean(),delta.median(),(delta/p['카고']*100).median(),
                             (delta>0).mean()*100,delta.quantile(.1),delta.quantile(.9)])
    prem=pd.DataFrame(premiums,columns=['차종','비교방향수','평균차액원','중앙차액원','중앙차이율pct','상승비율pct','차액P10','차액P90']).round(2)
    left=f[f['출발센터ID']<f['도착센터ID']]
    right=f[f['출발센터ID']>f['도착센터ID']]
    pairkeys=['기준월',BID,V]
    rev=left[pairkeys+[W]].merge(right[pairkeys+[W]],on=pairkeys,suffixes=('A','B'),validate='one_to_one')
    rev['절대차액원']=(rev[W+'A']-rev[W+'B']).abs()
    rev['상대격차pct']=rev['절대차액원']*200/(rev[W+'A']+rev[W+'B'])
    direction=rev.groupby(V).agg(비교쌍=(BID,'size'),중앙차액원=('절대차액원','median'),
                      중앙격차pct=('상대격차pct','median'),격차P90=('상대격차pct',lambda s:s.quantile(.9))).reset_index().round(2)
    meta.update(compared=len(rev),gap=round(float(rev['상대격차pct'].median()),2) if len(rev) else None,
                gap_won=int(rev['절대차액원'].median()) if len(rev) else None)
    # Diagnostic flags only. Never use price-derived quantities as predictors.
    g=f.groupby([V,'직선구간'],observed=True)[W]
    q1=g.transform('quantile',q=.25)
    q3=g.transform('quantile',q=.75)
    iqr=q3-q1
    flagged=(g.transform('size')>=30)&(iqr>0)&((f[W]<q1-1.5*iqr)|(f[W]>q3+1.5*iqr))
    outliers=f.loc[flagged,KEY+['출발센터명','도착센터명',X,'직선구간',R,*Y]].copy()
    outliers['구간Q1']=q1[flagged];outliers['구간Q3']=q3[flagged]
    meta['flags']=len(outliers)
    cor=[]
    for name,p in road.groupby(V):
        if len(p)<30:continue
        vals=[p[k].corr(p[W]) if p[k].nunique()>1 and p[W].nunique()>1 else None for k in [X,R,T,F]]
        cor.append([name,len(p),*vals])
    corr=pd.DataFrame(cor,columns=[V,'동일표본수','직선거리','도로거리','소요시간','통행료']).round(4)
    regions=summarize(f,['출발시도'])
    regions['경로연결률pct']=(100*regions['도로연결행']/regions['운임행']).round(2)
    region1=summarize(f[f[V]=='1톤 카고'],['출발시도','도착시도','직선구간'])
    checks=f.groupby('톤수',observed=True).agg(전체행=(W,'size'),경로연결=(R,'count'),방향수=(RID,'nunique')).reset_index()
    checks[C]=checks['톤수'].map(CLASSES).astype('Int64')
    checks['연결률pct']=(100*checks['경로연결']/checks['전체행']).round(2)
    returns={'vehicle':summarize(f,[V]),'straight':summarize(f,[V,'직선구간']),
             'road':summarize(road,[V,'도로구간']),'premiums':prem,'roundtrip':direction,
             'origin':regions,'region_1t':region1,'correlations':corr,'coverage':checks,'outliers':outliers}
    return returns
from html import escape
def profile(f,meta):
    p=f[f['톤수']=='1톤'].pivot(index=RID,columns='차종',values=W)
    if {'냉장탑','냉동탑'}<=set(p.columns):
        x=p[['냉장탑','냉동탑']].dropna()
        meta['cold_pairs']=len(x)
        meta['cold_equal']=int(x['냉장탑'].eq(x['냉동탑']).sum())
    u=f[f['경로판정']=='사용가능'].drop_duplicates([RID,C])
    meta['matched_keys']=len(u)
    return u.groupby(C).agg(노선수=(RID,'size'),거리중앙km=(R,'median'),소요중앙분=(T,'median'),
        통행료중앙원=(F,'median'),무료경로=(F,lambda x:(x==0).sum()),우회율중앙=('우회율','median'),
        속도중앙kmh=('평균속도kmh','median')).reset_index().round(3)

def report(meta,tables,out):
    m=meta
    fmt=lambda v:f'{v:,}' if v is not None else '—'
    percent=lambda n:f'{n/m["valid"]*100:.1f}%'
    def bar(label,n,total,detail,color='teal'):
        return f'<div class="bar"><span>{escape(str(label))}</span><div><i class="{color}" style="width:{n/max(1,total)*100:.3f}%"></i></div><b>{detail}</b></div>'
    checks=''.join(bar(k,v,m['valid'],fmt(v)+'행 · '+percent(v),'teal' if k=='사용가능' else 'grey' if k=='수집대기' else 'gold') for k,v in m['states'].items())
    premium=''.join(bar(k,abs(delta),max(1,tables['premiums']['중앙차액원'].abs().max()),f'{delta:+,.0f}원 · {rate:+.1f}%','teal' if delta>=0 else 'gold') for k,_,_,delta,rate,*_ in tables['premiums'].itertuples(index=False,name=None))
    combo=tables['vehicle'].copy()
    combo=combo.merge(tables['roundtrip'],how='left').merge(tables['correlations'],how='left')
    combo=combo.sort_values('중앙값원',ascending=False)
    def table(df):
        return '<div class="scroll">'+df.to_html(index=False,border=0,na_rep='—',justify='right',escape=True,
              formatters={k:lambda v: f'{v:,.0f}' for k in df if k.endswith(('원','행','수','쌍')) and pd.api.types.is_numeric_dtype(df[k])})+'</div>'
    charts={}
    for code in ('straight','road'):
        charts[code]={}
        for name,g in tables[code].groupby(V):
            charts[code][name]=[[str(bin_),int(n),float(med),float(p10),float(p90)] for bin_,n,med,p10,p90 in
                               g.iloc[:,[1,2,5,6,7]].itertuples(index=False,name=None)]
    data=json.dumps(charts,ensure_ascii=False,allow_nan=False).replace('<',r'\u003c')
    p=m.get('cold_pairs',0)
    cold=(f"냉장탑과 냉동탑을 비교할 수 있는 {p:,}개 방향 중 {m['cold_equal']:,}개({m['cold_equal']/p:.1%})는 두 평균운임이 같았습니다." if p else '')
    cor=tables['correlations']
    dif=cor['도로거리']-cor['직선거리'] if len(cor) else pd.Series(dtype=float)
    cor_text=(f'같은 방향 표본에서 비교한 {dif.notna().sum()}개 차량 조합 중 {(dif>0).sum()}개는 도로거리와 운임의 상관계수가 직선거리보다 높았습니다. ' if len(dif) else '아직 비교할 수 있는 경로가 부족합니다. ')
    txt=Path(__file__).with_name('report_template.html').read_text(encoding='utf-8-sig')
    args={'MONTH':m['month'],'TIME':m['fare_snapshot'][:19].replace('T',' '),'TOTAL':fmt(m['valid']),'RAW':fmt(m['raw']),
          'SITES':fmt(m['sites']),'DIRECTIONS':fmt(m['directions']),'PAIRS':fmt(m['pairs']),'COMBOS':fmt(m['combos']),
          'MATCHED':fmt(m['matched']),'ROWS':fmt(m['road_rows']),'PCT':percent(m['road_rows']),
          'ZERO':fmt(m['zero']),'KEYS':fmt(m['matched_keys']),'CHECKS':checks,'PREM':premium,'COLD':cold,
          'REVERSE':fmt(m['compared']),'GAP':fmt(m['gap']),'WON':fmt(m['gap_won']),'EXCLUDE':fmt(m['excluded']),
          'FLAG':fmt(m['flags']),'NO_DATA':fmt(m.get('no_data')),'MISMATCH':fmt(m.get('mismatch')),
          'CARDS':table(combo[[V,'운임행','중앙값원','하위10원','상위90원','도로연결행','중앙차액원']].rename(columns={'중앙차액원':'왕복차이중앙원'})),
          'REGIONS':table(tables['origin'][['출발시도','방향수','운임행','직선거리중앙km','중앙값원','경로연결률pct']]),
          'CARCOR':table(cor),'ANALYSIS':cor_text,'DATA':data,'SUPP':table(tables['mapping_summary']),'SUPNUM':fmt(m['supplement_ok']),'SOURCE':m['source'],'ROADTABLE':table(tables['class_profile'])}
    for k,v in args.items():txt=txt.replace('@@'+k+'@@',str(v))
    (out/'report.html').write_text(txt,encoding='utf-8')

def run(a,out):
    meta={}
    print('운임과 경로를 읽고 있습니다.',flush=True)
    original,roads=read_inputs(a,meta)
    f,rejected,review=clean(original,meta)
    del original
    print(f"유효 운임 {len(f):,}행을 분석합니다.",flush=True)
    tabs=analyse(f,meta)
    tabs['class_profile']=profile(f,meta)
    supp=f[f['보완매핑']==1]
    meta['supplement']=len(supp)
    meta['supplement_ok']=int(supp['경로판정'].eq('사용가능').sum())
    meta['nominal_missing']=int(f['명목톤수'].isna().sum())
    audit=supp[KEY+[C,'통행차종근거','경로판정',R,T,F]].copy()
    metrics=[R,T,F]
    for c in range(1,6):
        alt=roads[roads[C].eq(c)&roads['상태'].eq('ok')][[RID,*metrics]]
        audit=audit.merge(alt.rename(columns={k:f'{c}종_{k}' for k in metrics}),on=RID,how='left',validate='many_to_one')
    tabs['mapping_audit']=audit
    tabs['mapping_summary']=supp.groupby(['톤수',C,'통행차종근거']).agg(행수=(W,'size'),연결행=(R,'count'),방향수=(RID,'nunique'),중앙거리km=(R,'median'),중앙시간분=(T,'median'),중앙통행료원=(F,'median')).reset_index().round(3)
    tabs['rejected']=rejected
    tabs['road_review']=review
    tabs['centers']=pd.concat([f[[side+k for k in ('센터ID','센터명','도로명주소','위도','경도')]].rename(columns=lambda x:x[2:])
                             for side in ['출발','도착']]).drop_duplicates().sort_values('센터ID')
    check(not tabs['centers']['센터ID'].duplicated().any(),'거점 ID별 주소나 좌표가 다릅니다.')
    road=f[f['경로판정']=='사용가능'].copy()
    check(len(road)+sum(v for k,v in meta['states'].items() if k!='사용가능')==meta['valid'],'경로 건수 오류')
    check(len(f)+len(rejected)==meta['raw'],'운임 건수 오류')
    base=['출발위도','출발경도','도착위도','도착경도','출발시도','도착시도','출발시군구','도착시군구',
          '위도차이','경도차이','동일시도','동일시군구','톤수','차종','명목톤수','냉장','냉동','리프트','축차표기','플러스표기',X]
    extended=base+[C,R,T,F,'우회율','평균속도kmh','통행료원km']
    info={'targets':Y,'base_features':base,'road_features':extended,'validation_groups':[BID,'출발시군구','도착시군구'],
          'note':'세 운임은 예측 대상이며 어떤 모델에서도 입력에서 모두 제외. 경로 추가 효과는 road_ready.csv 안에서 같은 분할로 비교.'}
    info['sensitivity_features']=[v for v in extended if v not in [C,F,'통행료원km']]
    info['audit_only']=['보완매핑','통행차종근거']
    info['mapping']=CLASSES
    (out/'features.json').write_text(json.dumps(info,ensure_ascii=False,indent=2),encoding='utf-8')
    (out/'summary.json').write_text(json.dumps(meta,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8')
    (out/'tables').mkdir()
    for k,v in tabs.items():
        v.to_csv(out/'tables'/(k+'.csv'),index=False,encoding='utf-8-sig')
    cols=[*KEY,BID,'출발센터ID','도착센터ID',V,*[k for k in extended if k not in KEY],'직선구간','도로구간',
          '경로판정','경로제공사','경로조회시각KST','조회시각UTC',*Y,'출처','보완매핑','통행차종근거']
    for k,df in [('fares_clean',f),('road_ready',road)]:
        df[cols].to_csv(out/(k+'.csv'),index=False,encoding='utf-8-sig',chunksize=10000)
    report(meta,tabs,out)
    print(json.dumps(meta,ensure_ascii=False,indent=2))

def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--fares',type=Path,default=Path(os.getenv('APC77_DB',DESK/'APC77/apc77_202611.sqlite3')))
    cli.add_argument('--routes',type=Path,default=DESK/'route_today/route_cache.sqlite3')
    cli.add_argument('--csv',type=Path,help='Optional merged apc_training_data.csv instead of the two databases')
    cli.add_argument('--month',default='2026-11',choices=['2026-11'])
    cli.add_argument('--out',type=Path,default=HOME/'results')
    a=cli.parse_args()
    if a.csv is None and '--fares' not in sys.argv and '--routes' not in sys.argv:
        a.csv=HOME/'input/apc_training_data.csv'
    a.out=a.out.resolve()
    a.out.mkdir(parents=True,exist_ok=True)
    # Publish a new directory only after all checks, tables and HTML have succeeded.
    with tempfile.TemporaryDirectory(dir=a.out) as tmp:
        stage=Path(tmp)/'analysis'
        stage.mkdir()
        run(a,stage)
        dst=a.out/datetime.now(KST).strftime('%Y%m%d_%H%M%S_%f')
        stage.rename(dst)
    print('결과 폴더',dst,flush=True)
    if os.name=='nt' and os.getenv('APC_OPEN_REPORT')=='1':
        os.startfile(str(dst/'report.html'))
if __name__=='__main__':main()
