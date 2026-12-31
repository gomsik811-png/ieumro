# APC 공공데이터 전처리와 적재

2026-12-14 시연 자료에 사용한 전국농산물산지유통센터(APC) 363행을 재현한다.
저장소 최상위에서 실행한다. 원본에는 전화번호가 있으므로 저장소 밖에 보관한다.
`data/.gitignore`는 이 폴더의 CSV와 파이썬 캐시를 제외한다.

## 실행 전 주의사항

- 거점 목록 API는 모든 거점을 반환한다. 시연 거점 6개가 있는 DB에 적재하면 화물 등록 화면에 **365개**가 나온다. 등록 가능한 구간은 [용인 → 화성, 대전 → 부산, 광주 북구 → 강릉 3개](../backend/dispatch/lanes.py)뿐이다.
- 백엔드의 [`seed_demo --reset`](../backend/dispatch/management/commands/seed_demo.py)은 APC 거점이 있으면 멈춘다. `--delete-public`을 붙이면 거점과 출처까지 삭제하므로, 초기화한 뒤 APC를 다시 적재한다.

## 전처리와 대조

Python 3.10 이상에서 표준 라이브러리만 사용한다. 아래 경로를 원본 위치로 바꾼다.

```bash
export APC_ORIGINAL="$HOME/Downloads/전국농산물산지유통센터_APC_표준데이터.csv"
python3 data/preprocess_apc.py "$APC_ORIGINAL" \
  -o data/apc_screened.csv --compare docs/화물매칭_시연자료.zip
```

두 실행 파일 모두 읽은 바이트의 SHA-256이
`39c522e50288558faa3edaa828d1fcda2a7865072c465f032f4532b0da561656`와 다르면
기준값과 실제 값을 알리고 출력이나 DB 연결 전에 중단한다.

1. CP949 원본에서 헤더를 제외하고 순서대로 `APC-001`부터 번호를 부여한다. 도로명주소(`ROAD`)가 비어 있으면 지번주소(`LOT`)를 선택한다.
2. 이름과 주소는 앞뒤 공백을 제거하고 연속 공백을 한 칸으로 줄인다. 품목의 내부 공백과 좌표 문자열의 소수점 끝자리 0은 유지한다. 전화번호, 관리기관 등은 내보내지 않는다.
3. 위도 또는 경도 누락은 `NO_COORD`, 정리한 주소가 같은 모든 행은 `SHARED_ADDRESS`, 주소 첫 단어가 진북특별자치도 또는 강원측별자치도이면 `CHECK_REGION`을 붙인다. 이 순서로 `|`로 연결하며 해당 사항이 없으면 `PREVIEW`다. 오타를 교정하거나 주소가 같은 거점을 합치지 않는다.
4. 위도 33~39, 경도 124~132 밖의 값은 행 번호와 함께 표준 오류에 보고한다. 좌표를 추정하거나 보완하지 않는다.
5. UTF-8 BOM CSV로 쓴다. `--compare`는 ZIP의 `apc_screened.csv`와 헤더, 순서, 각 셀의 문자열을 비교한다. 차이가 있으면 행과 열, 두 값을 출력하고 종료 코드 1을 반환한다.

### 원본 검증 결과

| 항목 | 기대 | 실제 |
| --- | ---: | ---: |
| 전체 | 363 | 363 |
| 좌표 쌍 있음 | 274 | 274 |
| NO_COORD | 89 | 89 |
| SHARED_ADDRESS | 62 | 62 |
| NO_COORD와 SHARED_ADDRESS 동시 해당 | 24 | 24 |
| CHECK_REGION | 2 | 2 |
| PREVIEW | 234 | 234 |

도로명 360건, 지번 3건, 좌표 범위 이탈 0건이다. 헤더와 데이터 3,630셀 모두 일치했고 파일 바이트도 같았다.
시설과 좌표의 실제 일치 여부, 영업 여부, 화물차 출입구와 진입 가능 여부, 냉장 취급 여부는 확인하지 않았다.

## DB 적재

[설치 SQL](../docs/freight_matching_postgis.sql)로 `freight` 스키마를 준비한 **별도 개발 DB**에서 실행한다.
접속 대상은 환경 변수로만 지정한다. `PGHOST`, `PGDATABASE`, `PGUSER`는 필수이고 필요하면 `PGPORT`, `PGPASSFILE` 등을 지정한다.
원본 이름과 주소를 보존하기 위해 전처리 결과가 아닌 원본 CSV를 읽는다.

```bash
python3 -m pip install 'psycopg[binary]>=3,<4'
export PGHOST=/path/to/private/socket PGDATABASE=ieumro_dev PGUSER=ieumro_dev
read -r -p "확인한 수집 시각(YYYY-MM-DDTHH:MM:SS+09:00) " COLLECTED_AT
python3 data/load_apc.py "$APC_ORIGINAL" --collected-at "$COLLECTED_AT"
```

- `sources`의 ID는 `APC`이고 제목과 URL은 ZIP의 `sources.csv`를 따른다. 원본 파일명과 SHA-256을 기록하고, 동일한 파일을 식별하도록 SHA-256 전체를 `snapshot_id`로도 쓴다. 실제 수집 시각은 자료에서 확인되지 않아 시간대가 포함된 인자로 받는다. 행별 기준일이나 시연 자료 작성일로 대체하지 않는다.
- 신규 `hubs`는 원본 순번을 ID로 사용하며 유형은 `APC`, 데이터 구분은 `PUBLIC`이다. 좌표 쌍이 있으면 DB의 소수점 6자리 정밀도로 저장하고 `CANDIDATE`와 출처 `APC`를 기록한다. 하나라도 없으면 두 좌표와 좌표 출처를 NULL로 두고 `MISSING`으로 표시한다. 출입과 냉장 상태는 `UNKNOWN`이다.
- `hub_sources`에 공백 정리 전 이름과 선택한 주소, 원본 순번, 데이터기준일을 기록한다. `APC-208 → YI`, `APC-262 → HS`, `APC-333 → BS`, `APC-156 → GN`은 기존 거점에 출처만 연결한다. 해당 거점이 없으면 그 행을 건너뛰고 보고한다.
- 모든 쓰기는 한 트랜잭션이다. 기존 행의 적재 대상 값이 같으면 유지한다. 값이 다르거나 고유 키가 다른 행과 충돌하면 전체를 취소한다. 재실행 시 동일한 수집 시각을 사용한다.

| 초기 상태 | 새 거점 | 새 출처 연결 | 건너뜀 | 재실행 시 추가 |
| --- | ---: | ---: | ---: | ---: |
| 시연 거점 4개 있음 | 359 | 363 | 0 | 0 |
| 시연 거점 없음 | 359 | 359 | 4 | 0 |

두 경우 모두 APC 출처는 1건이다. 시연 거점 4개를 제외한 신규 거점 중 좌표 후보는 270개, 좌표 누락은 89개다.

## 시험

Linux에서 PostgreSQL 서버 도구(`pg_config`, `initdb`, `pg_ctl`), PostGIS, btree_gist와 psycopg 3이 필요하다.
일반 사용자로 실행한다. DB 시험은 기존 접속 환경을 제외하고 임시 디렉터리에 새 클러스터를 만든다.
TCP를 끄고 전용 Unix 소켓으로만 접속해 설치 SQL을 실행한다. 시험 후 서버와 임시 데이터를 정리한다.

```bash
# 가상 CSV만 사용. 원본을 요구하는 시험 3개는 생략한다.
env -u APC_ORIGINAL python3 -m unittest discover -s data -v

# 위에서 지정한 원본으로 전체 대조와 실제 363행 적재까지 확인한다.
python3 -m unittest discover -s data -v

# 별도 브랜치의 설치 SQL로 확인할 때
APC_TEST_SQL=/path/to/other/docs/freight_matching_postgis.sql \
  python3 -m unittest discover -s data -v
```

`origin/main`의 `6e827a5`와 `origin/docs/승민-db_v0.5`의 `1de2180`에서 각각 설치 SQL을 확인했다.
두 버전 모두 임시 PostgreSQL 16 + PostGIS에서 전체 12개 시험이 통과했다.
가상 CSV만으로도 전처리, 시연 거점 연결, 재실행, 기존 값 충돌 및 DB 제약 위반 시 전체 취소를 시험할 수 있다.
시험에서 사용한 가상 수집 시각은 실제 적재에 쓰지 않는다.
