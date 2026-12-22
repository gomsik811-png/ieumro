"""지정된 APC 원본을 검증하고 공개용 CSV를 만든다."""

import argparse
import csv
import hashlib
import io
import sys
from collections import Counter
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from itertools import zip_longest
from pathlib import Path
from zipfile import ZipFile

SHA256 = "39c522e50288558faa3edaa828d1fcda2a7865072c465f032f4532b0da561656"
FIELDS = ("source_row", "name", "address", "address_type", "lat", "lon",
          "items", "as_of", "qa", "source")
REGION_TYPOS = {"진북특별자치도", "강원측별자치도"}


@dataclass
class Record:
    public: dict[str, str]
    raw_name: str
    raw_address: str


def clean(value: str) -> str:
    return " ".join(value.split())


def check_coordinate(value: str, lower: int, upper: int, label: str, key: str):
    if not value:
        return
    try:
        number = Decimal(value)
        if not number.is_finite():
            raise InvalidOperation
    except InvalidOperation:
        raise ValueError(f"{key} {label} 숫자 오류") from None
    if not lower <= number <= upper:
        print(f"{key} {label} 범위 이탈: {value} ({lower}~{upper})", file=sys.stderr)


def screen(stream) -> list[Record]:
    records = []
    for index, row in enumerate(csv.DictReader(stream), 1):
        key = f"APC-{index:03d}"
        road = row["소재지도로명주소"]
        use_road = bool(road.strip())
        address = road if use_road else row["소재지지번주소"]
        name = row["유통센터명"]
        if not name.strip() or not address.strip():
            raise ValueError(f"{key} 필수 이름 또는 주소 누락")
        lat, lon = row["위도"].strip(), row["경도"].strip()
        check_coordinate(lat, 33, 39, "위도", key)
        check_coordinate(lon, 124, 132, "경도", key)
        public = dict(source_row=key, name=clean(name), address=clean(address),
                      address_type="ROAD" if use_road else "LOT", lat=lat, lon=lon,
                      items=row["주요품목명"].strip(), as_of=row["데이터기준일자"].strip(),
                      qa="", source="APC")
        records.append(Record(public, name, address))

    counts = Counter(r.public["address"] for r in records)
    for record in records:
        row = record.public
        flags = []
        if not (row["lat"] and row["lon"]):
            flags.append("NO_COORD")
        if counts[row["address"]] > 1:
            flags.append("SHARED_ADDRESS")
        if row["address"].split()[0] in REGION_TYPOS:
            flags.append("CHECK_REGION")
        row["qa"] = "|".join(flags) or "PREVIEW"
    return records


def read_original(path: Path) -> list[Record]:
    # 검사한 바이트를 그대로 해석해 검사 후 파일 교체의 영향을 받지 않는다.
    raw = path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if digest != SHA256:
        raise ValueError(f"원본 SHA-256 불일치로 중단합니다. 기준 {SHA256}, 실제 {digest}")
    return screen(io.StringIO(raw.decode("cp949"), newline=""))


def summary(records: list[Record]) -> dict[str, int]:
    rows = [r.public for r in records]
    flags = Counter(flag for row in rows for flag in row["qa"].split("|"))
    return {
        "전체": len(rows), "좌표 있음": len(rows) - flags["NO_COORD"],
        "NO_COORD": flags["NO_COORD"], "SHARED_ADDRESS": flags["SHARED_ADDRESS"],
        "좌표 누락·주소 공유 중복": sum("NO_COORD" in r["qa"] and "SHARED_ADDRESS" in r["qa"]
                               for r in rows),
        "CHECK_REGION": flags["CHECK_REGION"], "PREVIEW": flags["PREVIEW"],
    }


def write_csv(records: list[Record], path: Path):
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(r.public for r in records)


def compare(output: Path, archive: Path) -> int:
    """헤더, 순서, 열 수와 문자열을 모두 대조한다. 좌표의 끝자리 0도 구별한다."""
    with ZipFile(archive) as zipped:
        reference = zipped.read("apc_screened.csv").decode("utf-8-sig")
    differences = 0
    with output.open(encoding="utf-8-sig", newline="") as stream:
        expected = csv.reader(io.StringIO(reference, newline=""))
        for index, (a, b) in enumerate(zip_longest(expected, csv.reader(stream))):
            for col, (old, new) in enumerate(zip_longest(a or [], b or [])):
                if old != new:
                    label = FIELDS[col] if col < len(FIELDS) else f"추가 열 {col + 1}"
                    print(f"행 {index} {label}: ZIP {old!r}, 생성 {new!r}", file=sys.stderr)
                    differences += 1
    return differences


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("original", type=Path, help="CP949 원본 CSV")
    parser.add_argument("-o", "--output", type=Path, default=Path(__file__).with_name("apc_screened.csv"))
    parser.add_argument("--compare", type=Path, help="대조할 화물매칭_시연자료.zip")
    args = parser.parse_args()
    records = read_original(args.original)
    if args.output.exists() and any(args.output.samefile(p) for p in
                                    (args.original, args.compare) if p):
        parser.error("입력 파일을 출력 경로로 사용할 수 없습니다.")
    write_csv(records, args.output)
    print(", ".join(f"{k} {v}" for k, v in summary(records).items()))
    if args.compare:
        differences = compare(args.output, args.compare)
        print(f"ZIP 대조 결과: 차이 {differences}셀")
        if differences:
            raise SystemExit(1)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError) as error:
        raise SystemExit(str(error)) from None
