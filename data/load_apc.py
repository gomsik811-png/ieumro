"""검증된 APC 원본을 freight 스키마에 한 트랜잭션으로 적재한다."""

import argparse
import os
from datetime import date, datetime
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

import psycopg
from psycopg import sql

from preprocess_apc import SHA256, Record, read_original

DEMO = {"APC-208": "YI", "APC-262": "HS", "APC-333": "BS", "APC-156": "GN"}
TITLE = "지자체 전국농산물산지유통센터(APC)표준데이터"
URL = "https://www.data.go.kr/data/15114142/standard.do?recommendDataYn=Y"
FILENAME = "전국농산물산지유통센터_APC_표준데이터.csv"


def insert_or_check(conn, table, **values):
    """첫 열은 기본 키. 고유 키가 충돌하면 모든 적재 대상 열이 같아야 한다."""
    key = next(iter(values))
    target = sql.Identifier("freight", table)
    columns = sql.SQL(", ").join(map(sql.Identifier, values))
    query = sql.SQL("INSERT INTO {} ({}) VALUES ({}) ON CONFLICT DO NOTHING").format(
        target, columns, sql.SQL(", ").join([sql.Placeholder()] * len(values)))
    if conn.execute(query, tuple(values.values())).rowcount:
        return True
    query = sql.SQL("SELECT {} FROM {} WHERE {} = %s FOR UPDATE").format(
        columns, target, sql.Identifier(key))
    existing = conn.execute(query, (values[key],)).fetchone()
    if existing != tuple(values.values()):
        fields = [k for k, v in zip(values, existing or ()) if values[k] != v]
        detail = ", ".join(fields) or "다른 고유 키"
        raise ValueError(f"{table} {values[key]} 기존 값 충돌 ({detail}), 적재 취소")
    return False


def coordinate(value: str) -> Decimal:
    # PostgreSQL numeric(9,6)의 반올림과 일치시킨다.
    return Decimal(value).quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)


def load(conn, records: list[Record], collected_at: datetime):
    if collected_at.utcoffset() is None:
        raise ValueError("수집 시각에 시간대가 필요합니다.")
    hubs = links = 0
    skipped = []
    with conn.transaction():
        insert_or_check(conn, "sources", source_id="APC", title=TITLE,
                        snapshot_id=SHA256, collected_at=collected_at, url=URL,
                        original_filename=FILENAME, sha256=SHA256)
        for record in records:
            row = record.public
            key = row["source_row"]
            hub = DEMO.get(key, key)
            if key in DEMO:
                if not conn.execute(
                    "SELECT 1 FROM freight.hubs WHERE hub_id = %s FOR KEY SHARE", (hub,)
                ).fetchone():
                    skipped.append(f"{key} → {hub}")
                    continue
            else:
                paired = bool(row["lat"] and row["lon"])
                hubs += insert_or_check(
                    conn, "hubs", hub_id=hub, hub_type="APC", data_mode="PUBLIC",
                    name=row["name"], address=row["address"], items=row["items"] or None,
                    lat=coordinate(row["lat"]) if paired else None,
                    lon=coordinate(row["lon"]) if paired else None,
                    coordinate_status="CANDIDATE" if paired else "MISSING",
                    coordinate_source_id="APC" if paired else None,
                    cold_support_status="UNKNOWN", access_status="UNKNOWN",
                )
            links += insert_or_check(
                conn, "hub_sources", hub_source_id=key, hub_id=hub, source_id="APC",
                raw_name=record.raw_name, raw_address=record.raw_address, source_row=key,
                as_of=date.fromisoformat(row["as_of"]) if row["as_of"] else None,
            )
    return hubs, links, skipped


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("original", type=Path, help="공백 정리 전 CP949 원본 CSV")
    parser.add_argument("--collected-at", type=datetime.fromisoformat, required=True,
                        help="확인된 수집 시각 (ISO 8601, 시간대 포함)")
    args = parser.parse_args()
    records = read_original(args.original)
    if args.collected_at.utcoffset() is None:
        parser.error("--collected-at에 시간대 오프셋이 필요합니다.")
    for name in ("PGHOST", "PGDATABASE", "PGUSER"):
        if not os.environ.get(name):
            parser.error(f"{name} 환경 변수를 지정하세요.")
    with psycopg.connect() as conn:
        hubs, links, skipped = load(conn, records, args.collected_at)
    print(f"새 거점 {hubs}건, 새 출처 연결 {links}건, 건너뜀 {len(skipped)}건")
    for item in skipped:
        print(f"시연 거점 없음: {item}")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, psycopg.Error) as error:
        raise SystemExit(str(error)) from None
