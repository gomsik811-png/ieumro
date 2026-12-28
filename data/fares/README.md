# 운임 데이터 수집과 전처리

APC 거점 사이의 2026년 11월 예상운임(카고링크)에 도로거리·시간·통행료(카카오 길찾기)를 붙여 운임 예측용 표를 만든다.
11월분 수집과 전처리를 마쳤고 모델 학습은 아직 하지 않았다. 운임은 시장운임 예상값이고 실제 거래가가 아니다.

## 폴더

| 폴더 | 하는 일 | 만드는 파일 |
| --- | --- | --- |
| [collect_fares](collect_fares/카고링크_수집기_사용법.md) | 카고링크에서 방향·톤수·차종별 운임 조회 | `apc77_202611.sqlite3` |
| [collect_routes](collect_routes/사용법.txt) | 위 DB의 노선마다 카카오로 1~5종 도로거리·시간·통행료 조회 | `route_cache.sqlite3` |
| [preprocess](preprocess/README.md) | 두 DB를 합쳐 검증·정제하고 분석 보고서 생성 | `results/<실행 시각>/` |
| [docs](docs/) | 전처리 기준, 데이터 명세서, 모델 학습 인수인계서 | |

문서의 `APC77`은 `collect_fares`, `route_today`는 `collect_routes`, `APC_EDA`는 `preprocess`에 해당한다.

## 최종 데이터 (2026-12-29 00:50 기준)

| 항목 | 값 |
| --- | ---: |
| 유효 운임 | 164,989행 |
| 거점 / 방향 / 차량 조합 | 77곳 / 5,525개 / 32종 |
| 경로가 연결된 운임 | 164,989행 (전체) |
| 통행차종을 가정해 연결한 행 (`보완매핑` = 1) | 22,312행 |
| 통행료 0원 (정상값) | 11,712행 |

- 학습에는 `preprocess/results/final/road_ready.csv` 하나만 쓴다. `fares_clean.csv`와 내용이 같아 합치면 중복된다.
- 계획한 5,852개 방향 중 접수 불가 등으로 운임이 없는 방향은 빠져 있다.
- 통행차종은 모두 톤수로 추정했다. 특히 5톤축은 4종, 5톤플러스는 2종, 1톤미만은 1종으로 가정했으므로 이 행들은 성능을 따로 본다.

## 실행

이 폴더(`data/fares`)에서 실행한다. 경로 수집기는 Windows 전용이다.

```powershell
# 1. 운임 수집 상태 확인, 수집은 collect (Chrome 필요)
python -m pip install "playwright>=1.51,<2"
python collect_fares/cargolink_collector.py --db collect_fares/apc77_202611.sqlite3 status

# 2. 경로 수집 (kakao_keys.example.txt를 kakao_keys.txt로 복사해 키 입력)
$env:APC77_DB = "$PWD\collect_fares\apc77_202611.sqlite3"
python collect_routes/route_collector.py collect

# 3. 전처리. 결과는 preprocess/results 아래에 실행할 때마다 새로 생긴다
python -m pip install -r preprocess/requirements.txt
python preprocess/apc_eda.py    # 병합 CSV(preprocess/input/apc_training_data.csv) 사용
# 수집 DB 두 개로 다시 만들 때
python preprocess/apc_eda.py --fares collect_fares/apc77_202611.sqlite3 --routes collect_routes/route_cache.sqlite3
```

- `run_november.cmd`와 `watch_november.cmd`는 배포 압축의 `runtime` 폴더를 `collect_fares`에 넣어야 동작한다.
- `collect_routes`의 `.cmd`는 `APC77_DB`를 지정하지 않으면 상위 폴더와 바탕화면의 `APC77`에서 운임 DB를 찾는다.
- 병합 CSV는 Git에 없으므로 따로 받아 `preprocess/input/`에 넣는다.
- 수집 중인 DB를 다른 사본으로 덮어쓰지 않는다.

## Git에 올리지 않는 것

이 저장소는 공개이므로 `.gitignore`로 다음을 제외한다. 팀원에게는 따로 전달한다.

- 카카오 키(`kakao_keys.txt`), 수집 DB(`*.sqlite3`)
- 운임·경로 CSV, `preprocess/input/`, `preprocess/results/` 전체
- Windows용 `runtime/`

카고링크와 카카오 데이터의 저장, 학습, 재배포 조건은 아직 확인하지 않았다. 확인 전에는 원자료를 공개하지 않는다.
