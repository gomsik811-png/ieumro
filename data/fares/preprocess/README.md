# APC 시장운임 분석 | 2026년 11월

압축을 모두 푼 뒤 APC_EDA 폴더에서 시작하세요. 수집 DB를 읽은 시점은 2026년 12월 29일 00시 50분(한국시간)입니다.

1. results/final/report.html을 브라우저에서 열고 차종과 거리 기준을 바꿔 분포를 확인합니다.
2. 01 전처리 기준과 근거, 02 데이터 명세서, 03 모델학습 인수인계서를 순서대로 읽습니다. 명세서 CSV에는 46개 열의 관측 범위와 결측 수가 있고 인수인계서 MD에는 실행 예제가 있습니다.
3. 학습에는 results/final/road_ready.csv 하나만 사용합니다. 77개 거점, 5,525개 방향, 32개 차량 조합에서 얻은 164,989행입니다. 이번 배포본의 fares_clean.csv와 내용이 같아 합치면 중복됩니다. results/final/features.json에 지정한 입력 열만 사용하세요.

## 해석과 점검

카고링크의 월별 예상 운임과 12월에 카카오에서 조회한 추천 경로입니다. 실제 계약 금액이나 실주행 기록으로 해석할 수 없습니다. 조회 제한 및 운임 미제공 노선은 학습 표본에 포함되지 않습니다.

통행차종은 차량 제원이 없어 추정한 값입니다. 보완매핑이 1인 22,312행은 5톤축 4종, 5톤플러스 2종, 1톤미만 1종으로 연결했습니다. 1톤미만 212행은 경차 6종 자료가 없어 1종을 대리값으로 쓰고 명목톤수는 비워 두었습니다. 통행차종근거와 results/final/tables/mapping_audit.csv에서 행별 근거와 차종별 대안을 확인하세요. 보완 행 제외 실험과 통행료 관련 입력 제외 실험을 권장합니다.

## 다시 실행하기

Python 3.10 이상에서 APC_EDA 폴더를 열고 아래 명령을 실행합니다.

    python -m pip install -r requirements.txt
    python -X utf8 apc_eda.py

Windows에서는 의존성을 설치한 뒤 run_eda.cmd를 더블클릭해도 됩니다. 기본 입력은 input/apc_training_data.csv입니다. 이 64열 원본에는 보완 전 빈 값과 1~5종별 응답이 함께 있습니다. 재실행 때 보완 규칙을 다시 적용합니다. 외부 API 키가 필요하지 않습니다. 같은 형식의 새 파일은 run_eda.cmd에 끌어 놓거나 --csv 옵션으로 지정합니다.

    python -X utf8 apc_eda.py --csv "input/apc_training_data.csv"

원본 SQLite 두 개를 보유한 경우 아래 경로를 실제 위치에 맞춰 실행합니다.

    python -X utf8 apc_eda.py --fares "C:\Users\admin\Desktop\APC77\apc77_202611.sqlite3" --routes "C:\Users\admin\Desktop\route_today\route_cache.sqlite3"

새 결과는 results 아래 실행 시각별 폴더에 생성됩니다. CSV 재실행에서는 수집 DB에만 있는 제외 기록 등을 복원할 수 없습니다. results/final, PDF, 명세서와 인수인계서는 이번 배포 시점의 고정본입니다. 새 자료를 배포할 때는 새 결과에 맞춰 문서와 예제의 경로 및 검증 수치를 갱신하세요.
