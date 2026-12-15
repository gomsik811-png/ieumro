# 이음로 | 전국 화물 기사 매칭 서비스

운행 구간·차종·적재 한도·가용 시간을 기준으로 화주와 기사를 연결하고, 미배차 시 시간 변경과 재매칭을 지원하는 서비스입니다.

## 첫 멘토링 발표

**[발표 자료 열기](https://gomsik811-png.github.io/ieumro/presentation/)** · [발표 대본](https://gomsik811-png.github.io/ieumro/presentation/?view=script) · [배차 자동 시연](https://gomsik811-png.github.io/ieumro/presentation/#s11)

2026년 12월 15일 발표는 14장, 약 5분입니다. 발표 창에서 `P`를 누르면 슬라이드와 함께 넘어가는 대본이 별도 창으로 열립니다. `F`는 전체 화면, `M`은 목차, `R`은 현재 장 다시 보기입니다.

| 장 | 주요 내용 |
| --- | --- |
| [3장](https://gomsik811-png.github.io/ieumro/presentation/#s03) | 화주가 상차 시간별로 운송 가능한 기사 수를 비교합니다. |
| [4장](https://gomsik811-png.github.io/ieumro/presentation/#s04) | 기사가 도착 이후에 남는 근무 시간을 확인합니다. |
| [10장](https://gomsik811-png.github.io/ieumro/presentation/#s10) | 선호 목적지와 거리를 바꾸면 추천 순위가 달라집니다. |
| [11장](https://gomsik811-png.github.io/ieumro/presentation/#s11) | **자동 시연**을 누르면 첫 기사 거절 후 다음 기사가 수락합니다. |

모델은 가상 주문과 가상 응답으로 학습했습니다. 배차는 브라우저에서만 시연하며 실제 기사에게 연락하지 않습니다.

## 발표 버전 관리

발표 수정은 `presentation` 브랜치에서 진행합니다. [변경 이력](https://github.com/gomsik811-png/ieumro/commits/presentation/)에서 이전 발표를 확인할 수 있습니다. 오프라인 발표에는 [완성된 HTML](발표/public/index.html) 한 파일만 필요합니다.

| 수정할 내용 | 원본 파일 |
| --- | --- |
| 각 장의 내용과 출처 | [deck.html](발표/source/deck.html) |
| 행동 지시와 발표 문장 | [cues.json](발표/source/cues.json) |
| 화면 스타일과 시연 | [source](발표/source/) |
| 발표 중 볼 문서 | [발표자 메모](발표/발표자%20메모.md) |

Node.js 18 이상과 Git이 설치된 환경에서 저장소 최상위 폴더를 기준으로 실행합니다. 추가 패키지는 필요 없습니다.

```sh
git switch presentation
git pull --ff-only origin presentation
node 발표/build.cjs
```

원본을 수정한 뒤 `node 발표/build.cjs`를 다시 실행하세요. 이 명령은 HTML과 발표자 메모를 다시 만듭니다. 두 파일은 직접 수정하면 다음 빌드에서 변경 내용이 사라집니다. 현재 빌드는 14장과 총 300초를 검사하므로 장수와 시간을 바꿀 때는 빌드 파일의 해당 값과 안내 문구도 함께 조정하세요.

완성된 HTML을 브라우저에서 확인하고 변경한 원본과 결과물을 함께 커밋합니다.

```sh
git add 발표/source 발표/public/index.html "발표/발표자 메모.md"
git diff --cached --stat
git commit -m "발표 자료와 대본 수정"
git push origin presentation
node 발표/publish.cjs
```

마지막 명령은 원격 `presentation` 브랜치에 저장한 HTML 한 파일을 `main`의 `presentation/index.html`로 배포합니다. 로컬 작업 브랜치는 유지합니다. 발표 브랜치 전체를 `main`에 병합할 필요가 없습니다. 배포가 끝나면 [GitHub Pages 실행 기록](https://github.com/gomsik811-png/ieumro/actions)에서 결과를 확인할 수 있습니다.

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
