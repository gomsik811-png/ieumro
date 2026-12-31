# 이음로 DB v0.5 설치와 이관

2026-12-21 · 김승민 담당 범위 · PostgreSQL / PostGIS · 44개 테이블

기사별 평가 입력과 탈락 사유를 남기고, 발송한 점수와 선호값을 보존한다. 추천 점수에는 다음 운행까지의 실제 여유를 쓰고 학습용 근무 여유는 별도로 보관한다. 시연에서는 예약 기사 한 명의 두 값이 150분과 10분으로 나뉜다.

## 적용 경로 선택

**앱이 쓰는 DB는 `python manage.py migrate`로만 설치한다.** 수동 SQL은 스키마를 따로 검증할 때 쓴다. 요청 번호를 만드는 `freight.request_number_seq`와 로그인 테이블은 Django 이관에만 있어서, 수동으로 설치한 DB에서는 앱이 화물을 등록할 수 없다.

| 현재 상태 | 적용 파일 | 처리 내용 |
| --- | --- | --- |
| 새 데이터베이스 | [freight_matching_postgis.sql](freight_matching_postgis.sql) | 빈 DB에 `freight` 스키마, 44개 테이블, 함수와 뷰를 설치한다. |
| 기존 v0.4 수동 설치 | [upgrade_v0_4_to_v0_5.sql](upgrade_v0_4_to_v0_5.sql) | v0.4에서 v0.5 및 0007과 동일한 Q5 함수로 이관하며 기존 재매칭 테이블도 유지한다. |
| Django가 관리하는 DB | 최신 작업 브랜치 | `python manage.py migrate`로 이어서 적용한다. 순서는 0004~0007, 화물 치수·부피 제약 0009_cargo_size_checks, 화물 종류 코드표 0010_cargo_categories, 종류 14개와 혼적 규칙 0011_cargo_mixing_rules, 추가 비용 모델 0012_fare_items(DB 변경 없음), 모의 결제 0008_payments, 운행 정보 삭제 시각 0013_availability_deleted, 차량 형태·톤급·기사 차량 0015_vehicle_types, 차량 문 크기와 종류 코드로 찾는 혼적 규칙 0016_add_ons, 계약서 내용 보완 0017_contract_terms, 기사 차량 모델 0018_driver_vehicles(DB 변경 없음), 거점 지역과 기사 선호 지역 0019_preferred_regions, 기사의 위치 제공 동의 0020_location_consents, 받는 사람과 인수 번호 0022_delivery_codes, 혼적 확정 검사 0021_add_on_codes, 요청의 상·하차지 주소와 좌표 0025_request_addresses, 인수 확인 없는 하차 완료 차단 0024_require_receipt, 상차지 선호와 `score-v1.2` 검사 0023_preference_score, 계약서에 입력한 주소와 받는 사람 0026_contract_places, 기사 기다리기 0027_wait_for_driver, 모의 결제를 시연 자료로 제한 0028_mock_payment_demo_only다. 0008은 번호와 달리 0012 다음에, 0023은 0024 다음에 적용된다. 수동 SQL은 따로 실행하지 않는다. |
| 설치 후 확인 | [freight_matching_postgis_demo.sql](freight_matching_postgis_demo.sql) | 시연용 DB에서 실행한다. 마지막에 ROLLBACK으로 시연 데이터를 되돌린다. |

## SQL 실행

이미 설치된 0022의 선행 이력을 바꾸지 않기 위해 0021은 0022 다음에 실행한다.

**새 이관은 번호가 아니라 실제 마지막 이관에 연결한다.** 아래 명령에서 마지막 줄의 이름을 새 이관의 `dependencies`에 적는다. 지금은 0028_mock_payment_demo_only다.

```sh
python manage.py showmigrations dispatch --plan
```

두 브랜치가 같은 이관에 연결한 채 병합되면 `migrate`가 `Conflicting migrations`로 멈춘다. 나중에 병합하는 쪽이 앞의 이관에 이어지게 고친다. 이미 병합된 이관의 `dependencies`는 바꾸지 않는다.

[0021_add_on_codes](../backend/dispatch/sql/0021_add_on_codes.sql)는 새로 확정하는 혼적 경로에만 적용한다.
기존 배차와 계약은 다시 작성하지 않는다.
수동으로 설치한 v0.5 DB에 0016과 0017이 이미 있다면 위 SQL만 한 트랜잭션에서 실행한다.
적용 후 `freight.route_revisions`에 `cargo_route_check`와 `route_check`가 모두 있어야 한다.
0021의 종류·버전 검사가 먼저 실행되고, 0016이 동시에 실리는 실제 조합을 검사한다.

PostgreSQL 15 이상을 권장한다. 서버에 PostGIS와 btree_gist를 준비한다. 아래 예시는 psql을 사용할 수 있는 환경에서 이 폴더를 열고 대상 DB 이름을 `ieumro_test`로 지정한 경우다. 설치와 이관 중 하나를 선택한다.

**신규 설치**

```powershell
psql -X -v ON_ERROR_STOP=1 -d ieumro_test -f freight_matching_postgis.sql
```

**v0.4 이관**

```powershell
psql -X -v ON_ERROR_STOP=1 -d ieumro_test -f upgrade_v0_4_to_v0_5.sql
```

신규 설치와 수동 이관은 P절의 Q5 함수와 Q절의 모의 결제(`payments`, Django 0008과 같은 내용), 그 뒤의 이관 내용까지 한 트랜잭션에서 실행된다.
중간에 실패하면 전체 작업을 되돌린다. Q절은 이미 하차를 마친 배차에 정산을 만든다.
수동 SQL은 Django 이력 테이블에 마이그레이션을 기록하지 않으므로 설치 경로를 섞지 않는다. 평가·제안 테이블에 쓰기 잠금이 걸리므로 발송 작업과 겹치지 않게 실행한다. 과거의 빈 JSON과 선호 미기록 값은 원본대로 둔다. 예전 후보의 스냅샷이 불완전하다면 새 조회 번호로 재평가한 뒤 발송한다.

**시연**

```powershell
psql -X -v ON_ERROR_STOP=1 -d ieumro_test -f freight_matching_postgis_demo.sql
```

시연은 `ex-`로 시작하는 고정 ID를 사용한다. 결과에서 예약 기사 150분·10분, 58.2점 B등급, 수락한 기사 A의 라벨 1과 거절한 기사 B의 라벨 0을 확인한다.

## 평가와 학습 조회

```sql
SELECT m.request_id, m.revision, m.model_version, c.driver_id, c.eligible,
       c.reason_codes, c.model_score, c.grade, c.rank, c.score_parts,
       c.recommend_reasons, c.remaining_min,
       freight.snapshot_slack_min(c.feature_snapshot) AS slack_min,
       c.prefers_destination, c.feature_snapshot, o.open_at, o.response, o.cancel_reason
FROM freight.match_runs m
JOIN freight.match_candidates c USING (run_id)
LEFT JOIN freight.offers o USING (run_id, driver_id)
WHERE m.request_id = '1042'
ORDER BY m.evaluated_at, c.run_id, c.rank NULLS LAST, c.driver_id;
```

탈락 후보는 제안이 없으므로 LEFT JOIN을 사용한다. 시연 SQL은 종료 시 데이터를 되돌리므로 위 예시는 1042번이 적재된 DB에서 사용한다.

- `freight.offer_training_examples`는 수락 1과 거절 0만 반환한다. 미응답, 만료, 취소, 다른 기사 확정은 제외한다. 응답 시간은 공개 시각부터 잰다.
- `freight.auto_training_examples`는 실측 자료 중 최초 자동 추천만 반환한다. 실제 학습 입력은 `deadhead_km`, `fare_per_km`, `remaining_min`, `load_ratio`, `prefers_destination`이다. 다음 예약과 배송 마감까지 고려한 실제 여유 `slack_min`도 마지막 열에 있다. 같은 요청의 모든 차수를 같은 학습·평가 그룹에 둔다. 시연 데이터만 있는 DB에서는 이 뷰가 비어 있다.
- `prefers_destination`은 선호 true, 비선호 false, 미설정 NULL이다. 이전 버전에서 누락된 값은 당시 선호 여부를 복원할 수 없으므로 학습 전에 원본 유무를 확인한다.

## 코드 연동

SQL만 올려도 기존 서비스 코드는 동작한다. 아래 두 브랜치는 v0.5에서 새로 저장하는 값을 채운다.

| 브랜치 | 기준 | 적용 범위 |
| --- | --- | --- |
| `feat/승민-db_v0.5_django` | `feat/현우-인수증` | 0004·0005 마이그레이션, 직접 배차 때 도착지 선호 기록, 시연 CSV의 선호 빈칸을 미설정으로 저장 |
| `feat/승민-db_v0.5_model` | `feat/명현-consolidation` | 발송 때 근무별 원본 입력 `inputs_by_availability` 기록, 시험을 v0.5 기준으로 변경 |

자동 배차 서비스는 최신 기사·차량·근무 조회 함수를 모델의 `publish`, `active`, `respond`에 연결한다. 같은 발송 재시도에는 같은 `run_id`를 사용하고 조건을 다시 평가할 때는 새 번호를 발급한다. 추천 모델은 `backend/dispatch/offers.py`와 `recommend.py`를 거쳐 HTTP API에 연결돼 있다.

`model/dispatch.sql`의 최초 자동 배차 함수는 설치본과 이관본 M/P절, Django 0007 SQL의 최종 정의를 함께 관리한다.
0001~0006 Django 이관 파일은 변경하지 않는다.
Q5는 OFF 콜을 내부 대기 상태로 보존하되 다음 등급을 가로막지 않고, 모든 유효 후보가 OFF이면 즉시 ON_HOLD로 표시한다.
ON으로 돌아온 후보는 최신 차수·공통 만료·운행 조건을 다시 확인한 뒤 복원한다.
Django 서버에서는 `python manage.py run_offers`를 함께 실행한다.

## 검증 결과

PostgreSQL 16.16, PostGIS 3.4.2 임시 DB에서 확인했다.

| 검증 항목 | 결과 |
| --- | --- |
| 신규 설치 | 44개 테이블 생성, 시연 통과 |
| v0.4 시연 자료를 남긴 뒤 이관, 한 번 더 실행 | 기존 후보 12건·실행 8건·제안 11건과 기존 학습 열의 차이 0건 |
| 신규 설치와 이관 결과 비교 | `pg_dump` 스키마가 같음 |
| 시연 | 예약 기사 150분·10분, 수락 1·거절 0, 공개 후 응답 20초. 발송 후 평가 수정·거절 기록 삭제 차단 |

브랜치별 시험 결과는 각 브랜치의 커밋과 PR에 적는다.

[공통 데이터 명세서](공통_데이터_명세서.md) · [한글 논리 테이블](화물매칭_논리테이블.md)
