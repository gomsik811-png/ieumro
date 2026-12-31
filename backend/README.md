# 이음로 백엔드

Django REST Framework로 만든 기본 배차콜 API입니다. 요청 1041을 직접 배차로 확정하고 서명, 상차, 운송, 하차까지 진행할 수 있습니다.

API 목록은 [docs/API_목록.md](../docs/API_목록.md)에 있습니다. 서버를 켜면 `http://127.0.0.1:8000/api/docs/`에서 직접 호출해 볼 수 있습니다.

## 시연용 추천 모델

[운임별 동시 비교와 혼적 검증 결과](../model/reports/comparison.md)에서 실행 조건, 화면과 예상값을 확인할 수 있습니다.
혼적 시연은 새 시연용 DB에 `python manage.py seed_demo --add-ons`로 준비합니다. 발표에서는 `--showcase`를 함께 붙입니다. 진행 단계가 다른 요청 9건(1031~1039)과 기사 J~N을 더 넣고, 모든 요청에 받는 사람을 넣습니다. 1041~1043의 배차 결과는 그대로입니다.
운임별 비교는 값을 저장하지 않고, 혼적 수락은 기존 운행에 배차와 계약을 추가합니다.

[운임과 기사 추천 서비스](../model/reports/service.md)는 저장소의 `model/artifacts/`에 포함한 두 JSON 파일을 사용합니다.
시연 모드에서 기사 모델을 끄려면 `DRIVER_MODEL_ENABLED=False`로 설정한 후 서버와 콜 작업자를 함께 재시작합니다.
화주가 입력한 운임, 발송한 콜, 계약은 설정 변경으로 덮어쓰지 않습니다.
학습 패키지는 서버 실행 시 설치할 필요가 없습니다.

## 처음 한 번 준비하기

개발용 컴퓨터 기준입니다. 서버에 설치할 때는 [서버 설치와 운영](../docs/서버_설치.md)을 봅니다.

Ubuntu 24.04 기준입니다. PostgreSQL 16과 PostGIS 3.4에서 확인했습니다.

```sh
sudo apt install postgresql postgresql-16-postgis-3 python3-venv
sudo -u postgres psql -d template1 -c "CREATE EXTENSION IF NOT EXISTS postgis" -c "CREATE EXTENSION IF NOT EXISTS btree_gist"
sudo -u postgres createuser --createdb --pwprompt ieumro
sudo -u postgres createdb --owner ieumro ieumro
```

`template1`에 확장 기능을 넣어 두면 시험용 DB에도 자동으로 들어갑니다.

```sh
cd backend
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env
```

`.env`의 `SECRET_KEY`, `DATABASE_URL`의 비밀번호, `DEMO_PASSWORD`를 바꿉니다. `.env`는 Git에 올리지 않습니다.

```sh
.venv/bin/python manage.py migrate
.venv/bin/python manage.py seed_demo
```

## 실행과 시험

```sh
.venv/bin/python manage.py runserver
.venv/bin/python -m pytest
```

추천 콜을 시연할 때는 다른 터미널에서 아래 명령도 함께 실행합니다. 2초마다 만료된 콜을 닫고, 조건이 바뀐 기사의 콜을 정리합니다. 실행하지 않아도 등급별 공개와 수락은 정상이지만, 아무도 보고 있지 않은 요청은 만료돼도 보류로 바뀌지 않습니다.

```sh
.venv/bin/python manage.py run_offers
```

작업자가 제때 일하는지는 `check_offers`로 봅니다. 마지막 성공 시각, 연속 실패 횟수, 만료됐는데 열려 있는 콜 수가 나오고, 문제가 있으면 종료 코드가 1입니다.

```sh
.venv/bin/python manage.py check_offers
```

시험은 `test_`로 시작하는 별도 DB에서 실행하므로 개발용 데이터를 바꾸지 않습니다.

## 시연 계정

비밀번호는 모두 `.env`의 `DEMO_PASSWORD`입니다.

| 아이디 | 역할 | 확인할 내용 |
| --- | --- | --- |
| `shipper` | 화주 | 요청 1041~1043의 주인 |
| `d3` | 기사 | 1041을 받을 수 있음 |
| `d1` | 기사 | 1041에서 적재 한도 초과로 거절됨 |
| `a`, `b`, `c`, `d`, `e`, `f` | 기사 | 1042, 1043에서 사용할 기사 |

시연일은 `--date`로 정하고, 적지 않으면 내일입니다. 상차 시각이 지나면 콜을 받을 수 없으므로 다시 연습할 때는 날짜를 바꿔 넣습니다.

```sh
.venv/bin/python manage.py seed_demo --reset --date 2027-01-07
```

혼적 시연(기획서 시나리오 6)은 `--add-ons`를 붙입니다. 08:00에 출발하는 기사 `g`의 운행 1건과 추가 요청 5건(화주 `shipper2`)을 넣습니다. 출발 전에만 화물을 더할 수 있으므로 시연일은 내일 이후로 정합니다.

```sh
.venv/bin/python manage.py seed_demo --reset --add-ons --date 2027-01-07
```

**`--reset`은 요청, 배차, 계약, 인수증 사진, 화주·기사 계정을 모두 지웁니다.** 시연 전용 DB와 사진 폴더에서만 씁니다. `DATA_MODE=DEMO`이고 실제 데이터가 없을 때만 실행됩니다. 지울 DB와 테이블별 건수를 먼저 보여 주고, 터미널에서는 `y`를 눌러야 지웁니다. 스크립트에서는 `--no-input`을 붙입니다. APC 같은 공공 거점이 있으면 멈추며, 함께 지우려면 `--delete-public`을 붙입니다.

## 구조

| 파일 | 하는 일 |
| --- | --- |
| `dispatch/sql/` | 팀 DB 스키마. `0001`이 v0.4를 설치하고 `0004`와 `0005`가 v0.5로 올림. `0008`은 모의 결제이며 번호와 달리 `0012` 다음에 적용. 마이그레이션이 그대로 실행 |
| `dispatch/models.py` | 스키마의 테이블에 연결. Django가 테이블을 만들거나 바꾸지 않음 |
| `dispatch/services.py` | 등록, 수락, 서명, 상태 변경의 처리 순서 |
| `dispatch/eligibility.py` | 기사 한 명의 조건 검사 |
| `dispatch/proofs.py` | 인수증 사진 확인과 저장 |
| `dispatch/payments.py` | 정산 조회, 결제 접수와 결과 저장 |
| `dispatch/mock_pg.py` | 모의 PG. 시험 카드별로 정해진 결과를 돌려줌 |
| `dispatch/offers.py` | 기사 찾기, 등급별 공개, 추천 콜 응답. `model/dispatch.py`를 호출 |
| `dispatch/recommend.py` | 근무·운행 기록을 읽어 `model/`의 추천 모듈에 전달. 시간대 비교 |
| `dispatch/add_ons.py` | 함께 실을 화물 찾기, 보기, 수락. `model/consolidation.py`를 호출 |
| `dispatch/lanes.py` | 시연 구간 3개의 거리와 주행 시간, 혼적의 추가 운행 비용 |
| `dispatch/views.py`, `serializers.py` | API 입력과 출력 |

- 선착순 확정, 중복 배차 차단, 계약서 생성은 SQL의 함수와 트리거가 맡습니다. `offers`를 직접 고치지 말고 `services.py`를 거칩니다.
- 인수증 사진은 `backend/media/`에 저장하며 Git에 올리지 않습니다. 이름과 서명이 찍힐 수 있으므로 웹 서버가 이 폴더를 직접 내보내게 설정하지 않습니다. 시연에는 실제 인수증을 쓰지 않습니다.
- 저장소 최상위의 `model/`(김명현)을 불러와 씁니다. `backend/`만 따로 복사하면 실행되지 않습니다.
- 테이블을 바꿀 때는 `dispatch/sql/`의 기존 파일을 고치지 말고 새 SQL과 마이그레이션을 추가합니다. `docs/`의 SQL도 함께 고칩니다.

### 혼적 운송 순서 확인

경로를 검증할 수 없는 혼적 운행은 `ROUTE_REVIEW_REQUIRED`로 보류합니다.
`TRIP_HISTORY_RECOVERY`는 기본값이 빈 목록인 서버 설정입니다.
이전 버전의 순서 오류를 확인한 운행만 [개별 복구 절차](../docs/협업/명현_혼적_순서_복구_20261231.md#4-과거-운행-복구-절차와-제한)에 따라 처리합니다.
복구가 끝나면 목록에서 제거하고, 시연 DB를 초기화하기 전에 이 설정을 비워야 합니다.
