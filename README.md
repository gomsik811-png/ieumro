# 이음로 | 전국 화물 기사 매칭 서비스

운행 구간·차종·적재 한도·가용 시간을 기준으로 화주와 기사를 연결하고, 미배차 시 시간 변경과 재매칭을 지원하는 서비스입니다.

## 2026년 12월 29일 멘토링

[발표 열기](https://gomsik811-png.github.io/ieumro/presentation/) · [시연 선택](https://gomsik811-png.github.io/ieumro/presentation/#s18) · [WBS](https://gomsik811-png.github.io/ieumro/presentation/#s20)

팀 통합본 [ed82aa4](https://github.com/gomsik811-png/ieumro/commit/ed82aa4)과 김명현의 혼적 검토본 [5ec2277](https://github.com/gomsik811-png/ieumro/commit/5ec2277)을 구분했습니다.
시연은 12월 28일에 실제 웹과 격리 시험 DB를 연결한 화면 기록을 재생하며, 새로운 배차나 결제를 만들지 않습니다.

| 구간 | 자료 |
| --- | --- |
| 1–4장 | 주제, 세 노선에서 발생하는 문제, 과제와 목적 |
| 5–7장 | 김승민의 시장 예상 운임 전처리와 [운임 비교 실험](https://gomsik811-png.github.io/ieumro/presentation/#e-fare) |
| 8–10장 | 시스템 구성도와 [추천 모델 실행 기록](https://gomsik811-png.github.io/ieumro/presentation/#e-model) |
| 11–13장 | 강사·멘토 피드백, 현재 화면과 개선 시안 |
| 14–17장 | 적재 한도, 혼적 확정, 모의 정산과 [시험 결과서](https://gomsik811-png.github.io/ieumro/presentation/#e-test) |
| 18장 | [1042 추천 배차](https://gomsik811-png.github.io/ieumro/presentation/#d1042-1) · [1041 직접 배차](https://gomsik811-png.github.io/ieumro/presentation/#d1041-1) |
| 19–20장 | 팀별 다음 점검과 12월 22일 발표본의 작업 일정표 |

오프라인에서는 [완성된 HTML](발표/public/index.html) 하나만 열면 됩니다.
방향키와 터치로 이동하고 F로 전체 화면, R로 애니메이션 재생, Esc로 시연이나 결과서에서 복귀합니다.
Home과 End로 처음과 마지막 장에 이동합니다.

## 원본과 재현 자료

- [본편](발표/source/deck.html) · [시연 화면](발표/source/ui/) · [장 이동 및 시연](발표/source/deck.js) · [실행 기록](발표/source/evidence/) · [결과서](발표/source/evidence.html)
- [추천 모델](https://github.com/gomsik811-png/ieumro/blob/ed82aa4/model/experiment.py) · [시간 변수 실험](https://github.com/gomsik811-png/ieumro/tree/ed82aa4/docs/evidence/db-v05-20261222) · [혼적 통합 시험](https://github.com/gomsik811-png/ieumro/blob/5ec2277/docs/협업/명현_혼적_최종확정_20261228.md)
- [운임 비교 코드](발표/source/evidence/fare_eval.py) · [평균 오차](발표/source/evidence/fare-summary.csv) · [지도 출처](발표/source/map-source.txt) · [폰트 라이선스](발표/source/OFL.txt)
- [12월 22일 배포본](https://github.com/gomsik811-png/ieumro/blob/5a423ba/presentation/index.html) · [12월 15일 원본](https://github.com/gomsik811-png/ieumro/tree/3b73c3c/발표)

기사 응답은 합성 자료이고 운임은 카고링크 2026년 11월 시장 예상값입니다.
회원 정보와 운임 원본 파일은 포함하지 않았습니다.
승민의 입력 파일을 가진 팀원은 NumPy 2.3.5와 pandas 3.0.1을 사용해 다음 명령으로 6개 방식을 비교할 수 있습니다.

    python 발표/source/evidence/fare_eval.py APC_EDA_최종_202611.zip --output report

## 빌드와 배포

발표 전용 브랜치에서 Node.js 18 이상으로 실행합니다.
HTML 빌드에는 추가 패키지나 네트워크가 필요하지 않습니다.

    git switch presentation
    git pull --ff-only origin presentation
    node 발표/build.cjs

원본과 결과물을 함께 검토해 발표 브랜치에 커밋하고 푸시합니다.
공개 배포를 진행할 때는 아래 순서로 대상 파일을 확인하고 게시합니다.

    node 발표/publish.cjs --check
    node 발표/publish.cjs

스크립트는 원격 발표 브랜치의 HTML 한 파일만 main의 presentation/index.html로 게시합니다.
[GitHub Pages 실행 기록](https://github.com/gomsik811-png/ieumro/actions)과 실제 공개 주소를 확인합니다.

## 기본 흐름

화주 요청 → 기사 추천·제안 → 수락·배차 확정 → 위치·운송 상태 → 결제·정산 내역과 양방향 리뷰

## 핵심 시연

| 요청 | 구간 | 확인할 내용 |
| --- | --- | --- |
| 1041 | 용인 → 화성 | 조건에 맞는 기사에게 정상 배차 |
| 1042 | 대전 → 부산 (냉장 800kg) | 10:00 후보 0명 → 10:30 후보 1명 → 같은 요청 번호로 재매칭 |
| 1043 | 광주 → 강릉 | 운행 구간이 맞는 기사가 없어 보류, 사유 안내 |

## 일정

2026/12/14(월) 착수 → 2027/1/11(월) 최종 발표 예정 (4주 · 150시간)

| 주차 | 목표 |
| --- | --- |
| 1주차 | 범위·데이터·화면 확정 |
| 2주차 | 추천·수락·재매칭 |
| 3주차 | 운송과 완료 내역 |
| 4주차 | 통합 검증·발표 |

## 문서

- [프로젝트 기획서](docs/기획서.md): 일정, 역할, 배차 조건, 샘플 데이터, 검증 계획
