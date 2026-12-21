# 1042번으로 검증한 추천 입출력

**김명현 · 2026-12-17 · WBS 3.1**  [규격서](../docs/추천_입출력_규격.md) · [입력](fixtures/io_v1/1042.input.json) · [기대 출력](fixtures/io_v1/1042.output.json) · [시간대별 비교](fixtures/io_v1/slots.json)

팀 검토에는 [검토화면.html](fixtures/io_v1/검토화면.html)을 내려받아 브라우저에서 연다. 인터넷이나 별도 서버가 필요 없다. 왼쪽에서 1042번의 10시, 10시 30분, 11시, H 추가 순으로 비교한다. 입력과 출력 원문은 화면 아래에서 열 수 있다. 정해진 가상 사례를 재생하며 실제 제안을 발송하지 않는다.

## 같은 11시에 왜 2명과 3명이 나오는가

[공유 시연 자료](../docs/화물매칭_시연자료.zip)의 가상 기사 8명을 각 시각에 대입했다. 기사 승인과 수신은 켜짐, 상태는 빈 차, 운행 겹침은 없음으로 설정했다. ID는 원본 키에서 파생했고 평가 시각은 한국 시각 07시로 고정했다. 기사 H는 시나리오 2-1에만 추가했다.

| 요청 | 상차 | 예상 기사 | 실행 결과 |
|---|---|---|---|
| 1041 용인 → 화성 | 09시 | D3 | D3 |
| 1042 대전 → 부산 | 10시 | 없음 | 없음 |
| 1042 | 10시 30분 | A | A |
| 1042 | 11시 | A, B | 둘 다 통과. 점수순 B, A |
| 1043 광주 북구 → 강릉 | 13시, 13시 30분, 14시 | 세 시각 모두 없음 | 세 시각 모두 없음 |

**7개 시간대에서 후보 수와 기사 ID 집합이 모두 일치했다.** 원본 CSV 세 개는 읽기만 했고, ZIP에 포함된 판정 코드는 실행하지 않았다.

## H 추가 시연과 저장 결과

냉장 800kg, 1042번 2차수, 평가 10시 15분, 상차 11시, 하차 15시다. 기사 A~E와 가상의 H를 넣어 총 6명을 평가했다. 입력과 출력 파일의 시각이 기준이며, 아래 초는 평가 1초 뒤인 10시 15분 1초의 발송 시각부터 잰다.

| 기사 | 판정 | 제안과 응답 |
|---|---|---|
| B | 91.5점 A등급 | 0초 공개, A 확정 후 마감. 뒤늦게 수락하면 `TAKEN` |
| A | 67.3점 B등급 | 59초 `NOT_OPEN`, 60초 조회 가능, 80초 수락. 재수락은 기존 배차 ID 반환 |
| H | 29.8점 C등급 | 180초 공개 예정. 80초에 마감되어 한 번도 표시되지 않음 |
| C | `TOO_LATE` | 근무 종료보다 70분 늦어 제외 |
| D | `TYPE` | 일반 차량이라 제외 |
| E | `CAPACITY` | 500kg 한도 초과로 제외 |

원본 SQL v0.4를 메모리 DB에 설치했다. Python 함수가 계산한 후보 6건을 저장하고 재조회해 모든 전달 필드를 대조했다. 제안 3건, 공개 2건, 운행·확정 배차·계약서 각 1건이 남았다. 계약서의 차수 2, 상차 11시, 운임 312,000원도 일치했다.

학습 조회에는 A의 수락(label 1)만 남았다. 응답 시간은 공개 후 20초, 선호는 false, km당 운임은 1,200원이다. DB 시험에서 요청 주행 거리 260km를 별도 지정했다. B와 H는 다른 기사에게 배차돼 마감된 건으로 처리했다.

## 결정 과정과 재검증

| 비교한 방식 | 확인한 문제 | 적용한 방법 |
|---|---|---|
| 서버가 계산한 여유 한 값만 전달 | 예약까지 10분, 근무 종료까지 150분일 때 B의 예약 점수가 58.2점에서 76.5점으로 바뀜 | 시각을 전달받아 점수용 여유와 학습용 여유를 분리 |
| 모델이 모든 운행 기록과 개인정보까지 조회 | 서버와 접근 권한·상태 판단이 중복됨 | 서버가 상태·겹침을 계산하고 함수가 전달받은 근무와 시각을 판정 |
| 조회가 끝날 때 공개 시각을 미리 저장 | 평가와 실제 발송 사이에 지연 발생 | 발송 1초 지연을 넣어 SQL의 발송 기준 0·60·180초를 대조 |
| 점수 장애 때 일부 후보만 거리순 | 서로 다른 단위로 순위를 매기거나 탈락자가 다시 들어갈 수 있음 | 두 번째 기사 계산 중 산술 오류를 주입해 적격 3명 모두 점수 없이 거리순으로 바뀌는지 확인 |
| 정수 시간 세 항목을 각각 검사 | 개별 값이 유효해도 합계가 DB 정수 범위를 넘는 시험이 처음 실패 | 합계 범위 검사 추가 후 `TIME_RANGE`로 차단 |
| 모델 선호를 후보 행에 저장하지 않음 | false와 null 구분 불가 | 근무에서 직접 복사하고 학습 조회까지 대조 |

자동 시험 29개가 통과했다. 13개 점수 기준값은 기존 단위 시험 안의 세부 사례다. JSON Schema의 구조와 일반 사례 7개 및 H 추가 사례의 입출력 8쌍도 별도로 검사했다. 검토 화면은 Edge의 1,320px, 390px, 320px 너비에서 모든 사례 선택과 JSON 펼치기를 확인했다.

**제한** · PGlite의 단일 연결에서 순서대로 실행했다. 운영 DB의 동시 수락 경합, 실시간 위치, Django 로그인과 역할별 응답, 혼적 수락은 이 시험에 포함하지 않았다. H의 직전 운행은 입력값으로 가정했다. 10분 만료는 시연값이다. 이 결과로 실제 기사 수락률을 추정하지 않는다.

## 재현

저장소 최상위에서 실행한다. 검증 환경은 Python 3.12.14, Pydantic 2.14.4, Node.js 26.5.0, 내장 PostgreSQL 19.0과 PostGIS 3.7.0이다. 첫 실행에는 패키지를 내려받는다.

```powershell
uv run --python 3.12 --with-requirements model/requirements-io.txt python -B -m unittest discover -s model -v
```

백엔드에서 호출하는 최소 예시다. 파일 한 건을 읽어서 예상값을 대조할 수 있다. 원격 DB 작업은 없다.

```python
import json
from pathlib import Path
from model.recommendation import recommend, to_db_rows

base = Path("model/fixtures/io_v1")
payload = json.loads((base / "1042.input.json").read_text(encoding="utf-8"))
result = recommend(payload)
assert result == json.loads((base / "1042.output.json").read_text(encoding="utf-8"))
run, candidates = to_db_rows(result)
assert run["eligible_count"] == 3 and len(candidates) == 6
```

DB 시험은 별도 임시 폴더에 두 패키지를 설치한다. 저장소 최상위에서 다음 명령을 실행하면 프로세스 안에 빈 DB가 생기고 시험 종료 시 닫힌다. 실제 서버 주소나 비밀번호는 필요 없다.

```powershell
$tmp = Join-Path ([IO.Path]::GetTempPath()) ("ieumro-io-" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Path $tmp | Out-Null
npm.cmd install --prefix $tmp --ignore-scripts --no-audit --no-fund '@electric-sql/pglite@0.6.3' '@electric-sql/pglite-postgis@0.3.3'
Copy-Item -LiteralPath model/check_io_db.mjs -Destination $tmp
node (Join-Path $tmp 'check_io_db.mjs')
```

규격을 변경할 때만 아래 명령으로 예시·스키마·화면을 다시 생성한다. 기존 파일을 덮어쓰므로 먼저 변경 전 결과에 대해 시험하고 차이를 검토한다.

```powershell
uv run --python 3.12 --with-requirements model/requirements-io.txt python -B -m model.io_examples
uv run --python 3.12 --with-requirements model/requirements-io.txt python -B -m model.io_view
```

[기준 점수와 공개 규칙](scoring.py) · [조건·점수·DB 변환](recommendation.py) · [입출력 검증](test_recommendation.py) · [시간대 시험](test_slots.py) · [DB 시험](check_io_db.mjs)
