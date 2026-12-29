"""Live APC77 -> Kakao directions. Python 3.10+, Windows, standard library."""
import math
import argparse, csv, getpass, http.client, json, os, sqlite3, sys, time
from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlencode

ROOT = Path(__file__).resolve().parent
KST = timezone(timedelta(hours=9))
DB = ROOT / "route_cache.sqlite3"
CLASS = {"1톤":1,"1.4톤":1,"2.5톤":2,"3.5톤":2,"5톤":2,
         "11톤":4,"14톤":4,"18톤":4,"22톤":5,"25톤":5}
COLUMNS = ["도로거리km","예상소요시간분","통행료원","경로제공사","경로조회시각KST","상태"]
def now():
    return datetime.now(KST)
def day():
    return now().date().isoformat()

@contextmanager
def locked():
    import msvcrt
    with (ROOT/"collector.lock").open("a+b") as f:
        if not f.tell():
            f.write(b"1")
            f.flush()
        f.seek(0)
        try:
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            raise ValueError("이미 실행 중입니다. 같은 폴더에서 한 번만 실행하세요.")
        yield

HEADERS = (
    "출발센터ID", "출발센터명", "출발도로명주소", "출발사이트주소",
    "도착센터ID", "도착센터명", "도착도로명주소", "도착사이트주소",
    "톤수", "차종", "기준월", "최소운임원", "평균운임원", "최대운임원",
    "조회시각UTC", "출처", "출발위도", "출발경도", "출발주요품목명",
    "도착위도", "도착경도", "도착주요품목명", "직선거리km", "노선ID", "왕복그룹ID", "제주내륙간", "도로거리km",
)

def straight_km(lat1, lon1, lat2, lon2):
    if not all((lat1, lon1, lat2, lon2)):
        return ""
    x, y, u, v = map(lambda s: math.radians(float(s)), (lat1, lon1, lat2, lon2))
    h = math.sin((x-u)/2)**2 + math.cos(x)*math.cos(u)*math.sin((y-v)/2)**2
    return round(12742.0 * math.asin(min(1, math.sqrt(h))), 3)


def is_crossing(a, b):
    return a.startswith("JE") != b.startswith("JE")


def route_fields(a, b):
    return (f"{a}>{b}", "-".join(sorted([a, b])), int(is_crossing(a, b)))


def init(db):
    db.executescript("""
    CREATE TABLE IF NOT EXISTS calls(d TEXT,p TEXT,n INTEGER,PRIMARY KEY(d,p));
    CREATE TABLE IF NOT EXISTS results(id TEXT,c INTEGER,km REAL,mins REAL,toll INTEGER,
        provider TEXT,stamp TEXT,status TEXT,PRIMARY KEY(id,c));
    CREATE TABLE IF NOT EXISTS stops(d TEXT,p TEXT,PRIMARY KEY(d,p));
    CREATE TABLE IF NOT EXISTS meta(digest TEXT);
    """)
def used(db,d):
    return dict(db.execute("SELECT p,n FROM calls WHERE d=?",(d,)))
def cache(db):
    return {(k,c):r for k,c,*r in db.execute("SELECT * FROM results")}
@contextmanager
def output(name):
    dst=ROOT/name
    tmp=dst.with_suffix(".tmp")
    with tmp.open("w",encoding="utf-8-sig",newline="") as f:
        yield csv.writer(f)
    os.replace(tmp,dst)

FARES = """
                SELECT o.code,o.name,o.address,r.origin_site,d.code,d.name,d.address,r.destination_site,
                       m.tonnage,m.vehicle,m.month,m.min_won,m.avg_won,m.max_won,q.fetched_at,
                       a.lat,a.lon,a.products,b.lat,b.lon,b.products
                FROM rates AS m JOIN routes AS r USING(pair_index)
                JOIN quotes AS q ON q.pair_index=m.pair_index AND q.tonnage=m.tonnage AND q.vehicle=m.vehicle
                JOIN localities AS o ON o.code=r.origin JOIN localities AS d ON d.code=r.destination
                JOIN centers AS a ON a.code=o.code JOIN centers AS b ON b.code=d.code
                WHERE m.month=?
                ORDER BY m.pair_index,m.tonnage,m.vehicle,m.month
            """

MONTH="2026-11"
SCOPE="99840766e9055332feedcd238d4793d429ebc99a6bb406b5c171f7b91ef49710"
SOURCE_NAME="apc77_202611.sqlite3"

def source_path():
    if os.getenv("APC77_DB"):
        return Path(os.environ["APC77_DB"]).resolve()
    for folder in (ROOT.parent,Path.home()/"Desktop"/"APC77",ROOT):
        if (folder/SOURCE_NAME).is_file():
            return folder/SOURCE_NAME
    raise ValueError("APC77 DB를 찾지 못했습니다. APC77_DB에 DB 경로를 지정하세요.")

@contextmanager
def read_live(path):
    with closing(sqlite3.connect(path.as_uri()+"?mode=ro",uri=True,timeout=10)) as src:
        src.execute("PRAGMA query_only=ON")
        src.execute("BEGIN")
        scope=src.execute("SELECT scope_hash FROM run WHERE id=1").fetchone()
        if scope!=(SCOPE,):
            raise ValueError("기존 APC77과 기준월 또는 거점 구성이 다릅니다.")
        yield src

def scan(src):
    items={}
    for a,b,x,y,u,v in src.execute("""
        SELECT r.origin,r.destination,a.lon,a.lat,b.lon,b.lat
        FROM routes r JOIN centers a ON r.origin=a.code JOIN centers b ON r.destination=b.code
        WHERE EXISTS(SELECT 1 FROM rates m WHERE m.pair_index=r.pair_index AND m.month=?)
        ORDER BY r.pair_index""",(MONTH,)):
        if not (124<float(x)<132 and 32<float(y)<40 and 124<float(u)<132 and 32<float(v)<40) or (x,y)==(u,v):
            raise ValueError("좌표 오류 "+a+">"+b)
        items[a+">"+b]=(x+","+y,u+","+v)
    count=src.execute("SELECT count(*) FROM rates WHERE month=?",(MONTH,)).fetchone()[0]
    done=src.execute("SELECT next_pair>=total_pairs FROM run").fetchone()[0]
    return items,count,done

def describe(items,count,data):
    n=sum(1 for (k,c),v in data.items() if k in items and 1<=c<=5 and v[-1]=="ok")
    left=5*len(items)-n
    print(f"운임 {count:,}행 | 방향 {len(items):,} | 경로 성공 {n:,} / {len(items)*5:,} | 남은 조회 {left:,}",flush=True)
    return left

def export(db,path):
    # Freeze a short consistent snapshot. Never keep a read transaction during API waits or CSV I/O.
    data=cache(db)
    with closing(sqlite3.connect(":memory:")) as snap:
        with read_live(path) as src:
            src.backup(snap)
        items,count,done=scan(snap)
        def values(k,c):
            return data.get((k,c),["","","","","","pending"])
        with output("routes_5classes.csv") as w:
            w.writerow(["노선ID","통행차종"]+COLUMNS)
            for k in items:
                for c in range(1,6):
                    w.writerow([k,c]+values(k,c))
        with output("apc_training_data.csv") as w:
            w.writerow(list(HEADERS)+["추정통행차종","분류근거"]+COLUMNS[1:]+
                       [f"{c}종_{x}" for c in range(1,6) for x in COLUMNS])
            written=0
            for r in snap.execute(FARES,(MONTH,)):
                fields=route_fields(r[0],r[4])
                k=fields[0]
                c=CLASS.get(r[8])
                v=values(k,c) if c else ["","","","","","차종확인필요"]
                distance=straight_km(r[15],r[16],r[18],r[19])
                w.writerow([*r[:15],"카고링크 시장운임 예상값",*r[15:],distance,*fields,v[0],
                            c or "","톤수기반추정" if c else "제원확인필요",*v[1:],
                            *(x for i in range(1,6) for x in values(k,i))])
                written+=1
            if written!=count:
                raise ValueError("운임과 센터 연결 확인 필요")
    print(f"병합 저장 {written:,}행 | {ROOT}",flush=True)
    return count

def request(key,coords,c):
    q=urlencode(dict(origin=coords[0],destination=coords[1],priority="RECOMMEND",car_type=c,
                     car_fuel="DIESEL",car_hipass="true",summary="true",alternatives="false"))
    with closing(http.client.HTTPSConnection("apis-navi.kakaomobility.com",timeout=18)) as conn:
        conn.request("GET","/v1/directions?"+q,headers={"Authorization":"KakaoAK "+key})
        resp=conn.getresponse()
        if resp.status!=200:
            return resp.status,None
        return 200,json.loads(resp.read())

def parse(obj):
    try:
        r=obj["routes"][0]
        if r["result_code"]!=0:
            return (None,None,None,"route_"+str(int(r["result_code"])))
        s=r["summary"]
        m,t,toll=s["distance"],s["duration"],s["fare"]["toll"]
        if 0<m<3000000 and 0<t<604800 and type(toll)==int and toll>=0:
            return round(m/1000,3),round(t/60,4),toll,"ok"
    except (KeyError,IndexError,TypeError,ValueError):
        pass
    raise ValueError("카카오 경로 응답 형식 확인 필요")

def keys_from_user():
    path=ROOT/"kakao_keys.txt"
    raw=""
    if path.is_file():
        try:
            lines=path.read_text(encoding="utf-8-sig").splitlines()
        except UnicodeError:
            raise ValueError("kakao_keys.txt를 메모장에서 UTF-8로 저장하세요.") from None
        raw=",".join(line.strip() for line in lines if line.strip() and not line.lstrip().startswith("#"))
    from_file=bool(raw)
    if not raw:
        raw=os.getenv("KAKAO_REST_API_KEYS") or os.getenv("KAKAO_REST_API_KEY")
    if not raw:
        if path.is_file():
            raise ValueError("kakao_keys.txt 마지막 빈 줄에 카카오 REST API 키를 붙여넣고 저장한 뒤 다시 실행하세요.")
        raw=getpass.getpass("동일 앱 카카오 REST 키를 쉼표로 구분해 입력 > ")
    keys=list(dict.fromkeys(k.strip() for k in raw.split(",") if k.strip()))
    if not keys or any(not k.isascii() or not k.isprintable() or ' ' in k or any(ch in k for ch in "=:#/'\"") for k in keys):
        raise ValueError("키 형식 확인 필요. 접두어나 따옴표 없이 REST API 키만 입력하세요.")
    if from_file:
        print(f"kakao_keys.txt에서 카카오 REST API 키 {len(keys)}개를 읽었습니다.")
    return keys

class Pause(Exception):
    pass

class Sender:
    def __init__(self,db,keys,extra,d,fetch=request,interval=1):
        self.db,self.keys,self.d,self.fetch,self.interval=db,keys,d,fetch,interval
        self.last=0
        self.n=used(db,d).get("K",0)
        self.limit=self.n+extra
        if extra<1:
            raise ValueError("추가 호출 건수는 1 이상의 정수로 입력하세요.")
    def send(self,coords,c):
        for attempt in range(3):
            time.sleep(max(0,self.last+self.interval-time.monotonic()))
            if day()!=self.d or self.n>=self.limit or now().strftime("%H:%M:%S")>="23:59:30":
                raise Pause("이번 실행의 추가 호출 건수 소진 또는 날짜 변경")
            if self.db.execute("SELECT 1 FROM stops WHERE d=? AND p='K'",(self.d,)).fetchone():
                raise Pause("오늘 429 응답 기록 있음")
            with self.db:
                self.db.execute("INSERT OR REPLACE INTO calls VALUES(?,'K',?)",(self.d,self.n+1))
            key=self.keys[self.n%len(self.keys)]
            self.n+=1
            self.last=time.monotonic()
            try:
                code,obj=self.fetch(key,coords,c)
            except (OSError,http.client.HTTPException):
                code,obj=599,None
            if code==200:
                return parse(obj)
            if code==429:
                with self.db:
                    self.db.execute("INSERT OR IGNORE INTO stops VALUES(?,'K')",(self.d,))
                raise Pause("카카오 HTTP 429. 당일 모든 키 호출 정지")
            if code<500 or attempt==2:
                raise ValueError(f"HTTP {code} 응답. 인증 또는 연결을 확인하세요.")
            time.sleep(2**(attempt+1))

def watch(db,path,sender,once=False,poll=30):
    data=cache(db)
    attempted=set()
    last_export=time.monotonic()
    last_change=None
    known=None
    priority={}
    saved=None
    def checkpoint():
        nonlocal last_export,saved
        try:
            saved=(export(db,path),len(attempted))
        except PermissionError:
            print("CSV 갱신 보류. 엑셀에서 결과 파일을 닫아주세요. 조회 캐시는 유지합니다.",flush=True)
        last_export=time.monotonic()
    while True:
        with read_live(path) as src:
            items,count,done=scan(src)
        if last_change!=count:
            describe(items,count,data)
            last_change=count
        if known is not None:
            priority.update({k:None for k in items if k not in known})
        known=set(items)
        order=[k for k in priority if k in items]+[k for k in items if k not in priority]
        jobs=((k,c) for k in order for c in range(1,6)
              if (k,c) not in attempted and data.get((k,c),[None])[-1]!="ok")
        start=time.monotonic()
        for k,c in jobs:
            km,mins,toll,state=sender.send(items[k],c)
            record=[km,mins,toll,"K",now().isoformat(timespec="seconds"),state]
            with db:
                db.execute("INSERT OR REPLACE INTO results VALUES(?,?,?,?,?,?,?,?)",(k,c,*record))
            data[k,c]=record
            attempted.add((k,c))
            if len(attempted)%100==1 or state!="ok":
                print(f"오늘 요청 {sender.n:,}/{sender.limit:,} | {k} | {c}종 | {state}",flush=True)
            if time.monotonic()-start>=poll:
                break
        else:
            if done or once:
                return
            if saved!=(count,len(attempted)):
                checkpoint()
                print("LIVE 신규 운임 대기 중 | 종료 및 병합 Ctrl+C",flush=True)
            time.sleep(poll)
            continue
        if time.monotonic()-last_export>=900:
            checkpoint()

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("action",choices=["status","export","collect","once"],default="collect",nargs="?")
    args=ap.parse_args()
    path=source_path()
    print("APC77 읽기 전용",path)
    with closing(sqlite3.connect(DB)) as db:
        init(db)
        with read_live(path) as src:
            items,count,done=scan(src)
        left=describe(items,count,cache(db))
        d=day()
        n=used(db,d).get("K",0)
        print(f"오늘 캐시 기준 카카오 사용 {n:,}회")
        if args.action=="status":
            return 0
        with locked():
            if args.action=="export" or (not left and (done or args.action=="once")):
                export(db,path)
                return 0
            if db.execute("SELECT 1 FROM stops WHERE d=? AND p='K'",(d,)).fetchone():
                print("오늘 카카오 HTTP 429 기록이 있어 호출을 중지하고 현재 결과를 병합합니다.")
                export(db,path)
                return 2
            keys=keys_from_user()
            print("카카오 콘솔에서 사용 가능한 잔여량을 확인하세요. 무료량 초과 시 과금될 수 있습니다.")
            raw=input("이번 실행에서 추가로 사용할 최대 요청 수 (재시도 포함) > ").strip().replace(",","")
            if not raw.isdecimal():
                raise ValueError("추가 호출 건수는 1 이상의 정수로 입력하세요.")
            extra=int(raw)
            sender=Sender(db,keys,extra,d)
            print(f"이번 실행 최대 {extra:,}회 추가 | 이 캐시의 오늘 누적 최대 {sender.limit:,}회",flush=True)
            try:
                watch(db,path,sender,args.action=="once")
            except (Pause,KeyboardInterrupt) as exc:
                print("수집 정지",str(exc) or "사용자 요청")
            finally:
                export(db,path)
            with read_live(path) as src:
                items,count,done=scan(src)
            return 2 if describe(items,count,cache(db)) else 0

if __name__=="__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("중단했습니다. 캐시는 유지됩니다.")
        sys.exit(130)
    except Exception as exc:
        print("중단",str(exc) if isinstance(exc,(ValueError,sqlite3.Error,PermissionError)) else type(exc).__name__)
        sys.exit(1)
