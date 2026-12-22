# Q5 즉시 보류 및 복원 검토 증거 (2026-12-22)

기준 PR #24 커밋 `5e737524ffa2b4ae76e9c89f49e814b4a8bb519f`이다.
실제 응답 데이터가 아닌 시연 데이터만 사용했다.
팀 합의 및 병합 전 검토안이다.

## 선택한 상태 전이

| 현재 상태 | 사건 | 요청 상태 | 기존 콜 |
| --- | --- | --- | --- |
| OFFERING | 상위 등급 OFF, 다른 ON 후보 존재 | OFFERING 유지 | OFF 숨김, 다음 응답 가능 등급 즉시 공개 |
| OFFERING | 모든 유효 후보 OFF | ON_HOLD 즉시 | 원래 번호·차수·점수·만료 보존, 응답 불가 |
| ON_HOLD (일시 보류) | 기사 ON, 유효성 통과, 만료 전 | OFFERING 복원 | 동일 콜 ID 및 원래 만료 |
| ON_HOLD (일시 보류) | 같은 시각 재발송 | ON_HOLD | PAUSED_OFFERS 409, 중복 발송 방지 |
| ON_HOLD (일시 보류) | 다른 시각 재매칭 또는 취소 | 새 차수/취소 | 이전 제안 마감, 복원 불가 |
| ON_HOLD (일시 보류) | 공통 만료 도달 | ON_HOLD 일반 보류 | EXPIRED, 이후 ON이어도 복원 불가 |
| ON_HOLD (일시 보류) | 적재량·운행 등 다른 조건 무효 | ON_HOLD 또는 유효 후보에게 재공개 | 무효 제안 CANCELLED |

기사 ON/OFF 업데이트는 먼저 커밋한 뒤 요청 ID 순으로 재검사한다.
실패한 요청은 `run_offers`에서 다시 시도한다.
화주는 보류 시 원래 공통 만료를 `hold.paused_until`로 보고, 기사 ON에 따라 자동으로 공개 상태로 전환된다.
같은 시각 중복 발송은 막고, 새 시각 선택과 취소는 허용한다.
혼적 및 직접 배차 정책은 변경하지 않는다.

[실행으로 만든 시간대별 공개 시각·보류·복원 화면](../../../model/fixtures/dispatch/등급별공개.html) · [원본 상태 단계](../../../model/fixtures/dispatch/steps.json)

## DB 설치 경로 검증

PostgreSQL 17.12 / PostGIS 3.5.2의 서로 다른 임시 DB 세 개를 사용했다.
Django 0001~0007 이관, 수동 신규 설치, v0.4에서 수동 이관의 `freight` 함수 43개의 식별자와 `pg_get_functiondef` MD5를 비교한 결과 차이가 없었다.
수동 이관을 다시 실행할 때 기존 `active_initial` 반환형과의 충돌을 발견해 수동 이관 M절에서 명시적으로 DROP 후 재생성하도록 수정했다.
P절 시작 직후 의도적으로 오류를 삽입한 신규 설치 복사본은 전체 롤백되어 `freight` 스키마가 0개임을 확인했다.
새 설치 및 수동 이관 DB에서 시연 SQL 전체를 각각 실행해 통과한 뒤 ROLLBACK했다.
이전 버전의 시연 자료를 실제로 저장한 임시 DB에 수동 이관을 실행한 전후, 조회 실행 9건·후보 13건·제안 11건·배차 5건의 행 수와 값 해시가 동일했다.

- `functions-*.txt`: 함수 이름, 인자, 정의 MD5 43개씩.
- `preserved-before.txt`, `preserved-after.txt`: 행 수·전체 행 해시 비교.

Django 0001~0006 파일은 그대로 유지했다.
0007은 아직 main에 들어가지 않은 검토용 이관이므로 이전 초안 0007을 적용한 **임시 검토 DB**는 새로 만들어 검증한다.
운영 DB에 임의로 이관하거나 이미 적용된 운영 이관 파일을 수정하지 않는다.

## 자동화 재검증

- Django 백엔드 전체 137개 통과(기존 131개 + Q5 관련 6개).
- 추천 모델 79개 및 하위 검증 191개 통과.
- PGlite/PostGIS SQL 29개 통과(기존 27개 + Q5 2개).
- 실제 PostgreSQL 경합 9개, 재매칭 21개 및 기록 26단계 통과.
- 프런트 Vitest 43개, OpenAPI 생성, typecheck, lint 및 build 통과.
- 실제 브라우저 통합 4개 통과(1041 직접 배차와 1042 자동 배차 포함).
- 보류 안내 HTML 중첩을 수정한 뒤 1042 실제 브라우저를 별도 재실행하여 1개 통과.
- [전체 OFF 상태 화주 화면 캡처](1042-paused.png): 기존 콜의 복원 대기 기한 표시, 동일 시각 재발송 차단 및 ON 이후 자동 복원까지 확인.

## 재현 방법

시연용 빈 DB의 환경변수를 설정한 뒤 `cd backend && python manage.py migrate && python -m pytest -q`를 실행한다.
`python -m pytest model/test_*.py -q`와 `python model/check_offer_race.py --pg-bin <PostgreSQL bin>`, `python -m model.check_dispatch --pg-bin <PostgreSQL bin>`으로 모델과 동시 처리 및 결과 재현을 확인한다.
별도 빈 DB에서 `psql -X -v ON_ERROR_STOP=1 -f docs/freight_matching_postgis.sql` 또는 v0.4 DB에 `docs/upgrade_v0_4_to_v0_5.sql`을 실행한다.
이후 `docs/freight_matching_postgis_demo.sql`을 실행하여 Q5 시연과 ROLLBACK을 확인한다.
