"""Collect the figures shown by CargoLink's public market-rate form."""

from __future__ import annotations

import argparse
import asyncio
import csv
import hashlib
import json
import math
import os
import re
import sqlite3
import sys
import tempfile
import time
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone, timedelta
from pathlib import Path
from urllib.parse import urlparse


SITE = "https://www.cargo-link.co.kr/?chatBot=TmsSearch"
DEFAULT_CSV = Path(__file__).resolve().with_name("APC_sample_77.csv")
TARGET = "2026-11"
KST = timezone(timedelta(hours=9))
GOAL = datetime(2026, 12, 28, 12, tzinfo=KST)
LAST_FORECAST = GOAL - timedelta(minutes=15)
STOP_AT = GOAL - timedelta(minutes=5)
BASE = 44
TRIAL_SECONDS = 57.914
MONTH = re.compile(r"^(\d{4})년\s+(\d{1,2})월$")
AMOUNTS = re.compile(
    r"최대운임\s+([\d,]+)\s*원\s+평균운임\s+([\d,]+)\s*원\s+최소운임\s+([\d,]+)\s*원"
)
NO_RATES = re.compile(r"(운임|운송비|조회).{0,20}(데이터가 없|결과가 없|내역이 없)")
NO_ADDRESS = re.compile(r"검색\s*결과가\s*없")
HEADERS = (
    "출발센터ID", "출발센터명", "출발도로명주소", "출발사이트주소",
    "도착센터ID", "도착센터명", "도착도로명주소", "도착사이트주소",
    "톤수", "차종", "기준월", "최소운임원", "평균운임원", "최대운임원",
    "조회시각UTC", "출처", "출발위도", "출발경도", "출발주요품목명",
    "도착위도", "도착경도", "도착주요품목명", "직선거리km", "노선ID", "왕복그룹ID", "제주내륙간", "도로거리km",
)

ALIASES = {
    "전남광주통합특별시": "전남광주",
    "서울특별시": "서울", "부산광역시": "부산", "대구광역시": "대구", "인천광역시": "인천",
    "대전광역시": "대전", "울산광역시": "울산", "세종특별자치시": "세종",
    "경기도": "경기", "강원특별자치도": "강원", "충청북도": "충북", "충청남도": "충남",
    "전북특별자치도": "전북", "경상북도": "경북", "경상남도": "경남",
    "제주특별자치도": "제주",
}


class CollectionError(Exception):
    """A form result or saved scope cannot be safely interpreted."""


class RouteUnavailable(CollectionError):
    """Only the current direction is unsupported."""


class FormClosed(CollectionError):
    """A dismissed notice took the query form with it."""


class AddressUnavailable(CollectionError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class Locality:
    code: str
    name: str
    address: str
    province: str
    district: str
    locality: str
    lat: str
    lon: str
    products: str
    jibun: str
    postal_jibun: str = ""


def normalize_address(text: str) -> str:
    text = re.sub(r"산\s*(?=\d+(?:-\d+)?$)", "산 ", text.strip())
    pieces = re.sub(r"\s*\(.*$", "", text).split()
    if pieces:
        pieces[0] = ALIASES.get(pieces[0], pieces[0])
    return " ".join(pieces)


def current_utc() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def read_input(path: Path, codes: list[str] | None) -> list[Locality]:
    try:
        text = path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError:
        text = path.read_text(encoding="cp949")
    import io
    reader = csv.DictReader(io.StringIO(text, newline=""))
    required = {"유통센터명", "소재지도로명주소", "위도", "경도", "주요품목명"}
    if not required.issubset(reader.fieldnames or ()):
        raise CollectionError("APC 표준데이터가 필요합니다. " + ", ".join(sorted(required)))
    by_code = {}
    missing = duplicates = 0
    for row in reader:
        address = row.get("조회도로명주소") or row["소재지도로명주소"] or ""
        address = " ".join(re.sub(r"\([^)]*\)", "", address).strip(" ,").split())
        if not address:
            missing += 1
            continue
        address = re.sub(r"([로길])(\d+(?:-\d+)?)$", r"\1 \2", address)
        code = ("JE" if address.startswith("제주") else "AP") + hashlib.sha256(
            address.replace(" ", "").encode()).hexdigest()[:12].upper()
        tokens = address.split()
        if len(tokens) < 3 or not row["유통센터명"].strip():
            raise CollectionError(f"APC명 또는 주소를 확인하세요. {reader.line_num}행")
        lat, lon = row["위도"].strip(), row["경도"].strip()
        if not lat or not lon or not (33 <= float(lat) <= 39 and 124 <= float(lon) <= 132):
            lat = lon = ""
        jibun = " ".join((row.get("소재지지번주소") or "").split())
        locality = (row.get("법정동리") or "").strip()
        if not locality and len(jibun.split()) >= 4:
            locality = jibun.split()[-2]
        place = Locality(code, row["유통센터명"].strip(), address, tokens[0], " ".join(tokens[1:-2]),
                         locality, lat, lon, row["주요품목명"].strip(), jibun,
                         (row.get("우편번호DB지번") or "").strip())
        if code in by_code:
            duplicates += 1
            if by_code[code].lat or not lat:
                continue
        by_code[code] = place
    if missing or duplicates:
        print(f"도로명주소 누락 {missing}행 제외 | 동일 도로명주소 {duplicates}행 통합")
    if codes and (unknown := set(codes) - by_code.keys()):
        raise CollectionError(f"CSV에 없는 센터ID입니다. {', '.join(sorted(unknown))}")
    return [place for code, place in by_code.items() if not codes or code in codes]


def straight_km(lat1, lon1, lat2, lon2):
    if not all((lat1, lon1, lat2, lon2)):
        return ""
    x, y, u, v = map(lambda s: math.radians(float(s)), (lat1, lon1, lat2, lon2))
    h = math.sin((x-u)/2)**2 + math.cos(x)*math.cos(u)*math.sin((y-v)/2)**2
    return round(12742.0 * math.asin(min(1, math.sqrt(h))), 3)


# Source rows 171 and 320 of the APC standard data. This is one replacement
# pair only. Appending the two centers to the grid would add 310 directions.
JEJU_PAIR = ("JE81921CBE8C6A", "JE6DA0327680EA")
ALTERNATES = (
    Locality("AP4DCB3D6D55AB", "동충주농협 산지유통센터", "충청북도 충주시 엄정면 동막강현길 279",
             "충청북도", "충주시 엄정면", "논강리", "37.091115", "127.9023388", "사과+복숭아",
             "충청북도 충주시 엄정면 논강리 383", "충청북도 충주시 엄정면 논강리 383"),
    Locality("AP3DA038E67E19", "해도지영농조합법인", "경상북도 상주시 공검면 북상주로 1127",
             "경상북도", "상주시 공검면", "화동리", "36.51965725", "128.1636322", "감자, 당근, 고구마",
             "경상북도 상주시 공검면 화동리 466-16", "경상북도 상주시 공검면 화동리 466-16"),
)


def use_alternates(places):
    return (len(places) == 77 and tuple(p.code for p in places[42:44]) == JEJU_PAIR
            and not {p.code for p in ALTERNATES}.intersection(p.code for p in places))


def schedule(places):
    """Keep the original 44 intact. Each added APC completes another full grid."""
    pairs = round_robin(places[:BASE])
    for n in range(BASE, len(places)):
        new = places[n]
        prior = sorted(places[:n], key=lambda p: is_crossing(p.code, new.code))
        for other in prior:
            pairs.extend(((new, other), (other, new)))
    if use_alternates(places):
        if tuple(p.code for p in pairs[42]) != JEJU_PAIR or pairs[43] != pairs[42][::-1]:
            raise CollectionError("대체할 제주 왕복 노선 순서를 확인하세요.")
        pairs[42:44] = [ALTERNATES, ALTERNATES[::-1]]
    return pairs


def round_robin(places):
    """Round robin, each pair in both directions. Defer mainland/Jeju crossings."""
    ring = list(places)
    if len(ring) % 2:
        ring.append(None)
    ring = ring[::2] + ring[1::2][::-1]
    normal, sea = [], []
    for _ in range(len(ring) - 1):
        for a, b in zip(ring[:len(ring)//2], reversed(ring)):
            if a is None or b is None:
                continue
            target = sea if is_crossing(a.code, b.code) else normal
            target.extend(((a, b), (b, a)))
        ring = ring[:1] + ring[-1:] + ring[1:-1]
    return normal + sea


def is_crossing(a, b):
    return a.startswith("JE") != b.startswith("JE")


def pair_at(places: list[Locality], index: int) -> tuple[Locality, Locality]:
    # Retain lazy enumeration for large custom inputs.
    origin, destination = divmod(index, len(places) - 1)
    return places[origin], places[destination + (destination >= origin)]


def pair_count(places: list[Locality]) -> int:
    return len(places) * max(0, len(places) - 1)


@contextmanager
def writer_lock(db_path: Path):
    lock_file = db_path.with_name(db_path.name + ".lock")
    lock_file.parent.mkdir(parents=True, exist_ok=True)
    with lock_file.open("a+b") as stream:
        if stream.tell() == 0:
            stream.write(b"\0")
            stream.flush()
        stream.seek(0)
        if os.name == "nt":
            import msvcrt
            try:
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError as exc:
                raise CollectionError(f"다른 수집기가 이 DB를 사용 중입니다. {db_path}") from exc
        else:
            import fcntl
            try:
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as exc:
                raise CollectionError(f"다른 수집기가 이 DB를 사용 중입니다. {db_path}") from exc
        # The OS releases the lock when this file is closed or the process exits.
        yield


SCHEMA = """
CREATE TABLE IF NOT EXISTS run (
  id INTEGER PRIMARY KEY CHECK (id = 1),
  scope_hash TEXT NOT NULL, input_path TEXT NOT NULL, total_pairs INTEGER NOT NULL,
  next_pair INTEGER NOT NULL DEFAULT 0, skipped_pairs INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS localities (
  code TEXT PRIMARY KEY, name TEXT NOT NULL, address TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS centers (
  code TEXT PRIMARY KEY REFERENCES localities(code), lat TEXT NOT NULL, lon TEXT NOT NULL, products TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS routes (
  pair_index INTEGER PRIMARY KEY, origin TEXT NOT NULL REFERENCES localities(code),
  destination TEXT NOT NULL REFERENCES localities(code), origin_site TEXT NOT NULL,
  destination_site TEXT NOT NULL, choices TEXT NOT NULL,
  status TEXT NOT NULL CHECK(status IN ('pending','complete','no_supported_vehicle')),
  UNIQUE(origin, destination)
);
CREATE TABLE IF NOT EXISTS quotes (
  pair_index INTEGER NOT NULL REFERENCES routes(pair_index), tonnage TEXT NOT NULL,
  vehicle TEXT NOT NULL, status TEXT NOT NULL CHECK(status IN ('ok','no_data')),
  fetched_at TEXT NOT NULL, message TEXT NOT NULL DEFAULT '',
  PRIMARY KEY (pair_index, tonnage, vehicle)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS rates (
  pair_index INTEGER NOT NULL, tonnage TEXT NOT NULL, vehicle TEXT NOT NULL,
  month TEXT NOT NULL, min_won INTEGER NOT NULL, avg_won INTEGER NOT NULL, max_won INTEGER NOT NULL,
  CHECK (0 <= min_won AND min_won <= avg_won AND avg_won <= max_won),
  PRIMARY KEY (pair_index, tonnage, vehicle, month),
  FOREIGN KEY (pair_index, tonnage, vehicle) REFERENCES quotes(pair_index, tonnage, vehicle)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS address_issues (
  code TEXT PRIMARY KEY REFERENCES localities(code), message TEXT NOT NULL, checked_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS timings (
  pair_index INTEGER PRIMARY KEY REFERENCES routes(pair_index), seconds REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS route_issues (
  pair_index INTEGER PRIMARY KEY, origin TEXT NOT NULL, destination TEXT NOT NULL,
  reason TEXT NOT NULL, checked_at TEXT NOT NULL
);
"""


def initialize(db, args, all_places, places):
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA foreign_keys=ON")
    if db.execute("PRAGMA user_version").fetchone()[0] not in (0, 1):
        raise CollectionError("지원하지 않는 수집 DB 버전입니다.")
    db.executescript(SCHEMA)
    order = ("origin-v1" if len(places) > 200 else
             "extend-44-v1" if len(places) > BASE else "round-robin-v1")
    scope = [TARGET, order,
             [(p.code, p.name, p.address, p.province, p.district, p.locality, p.lat, p.lon, p.products, p.jibun) for p in all_places]]
    digest = hashlib.sha256(json.dumps(scope, ensure_ascii=False).encode()).hexdigest()
    stored = db.execute("SELECT scope_hash FROM run WHERE id=1").fetchone()
    if use_alternates(places):
        legacy = digest
        digest = hashlib.sha256((legacy + repr(ALTERNATES)).encode()).hexdigest()
        all_places = [*all_places, *ALTERNATES]
        if stored and stored[0] == legacy:
            # Only replace an unquoted pending placeholder. Never relabel saved prices.
            if db.execute("SELECT next_pair FROM run").fetchone()[0] > 42:
                raise CollectionError("이미 처리한 제주 노선이 있어 자동 변경하지 않습니다.")
            for i, a, b, status in db.execute(
                    "SELECT pair_index,origin,destination,status FROM routes WHERE pair_index IN (42,43)"):
                if (status != "pending" or (a,b) != (JEJU_PAIR if i == 42 else JEJU_PAIR[::-1])
                        or db.execute("SELECT 1 FROM quotes WHERE pair_index=?", (i,)).fetchone()):
                    raise CollectionError("43·44번에 기존 조회 기록이 있어 자동 변경하지 않습니다.")
            with db:
                db.execute("DELETE FROM routes WHERE pair_index IN (42,43) AND status='pending'")
                for p in ALTERNATES:
                    db.execute("INSERT INTO localities VALUES(?,?,?)", (p.code,p.name,p.address))
                    db.execute("INSERT INTO centers VALUES(?,?,?,?)", (p.code,p.lat,p.lon,p.products))
                db.execute("UPDATE run SET scope_hash=? WHERE id=1", (digest,))
            stored = (digest,)
    if stored and stored[0] != digest:
        raise CollectionError("기준월·센터·조회 순서가 기존 DB와 다릅니다. 새 DB 파일명을 사용하세요.")
    if not stored:
        with db:
            db.execute("INSERT INTO run(id,scope_hash,input_path,total_pairs) VALUES(1,?,?,?)",
                       (digest, str(args.csv.resolve()), pair_count(places)))
            db.executemany("INSERT INTO localities VALUES(?,?,?)", [(p.code, p.name, p.address) for p in all_places])
            db.executemany("INSERT INTO centers VALUES(?,?,?,?)", [(p.code,p.lat,p.lon,p.products) for p in all_places])
            db.execute("PRAGMA user_version=1")


def validated_quote(records, message):
    if records and (len(records) != 1 or records[0][0] != TARGET):
        raise CollectionError(f"{TARGET} 이외의 데이터가 감지되어 저장을 중단합니다.")
    if records:
        month, low, avg, high = records[0]
        if not 0 < low <= avg <= high:
            reason = "운임 일부 미표시" if 0 in (low, avg, high) else "운임 범위 불일치"
            return [], f"{month} {reason} | 최소 {low} 평균 {avg} 최대 {high} | 학습용 CSV 제외"
    return records, message


def commit_quote(db, pair_index, choice, records, message):
    records, message = validated_quote(records, message)
    tonnage, vehicle = choice
    with db:
        db.execute("INSERT INTO quotes VALUES(?,?,?,?,?,?)",
                   (pair_index, tonnage, vehicle, "ok" if records else "no_data", current_utc(), message))
        db.executemany("INSERT INTO rates VALUES(?,?,?,?,?,?,?)",
                       [(pair_index, tonnage, vehicle, *record) for record in records])
    return records, message


def displayed_month(text: str) -> str:
    dates = [m for line in text.splitlines() if (m := MONTH.fullmatch(line.strip()))]
    if len(dates) != 1:
        raise CollectionError("표시된 기준월을 확인하지 못했습니다.")
    year, month = map(int, dates[0].groups())
    if not 1 <= month <= 12:
        raise CollectionError("월 표시 오류")
    return f"{year:04d}-{month:02d}"


def parse_displayed_amounts(text: str) -> tuple[str, int, int, int]:
    date = displayed_month(text)
    values = AMOUNTS.search(text)
    if values is None:
        raise CollectionError("최소·평균·최대 운임을 확인하지 못했습니다.")
    highest, average, lowest = (int(value.replace(",", "")) for value in values.groups())
    return date, lowest, average, highest


def previous_month(month: str) -> str:
    year, number = map(int, month.split("-"))
    return f"{year - 1:04d}-12" if number == 1 else f"{year:04d}-{number - 1:02d}"


def next_month(month: str) -> str:
    year, number = map(int, month.split("-"))
    return f"{year + 1:04d}-01" if number == 12 else f"{year:04d}-{number + 1:02d}"


class SubmissionGate:
    """Both tabs share the same site limits and a single submission clock."""
    def __init__(self, delay):
        self.delay = delay
        self.lock = asyncio.Lock()
        self.next_at = 0.0
        self.markets = []

    def check(self):
        for market in self.markets:
            market.check_block()


async def together(*jobs):
    tasks = [asyncio.create_task(job) for job in jobs]
    try:
        return await asyncio.gather(*tasks)
    finally:
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


NOTICE_BLOCK = re.compile(
    r"로봇|보안\s*확인|캡차|captcha|본인\s*인증|로그인|회원가입|접근\s*(?:제한|차단)|"
    r"(?:조회|요청|접속).{0,10}(?:초과|제한|과다)|잠시\s*후|다시\s*시도|서버\s*오류|"
    r"동의|약관|결제|주문|예약\s*확정|배차\s*신청|개인정보", re.I)
ROUTE_NOTICE = re.compile(
    r"제주\s*[→➜>-]+\s*(?:하차지\s*)?제주|(?:접수|조회|운송|배차|예약|운임\s*산출|서비스\s*제공)"
    r".{0,20}(?:어렵|불가|불가능|할 수 없|지원하지 않)|"
    r"(?:지원하지 않|미지원|이용할 수 없).{0,15}(?:노선|지역|구간)|"
    r"(?:노선|지역|구간).{0,30}(?:미지원|지원하지 않|불가|불가능)")
INFO_NOTICE = re.compile(r"안내|공지|도움말|사용법|이용 방법|튜토리얼|가이드|알림|서비스 소개")
DISMISS = re.compile(r"^(?:(?:팝업|안내|창|모달)\s*)?(?:닫기|닫기 버튼|[×✕✖xX]|close|건너뛰기)$", re.I)


class MarketPage:
    def __init__(self, page, expect, gate, timeout):
        self.page = page
        self.expect = expect
        self.gate = gate
        gate.markets.append(self)
        self.timeout = timeout
        self.blocked = None
        self.dialog = page.get_by_role("dialog").filter(
            has=page.get_by_role("heading", name="시장운임조회", exact=True)
        )
        self.dropdowns = self.dialog.locator('[role="button"][aria-haspopup="listbox"]')
        self.listboxes = self.dialog.get_by_role("listbox")
        self.left = self.dialog.get_by_role("button", name="leftBtn", exact=True)
        self.right = self.dialog.get_by_role("button", name="rightBtn", exact=True)
        self.chart = self.dialog.get_by_role("application")
        self.promotion = self.dialog.get_by_role("button", name="닫기", exact=True).filter(has_text="×")
        self.notices = (page.get_by_role("dialog", name=re.compile(r"^(?!주소 검색|시장운임조회)")).or_(page.get_by_role("alertdialog"))
                        .filter(has_not=page.get_by_role("heading", name=re.compile(r"^(시장운임조회|주소 검색)$")))
                        .filter(visible=True))
        self.page.on("response", self.on_response)

    def on_response(self, response):
        host = urlparse(response.url).hostname or ""
        if host in {"www.cargo-link.co.kr", "cargo-link.co.kr", "postcode.map.kakao.com"}:
            if response.status in (403, 429) and response.request.resource_type in ("document", "xhr", "fetch"):
                self.blocked = f"{host} HTTP {response.status}"

    def check_block(self):
        if self.blocked:
            raise CollectionError(f"사이트 제한 응답으로 중단합니다. {self.blocked}")
        for frame in self.page.frames:
            host = urlparse(frame.url).hostname or ""
            if host.endswith("recaptcha.net") or "recaptcha" in frame.url or "challenges.cloudflare.com" in host:
                raise CollectionError("브라우저 보안 확인이 나타나 수집을 중단합니다.")

    async def submit(self, control, *, address=False):
        async with self.gate.lock:
            self.gate.check()
            # Windows event-loop timers may fire early. Recheck the high-resolution clock.
            while (remaining := self.gate.next_at - time.perf_counter()) > 0:
                await asyncio.sleep(max(remaining, 0.002))
            self.gate.check()
            if address:
                await control.press("Enter")
            else:
                await control.click()
            self.gate.next_at = time.perf_counter() + self.gate.delay

    async def open(self):
        response = await self.page.goto(SITE, wait_until="domcontentloaded")
        self.check_block()
        if response is None or not response.ok:
            raise CollectionError(f"카고링크 시장운임을 열지 못했습니다. HTTP {response.status if response else '?'}")
        await self.dismiss_notices()
        await self.dialog.wait_for(state="visible")

    async def dismiss_notices(self, *, require_form=False):
        """Handle notice buttons inside the top visible dialog only."""
        handled = False
        for step in range(6):
            self.gate.check()
            if not await self.notices.count():
                if handled and require_form and not await self.dialog.is_visible():
                    raise FormClosed("안내창과 함께 시장운임 창이 닫혔습니다.")
                return handled
            popup = self.notices.last
            text = " ".join((await popup.inner_text(timeout=1500)).split())
            title = " ".join(await popup.get_by_role("heading").all_inner_texts())
            label = title or (await popup.get_attribute("aria-label", timeout=1500)) or text[:50]
            if re.search(r"주소 검색|시장운임조회", label) or not text:
                return handled
            if NOTICE_BLOCK.search(text) or await popup.locator(
                    "input:not([type=hidden]),textarea,select,iframe,[role=checkbox]").filter(visible=True).count():
                raise CollectionError(f"사용자 확인이 필요한 창에서 중단합니다. {label[:80]}")
            unsupported = bool(ROUTE_NOTICE.search(text))
            if not unsupported and NO_RATES.search(text):
                return handled  # quote() records this for the current vehicle.
            guide = bool(INFO_NOTICE.search(label))
            buttons = popup.get_by_role("button").filter(visible=True)
            options = [popup.get_by_role("button", name=DISMISS).filter(visible=True)]
            if unsupported or guide:
                options.append(popup.get_by_role("button", name=re.compile(r"^(확인|알겠습니다|완료)$")))
            if guide and not unsupported:
                options.append(popup.get_by_role("button", name=re.compile(r"^다음(?:\s*[>›→])?$")))
            button = None
            for option in options:
                if await option.count() == 1:
                    button = option
                    break
            if button is None or not await buttons.count() or await button.evaluate(
                    "el => !!el.closest('form,a[href]') || el.getAttribute('type') === 'submit'"):
                raise CollectionError(f"안전하게 닫을 수 없는 안내창입니다. {label[:80]}")
            await button.click(timeout=2500)
            handled = True
            print(f"[안내창 처리] {label[:80]}", flush=True)
            await self.page.wait_for_timeout(300)
            if unsupported:
                raise RouteUnavailable(text[:250])
        if await self.notices.count():
            raise CollectionError("안내창이 반복되어 중단합니다.")
        return handled

    async def dismiss_promotion(self):
        # Desktop and mobile copies can coexist. Only click the rendered one.
        if await self.promotion.filter(visible=True).count() == 1:
            button = self.promotion.filter(visible=True)
            if await button.evaluate("e => getComputedStyle(e.closest('button').parentElement).pointerEvents !== 'none'"):
                try:
                    await button.click(timeout=1500)
                except Exception:
                    self.check_block()
                    # The entrance transition may finish after the first actionability check.
                    if await button.is_visible():
                        await button.click()

    async def select_address(self, placeholder, place):
        box = self.dialog.get_by_placeholder(placeholder, exact=True)
        entered = place.address + " "
        await box.fill(entered)
        await self.submit(box, address=True)
        target = normalize_address(place.address)
        deadline = time.monotonic() + self.timeout / 1000
        while time.monotonic() < deadline:
            self.check_block()
            await self.dismiss_notices(require_form=True)
            frame = next((f for f in self.page.frames if urlparse(f.url).hostname == "postcode.map.kakao.com"), None)
            if frame is not None:
                if await frame.get_by_text(NO_ADDRESS).first.is_visible():
                    raise AddressUnavailable(place.code, f"주소 검색 결과 없음: {place.address}")
                candidates = frame.locator("dd button").filter(visible=True)
                for candidate in await candidates.all():
                    if normalize_address(await candidate.inner_text()) == target:
                        await candidate.click()
                        await self.page.locator('iframe[title="우편번호서비스 레이어 프레임"]').wait_for(state="hidden")
                        result = await box.input_value()
                        if not result.strip():
                            raise CollectionError(f"주소 선택 후 입력값이 비어 있습니다. {place.address}")
                        return result
                if await frame.get_by_role("heading", name="검색 결과 보기").is_visible() and await candidates.count():
                    raise AddressUnavailable(place.code, f"도로명주소와 정확히 일치하는 후보를 확인하지 못했습니다: {place.address}")
            else:
                result = await box.input_value()
                if result.strip() and result != entered:
                    selected = normalize_address(result)
                    if selected in (target, normalize_address(place.jibun), normalize_address(place.postal_jibun)):
                        return result
            await self.page.wait_for_timeout(150)
        self.check_block()
        raise CollectionError(f"주소 선택을 확인하는 데 시간이 초과되었습니다. {place.code} {place.address}")

    async def route(self, origin, destination):
        await self.dismiss_notices()
        address_dialog = self.page.get_by_role("dialog", name="주소 검색", exact=True)
        if await address_dialog.is_visible():
            await address_dialog.get_by_role("button", name="닫기", exact=True).click()
            await address_dialog.wait_for(state="hidden")
        await self.dismiss_promotion()
        await self.dialog.get_by_role("button", name=re.compile("초기화")).click()
        await self.left.wait_for(state="hidden")
        first = await self.select_address("출발지를 입력하세요.", origin)
        second = await self.select_address("도착지를 입력하세요.", destination)
        if normalize_address(first) == normalize_address(second):
            raise CollectionError(f"두 주소가 사이트에서 같은 값으로 해석됐습니다. {first}")
        # A route warning can replace the quote dialog, including during address resolution.
        deadline = time.monotonic() + self.timeout / 1000
        first_menu = self.dropdowns.first
        while time.monotonic() < deadline:
            await self.dismiss_notices(require_form=True)
            if await first_menu.is_visible():
                label = (await first_menu.inner_text(timeout=1200)).strip()
                if label and "주소를 먼저" not in label:
                    break
            await self.page.wait_for_timeout(150)
        else:
            raise CollectionError(f"주소 입력 후 톤수 목록을 확인할 수 없습니다. {origin.name} → {destination.name}")
        return first, second

    async def select_option(self, index, name):
        dropdown = self.dropdowns.nth(index)
        if (await dropdown.inner_text()).strip() == name:
            return
        if await dropdown.get_attribute("aria-expanded") != "true":
            await dropdown.click()
        await self.listboxes.nth(index).get_by_role("option", name=name, exact=True).click()
        await self.expect(dropdown).to_have_text(name)

    async def option_labels(self, index):
        await self.dismiss_notices()
        dropdown = self.dropdowns.nth(index)
        if await dropdown.get_attribute("aria-expanded") != "true":
            await dropdown.click()
        await self.expect(dropdown).to_have_attribute("aria-expanded", "true")
        options = self.listboxes.nth(index).get_by_role("option")
        # The dependent menu is rendered after changing the tonnage. Open it
        # and allow its transition and option list to settle before reading it.
        await self.page.wait_for_timeout(350)
        deadline = time.monotonic() + self.timeout / 1000
        before = tuple(await options.all_text_contents())
        while time.monotonic() < deadline:
            self.check_block()
            await self.page.wait_for_timeout(150)
            labels = tuple(await options.all_text_contents())
            if labels == before:
                await dropdown.click()
                return [label.strip() for label in labels if label.strip()]
            before = labels
        raise CollectionError("톤수 또는 차종 선택 목록이 안정적으로 표시되지 않았습니다.")

    async def choice_groups(self):
        # Discover just the current tonnage, then quote its vehicles while it is selected.
        tonnages = await self.option_labels(0)
        if not tonnages:
            raise CollectionError("톤수 목록이 비어 있어 중단합니다.")
        for tonnage in dict.fromkeys(tonnages):
            await self.select_option(0, tonnage)
            vehicles = await self.option_labels(1)
            yield [(tonnage, v) for v in dict.fromkeys(vehicles)]

    async def move_month(self, button, month):
        year, number = map(int, month.split("-"))
        if not await button.is_enabled():
            raise CollectionError(f"월 이동 버튼을 사용할 수 없습니다. {month}")
        await button.click()
        await self.dialog.get_by_text(re.compile(rf"^{year}년\s+0?{number}월$")).wait_for(state="visible")

    async def quote(self, choice):
        await self.dismiss_notices()
        await self.dismiss_promotion()
        await self.expect(self.dropdowns.nth(0)).to_have_text(choice[0])
        await self.select_option(1, choice[1])
        # The current form clears the prior chart when a selector changes.
        # If that changes, stop instead of accepting prices for the wrong vehicle.
        await self.left.wait_for(state="hidden", timeout=2000)
        await self.submit(self.dialog.get_by_role("button", name=re.compile(r"^예상운임 조회")))
        deadline = time.monotonic() + self.timeout / 1000
        while time.monotonic() < deadline:
            self.gate.check()
            await self.dismiss_notices(require_form=True)
            no_data = self.page.get_by_text(NO_RATES).filter(visible=True)
            if await no_data.count() and not await self.left.is_visible():
                message = (await no_data.first.inner_text()).strip()
                notice = self.page.get_by_role("alertdialog").filter(visible=True)
                ok = notice.get_by_role("button", name="확인", exact=True)
                if await ok.count() == 1:
                    await ok.click()
                return [], message
            if await self.left.is_visible():
                break
            await self.page.wait_for_timeout(150)
        else:
            raise CollectionError("새 운임 화면이 표시되지 않았습니다.")
        await self.chart.wait_for(state="visible")
        await self.dismiss_promotion()
        tick_labels = await self.chart.locator("text").all_text_contents()
        chart_months = list(dict.fromkeys(
            int(m[1]) for label in tick_labels if (m := re.fullmatch(r"(\d{1,2})월", label.strip()))
        ))
        if not chart_months or any(not 1 <= m <= 12 for m in chart_months):
            raise CollectionError("그래프에서 조회 가능한 월을 확인하지 못했습니다.")
        visible_month = displayed_month(await self.dialog.inner_text())
        if int(visible_month[-2:]) not in chart_months:
            raise CollectionError(f"선택한 월이 그래프 범위를 벗어났습니다. {visible_month}")
        window = [visible_month]
        position = chart_months.index(int(visible_month[-2:]))
        for _ in range(position):
            window.insert(0, previous_month(window[0]))
        while len(window) < len(chart_months):
            window.append(next_month(window[-1]))
        if [int(m[-2:]) for m in window] != chart_months:
            raise CollectionError("표시 월과 그래프의 월 순서가 일치하지 않습니다.")
        if TARGET not in window:
            raise CollectionError(f"{TARGET}이 조회 범위({window[0]}~{window[-1]})에 없습니다. 저장을 중단합니다.")
        dest = window.index(TARGET)
        step = 1 if dest > position else -1
        while position != dest:
            position += step
            await self.move_month(self.right if step > 0 else self.left, window[position])
        return await self.read_target_quote(choice)

    async def read_target_quote(self, choice):
        # Reread the same chart while values settle. Never submit another request here.
        for attempt in range(5):
            if attempt:
                await asyncio.sleep(0.25)
            self.gate.check()
            record = parse_displayed_amounts(await self.dialog.inner_text())
            records, message = validated_quote([record], "")
            if records:
                break
        self.gate.check()
        await self.expect(self.dropdowns.nth(0)).to_have_text(choice[0])
        await self.expect(self.dropdowns.nth(1)).to_have_text(choice[1])
        return records, message


def prefix_size(index):
    # Largest n for which the first n*(n-1) directed routes were processed.
    return (1 + math.isqrt(1 + 4 * index)) // 2 if index else 0


def seconds_per_route(db, tabs):
    avg, = db.execute("SELECT AVG(seconds) FROM (SELECT seconds FROM timings "
                      "ORDER BY pair_index DESC LIMIT 120)").fetchone()
    # One window has about half the measured throughput of the two-window run.
    return max(avg or TRIAL_SECONDS, 120.0 if tabs == 1 else 0.0)


def next_stage_fits(db, index, tabs, now):
    n = prefix_size(index)
    if n < BASE or n * (n-1) != index:
        return True
    seconds = seconds_per_route(db, tabs)
    return now + timedelta(seconds=2*n*seconds) <= LAST_FORECAST


async def run_collection(db, markets, places, args):
    index, total = db.execute("SELECT next_pair,total_pairs FROM run WHERE id=1").fetchone()
    issues = {row[0] for row in db.execute("SELECT code FROM address_issues")}
    limit = args.max_quotes if args.max_quotes is not None else (float("inf") if args.all else 10)
    route_limit = args.max_routes if args.max_routes is not None else (float("inf") if args.all else 20)
    pairs = schedule(places) if len(places) <= 200 else None
    attempted = advanced = 0

    async def attempt_route(market, i, origin, destination):
        nonlocal attempted
        saved = db.execute("SELECT origin_site,destination_site,status FROM routes WHERE pair_index=?", (i,)).fetchone()
        if saved and saved[2] != "pending":
            return "saved"
        if issues.intersection((origin.code, destination.code)) or origin.address == destination.address:
            return "skip"
        try:
            located = await market.route(origin, destination)
        except AddressUnavailable as exc:
            print(f"[주소 제외] {exc.code} {exc}", file=sys.stderr, flush=True)
            with db:
                db.execute("INSERT OR IGNORE INTO address_issues VALUES(?,?,?)", (exc.code, str(exc), current_utc()))
            issues.add(exc.code)
            return "skip"
        if saved and saved[:2] != located:
            raise CollectionError(f"재개 시 사이트의 주소가 달라졌습니다. {origin.code} → {destination.code}")
        if not saved:
            with db:
                db.execute("INSERT INTO routes VALUES(?,?,?,?,?,?,?)", (
                    i, origin.code, destination.code, *located, "[]", "pending"
                ))
        completed = set(db.execute("SELECT tonnage,vehicle FROM quotes WHERE pair_index=?", (i,)))
        choices = []
        async for group in market.choice_groups():
            choices.extend(group)
            for choice in group:
                if choice in completed:
                    continue
                # No await between checking and reserving a shared quote slot.
                if attempted >= limit:
                    return "pending"
                attempted += 1
                records, message = await market.quote(choice)
                market.gate.check()
                records, message = commit_quote(db, i, choice, records, message)
                print(f"[{i + 1:,}/{total:,}] {origin.name} → {destination.name} | "
                      f"{choice[0]} {choice[1]} | {TARGET} {len(records)}행 {message}", flush=True)
        if not completed.issubset(choices):
            raise CollectionError("재개한 노선의 차량 목록이 기존 조회 기록과 달라 중단합니다.")
        with db:
            db.execute("UPDATE routes SET choices=?,status=? WHERE pair_index=?",
                       (json.dumps(choices, ensure_ascii=False),
                        "complete" if choices else "no_supported_vehicle", i))
        return "resumed" if completed else ("fresh" if choices else "empty")

    async def collect_route(market, i, origin, destination):
        if db.execute("SELECT 1 FROM route_issues WHERE pair_index=?", (i,)).fetchone():
            return "skip"
        try:
            if origin.code.startswith("JE") and destination.code.startswith("JE"):
                raise RouteUnavailable("제주도 내 온라인 조회 제외")
            try:
                return await attempt_route(market, i, origin, destination)
            except FormClosed:
                await market.open()
                return await attempt_route(market, i, origin, destination)
            except (CollectionError, asyncio.CancelledError):
                raise
            except Exception:
                # A dialog can arrive between checking the page and using a locator.
                market.gate.check()
                if not isinstance(market, MarketPage) or not await market.dismiss_notices():
                    raise
                await market.open()
                return await attempt_route(market, i, origin, destination)
        except RouteUnavailable as exc:
            market.gate.check()
            with db:
                db.execute("INSERT OR IGNORE INTO route_issues VALUES(?,?,?,?,?)",
                           (i, origin.code, destination.code, str(exc), current_utc()))
            print(f"[노선 제외 {i+1}] {origin.name} → {destination.name} | {exc}", flush=True)
            if isinstance(market, MarketPage) and not await market.dialog.is_visible():
                await market.open()
            return "skip"

    while index < total and advanced < route_limit and attempted < limit:
        if getattr(args, "monday", False):
            now = datetime.now(KST)
            if now >= STOP_AT:
                print("월요일 수집 마감입니다. 저장한 결과를 유지합니다.", flush=True)
                return
            if pairs is not None and not next_stage_fits(db, index, len(markets), now):
                print(f"최근 속도로 다음 거점의 왕복 노선을 오전 11시 45분까지 마치기 어렵습니다. "
                      f"{prefix_size(index)}곳까지 처리하고 마칩니다. 주소 제외 및 빈 결과는 상태를 확인하세요.",
                      flush=True)
                return
        count = min(len(markets), total-index, route_limit-advanced, limit-attempted)
        if pairs is not None and index % 2:
            count = 1  # Restore the outbound/return alignment after a one-tab run.
        batch = range(index, index + count)
        previous = attempted
        start = time.monotonic()
        results = await together(*(collect_route(m, i, *(pairs[i] if pairs is not None else pair_at(places, i)))
                                   for m, i in zip(markets, batch)))
        duration = time.monotonic() - start
        # Later routes can finish first. Never move the cursor past a pending one.
        n = results.index("pending") if "pending" in results else count
        skipped = results[:n].count("skip")
        with db:
            if all(r == "fresh" for r in results) and count == len(markets):
                db.executemany("INSERT OR REPLACE INTO timings VALUES(?,?)",
                               [(i, duration/count) for i in batch])
            index += n
            advanced += n - skipped
            db.execute("UPDATE run SET next_pair=?,skipped_pairs=skipped_pairs+? WHERE id=1", (index, skipped))
        if n < count:
            return
        if skipped != n:
            print(f"진행 {index:,}/{total:,} | 이번 {count}개 노선 {duration:.1f}초 | 조회 {attempted-previous}회 | "
                  f"제외 {skipped}개 | 재개한 노선 {results.count('resumed')}개", flush=True)
            show_eta(db, total-index)


async def browser_run(db, places, args):
    from playwright.async_api import TimeoutError as PlaywrightTimeout, expect, async_playwright
    async with async_playwright() as playwright:
        options = {} if args.channel == "chromium" else {"channel": args.channel}
        browser = await playwright.chromium.launch(headless=not args.headed, **options)
        gate = SubmissionGate(args.delay)
        try:
            timeout_ms = int(args.timeout * 1000)
            tabs = min(args.tabs, args.max_routes or args.tabs, args.max_quotes or args.tabs, pair_count(places))
            markets = []
            # Give each page a foreground window. An inactive tab in the same
            # window can throttle the animation frames Playwright needs to click.
            for _ in range(tabs):
                page = await browser.new_page(locale="ko-KR", timezone_id="Asia/Seoul",
                                              viewport={"width": 1440, "height": 1000})
                page.set_default_timeout(timeout_ms)
                markets.append(MarketPage(page, expect, gate, timeout_ms))
            print(f"브라우저 화면 {tabs}개 | 전체 조회 간격 최소 {args.delay:g}초", flush=True)
            retries = 2 if args.all and args.max_routes is None else 0
            for attempt in range(retries + 1):
                try:
                    for market in markets:
                        gate.check()
                        await market.open()
                    await run_collection(db, markets, places, args)
                    break
                except PlaywrightTimeout:
                    gate.check()
                    if attempt >= retries:
                        raise
                    pause = 30 * (attempt + 1)
                    print(f"화면 응답 지연으로 {pause}초 후 미완료 지점에서 재개합니다.", flush=True)
                    await asyncio.sleep(pause)
        except Exception:
            gate.check()
            raise
        finally:
            await browser.close()


async def timed_run(db, places, args):
    if not args.monday:
        return await browser_run(db, places, args)
    # Recheck wall time after laptop sleep. Don't leave a browser task running at cutoff.
    if datetime.now(KST) >= STOP_AT:
        print("월요일 수집 마감이 지났습니다. 저장된 결과만 내보냅니다.")
        return
    task = asyncio.create_task(browser_run(db, places, args))
    try:
        while not task.done():
            left = (STOP_AT - datetime.now(KST)).total_seconds()
            if left <= 0:
                print("오전 11시 55분 수집 종료. 미완료 차량은 이후 재개할 수 있습니다.", flush=True)
                return
            await asyncio.wait([task], timeout=min(left, 15))
        return await task
    finally:
        if not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


def show_eta(db, remaining):
    if not remaining or not db.execute("SELECT 1 FROM sqlite_master WHERE name='timings'").fetchone():
        return
    n, seconds = db.execute("SELECT COUNT(*), AVG(seconds) FROM "
                            "(SELECT seconds FROM timings ORDER BY pair_index DESC LIMIT 120)").fetchone()
    if n:
        finish = datetime.now(KST) + timedelta(seconds=seconds * remaining)
        print(f"최근 {n:,}개 노선 방향당 평균 {seconds:.1f}초 | 계획 전체를 계속 실행 시 예상 종료 "
              f"{finish:%Y-%m-%d %H:%M} 한국시간", flush=True)


def show_status(db):
    row = db.execute("SELECT next_pair,total_pairs,skipped_pairs FROM run WHERE id=1").fetchone()
    if row is None:
        raise CollectionError("수집 실행 정보가 없는 DB입니다.")
    processed, total, skipped = row
    print(f"노선 진행 위치 {processed:,}/{total:,} | 제외 처리 {skipped:,}", flush=True)
    if total == 77 * 76:
        if processed < BASE*(BASE-1):
            print(f"기존 {BASE}곳 처리 중 | 이후 최대 33곳 추가")
        else:
            print(f"양방향 노선 처리 단계 {prefix_size(processed)}곳 / 77곳 (주소 제외·운임 없음 포함)")
    has_issues = db.execute("SELECT 1 FROM sqlite_master WHERE name='route_issues'").fetchone()
    where = "WHERE pair_index NOT IN (SELECT pair_index FROM route_issues)" if has_issues else ""
    print("노선 상태", dict(db.execute(f"SELECT status, COUNT(*) FROM routes {where} GROUP BY status")))
    if has_issues:
        for i, reason in db.execute("SELECT pair_index,reason FROM route_issues ORDER BY pair_index DESC LIMIT 10"):
            print(f"노선 제외 {i+1}번 | {reason}")
    print("차량 조회 상태", dict(db.execute("SELECT status, COUNT(*) FROM quotes GROUP BY status")))
    mismatch = db.execute(
        "SELECT COUNT(*) FROM quotes WHERE status='no_data' AND message LIKE ?",
        (f"{TARGET} 운임 범위 불일치 |%",)
    ).fetchone()[0]
    if mismatch:
        print(f"운임 범위 불일치 {mismatch:,}건 (no_data에 포함, 학습용 CSV 제외)")
    print(f"저장된 월별 운임 {db.execute('SELECT COUNT(*) FROM rates').fetchone()[0]:,}행")
    print("기준월별 행 수", dict(db.execute("SELECT month, COUNT(*) FROM rates GROUP BY month")))
    show_eta(db, total - processed)
    no_address = db.execute("SELECT COUNT(*) FROM localities WHERE address=''").fetchone()[0]
    if no_address:
        print(f"도로명주소 빈 센터 {no_address:,}개")
    for code, message in db.execute("SELECT code,message FROM address_issues ORDER BY code"):
        print(f"사이트 주소 확인 필요 {code} | {message}")


def route_fields(a, b):
    return (f"{a}>{b}", "-".join(sorted([a, b])), int(is_crossing(a, b)))


def export_routes(places, path):
    """Write a fresh distance template without overwriting previous work."""
    if path.exists():
        raise CollectionError("기존 거리 입력 파일을 보호합니다. 다른 --out 파일명을 지정하세요.")
    pairs = (schedule(places) if len(places) <= 200 else
             (pair_at(places, i) for i in range(pair_count(places))))
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["조회순서", *HEADERS[:3], *HEADERS[4:7], *HEADERS[16:]])
        for i, (a, b) in enumerate(pairs, 1):
            writer.writerow([i, a.code, a.name, a.address, b.code, b.name, b.address,
                             a.lat, a.lon, a.products, b.lat, b.lon, b.products,
                             straight_km(a.lat, a.lon, b.lat, b.lon), *route_fields(a.code, b.code), ""])
    print(f"도로거리 입력용 노선 {pair_count(places):,}개 | {path.resolve()}")


def distance_map(db, path):
    addresses = dict(db.execute("SELECT code,address FROM localities"))
    result = {}
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if not {HEADERS[i] for i in (0, 2, 4, 6, -1)}.issubset(reader.fieldnames or []):
            raise CollectionError("거리 CSV의 출발·도착 센터ID, 도로명주소, 도로거리km 열을 확인하세요.")
        for line, row in enumerate(reader, 2):
            key = (row[HEADERS[0]], row[HEADERS[4]])
            if key in result or key[0] == key[1] or any(
                code not in addresses or addresses[code] != row[col] for code, col in zip(key, (HEADERS[2], HEADERS[6]))
            ):
                raise CollectionError(f"거리 CSV {line}행의 중복 노선 또는 주소·코드를 확인하세요.")
            value = (row["도로거리km"] or "").strip()
            if value:
                try:
                    km = float(value)
                except ValueError as error:
                    raise CollectionError(f"거리 CSV {line}행에 km 숫자를 입력하세요.") from error
                if not math.isfinite(km) or km <= 0:
                    raise CollectionError(f"거리 CSV {line}행에 양의 km를 입력하세요.")
                value = km
            result[key] = value
    return result


def export_rates(db, path: Path, db_path: Path, distances=None):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='centers'").fetchone():
        raise CollectionError("APC 전용 DB를 선택하세요.")
    source = db.execute("SELECT input_path FROM run WHERE id=1").fetchone()
    if (source is None or path.resolve() in {db_path.resolve(), Path(source[0]).resolve()}
            or (distances and path.resolve() == distances.resolve())):
        raise CollectionError("수집 DB 또는 입력 CSV를 출력 파일로 덮어쓸 수 없습니다.")
    km = distance_map(db, distances) if distances else {}
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False, newline="", encoding="utf-8-sig") as f:
            temp_path = Path(f.name)
            writer = csv.writer(f)
            writer.writerow(HEADERS)
            query = """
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
            count = matched = 0
            for row in db.execute(query, (TARGET,)):
                key = row[0], row[4]
                value = km.get(key, "")
                matched += bool(value)
                distance = straight_km(row[15], row[16], row[18], row[19])
                writer.writerow((*row[:15], "카고링크 시장운임 예상값", *row[15:], distance,
                                 *route_fields(*key), value))
                count += 1
        os.replace(temp_path, path)
    finally:
        if temp_path and temp_path.exists():
            temp_path.unlink()
    print(f"{count:,}행 저장 | {path.resolve()}")
    if distances:
        print(f"거리 연결 {matched:,}행 | 거리 미입력 {count-matched:,}행")


def parser():
    cli = argparse.ArgumentParser(description="카고링크 시장운임을 공개 화면에서 조회하고 SQLite에 기록합니다.")
    cli.add_argument("--csv", type=Path, default=DEFAULT_CSV)
    cli.add_argument("--db", type=Path, default=Path("apc77_202611.sqlite3"))
    cli.add_argument("--codes", type=lambda value: [part.strip() for part in value.split(",")],
                     metavar="센터ID,센터ID", help="지정한 센터끼리 양방향 조회")
    commands = cli.add_subparsers(dest="command", required=True)
    commands.add_parser("plan", help="사이트 요청 없이 노선 규모 확인")
    routes = commands.add_parser("routes", help="도로거리 입력용 노선 CSV 생성")
    routes.add_argument("--out", type=Path, default=Path("apc_routes_202611.csv"))
    collect = commands.add_parser("collect", help="시장운임 조회 시작 또는 재개")
    budget = collect.add_mutually_exclusive_group()
    budget.add_argument("--max-quotes", type=int, help="이번 실행의 차량 조회 횟수 상한. 기본 10")
    budget.add_argument("--all", action="store_true", help="이번 실행의 조회 횟수·노선 수 상한 해제")
    collect.add_argument("--max-routes", type=int, help="이번 실행에서 완료할 노선 수 상한. 기본 20")
    collect.add_argument("--tabs", type=int, choices=(1,2), default=1, help="동시에 처리할 노선 수. 1 또는 2")
    collect.add_argument("--delay", type=float, default=3.0, help="주소·운임 조회 사이 최소 초. 기본 3")
    collect.add_argument("--timeout", type=float, default=35.0, help="화면 응답 대기 초. 기본 35")
    collect.add_argument("--channel", choices=("chrome", "msedge", "chromium"), default="chrome")
    collect.add_argument("--headed", action="store_true", help="브라우저 창 열기")
    collect.add_argument("--monday", action="store_true", help="2026-12-28 오전까지 가능한 거점만 순차 추가")
    commands.add_parser("status", help="저장된 DB 진행 및 주소 제외 사유 확인")
    export = commands.add_parser("export", help="월별 운임을 UTF-8 BOM CSV로 내보내기")
    export.add_argument("--out", type=Path, default=Path("apc_rates_202611.csv"))
    export.add_argument("--distances", type=Path, help="도로거리km를 입력한 노선 CSV")
    return cli


def main():
    args = parser().parse_args()
    if args.command in {"status", "export"}:
        if not args.db.is_file():
            raise CollectionError(f"DB를 찾지 못했습니다. {args.db}")
        with closing(sqlite3.connect(args.db.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            if args.command == "status":
                show_status(db)
            else:
                export_rates(db, args.out, args.db, args.distances)
        return
    all_places = read_input(args.csv, args.codes)
    places = [place for place in all_places if place.address]
    if args.command == "plan":
        if use_alternates(places):
            print("제주↔제주 2개 방향을 동충주농협↔해도지영농조합법인으로 대체합니다. 제주↔내륙 유지")
        print(f"APC 주소 {len(places):,}곳 | 좌표 포함 {sum(bool(p.lat) for p in places)}곳 | 양방향 노선 {pair_count(places):,}개")
        total = pair_count(places)
        print(f"{TARGET}만 수집 | 노선당 30~32개 차량 가정 시 {total*30:,}~{total*32:,}회 조회")
        if BASE < len(places) <= 200:
            print(f"첫 {BASE}곳 처리 후 한 곳씩 기존 거점과 왕복 연결합니다.")
        if total and datetime.now(KST) < GOAL:
            print("월요일 모드 기준 12월 28일 오전 11시 45분까지 완료 가능한 거점을 추가하고 "
                  "11시 55분까지 수집합니다.")
        print("같은 주소는 제외합니다. 실제 지원 차량은 노선마다 화면에서 확인합니다.")
        return
    if len(places) < 2:
        raise CollectionError("도로명주소가 있는 센터가 두 곳 이상 필요합니다.")
    if args.command == "routes":
        export_routes(places, args.out)
        return
    if not (1 <= args.delay < float("inf") and 5 <= args.timeout < float("inf")):
        raise CollectionError("--delay는 1초 이상, --timeout은 5초 이상이어야 합니다.")
    if any(n is not None and n < 1 for n in (args.max_quotes, args.max_routes)):
        raise CollectionError("조회 및 노선 상한은 각각 1 이상이어야 합니다.")
    try:
        import playwright.async_api
    except ImportError as exc:
        raise CollectionError('Playwright 설치가 필요합니다. python -m pip install "playwright>=1.51,<2"') from exc
    with writer_lock(args.db), closing(sqlite3.connect(args.db)) as db:
        initialize(db, args, all_places, places)
        try:
            if db.execute("SELECT next_pair < total_pairs FROM run").fetchone()[0]:
                asyncio.run(timed_run(db, places, args))
        finally:
            show_status(db)


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    try:
        main()
    except KeyboardInterrupt:
        print("중단했습니다. 같은 입력과 DB로 다시 실행하면 재개됩니다.", file=sys.stderr)
        sys.exit(130)
    except Exception as error:
        print(f"수집 중단 | {error}", file=sys.stderr)
        sys.exit(1)
