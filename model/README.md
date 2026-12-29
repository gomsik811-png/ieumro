# 이음로 · 기사 추천과 배차 실험

**데이터 범위 (2026-12-21 멘토링 합의):** 이번 프로젝트는 실제 기사 수락·거절 이력을 사용할 수 없어 학습·비교·검증·시연을 가상 기사 응답으로 진행합니다. 결과는 가상 시나리오에서의 성능이며 실제 수락률이나 운영 효과로 해석하지 않습니다.

**김명현 · 2026.12.16 · 1주차**　[작업별 기록](LOG.md)　[실험 보고서](MODELS.md)　[1042번 시연](SCORING.md)　[공개 시간 비교](POLICY.md)

**12월 29일 서비스 구현**　화주가 운임을 선택하고 시간대별 추천 결과를 확인할 수 있다.
[두 모델의 연결과 실제 화면](reports/service.md) · [운임 예측](reports/fare-service.md) · [기사 추천과 반례](reports/driver_model.md)

기존 점수식은 공개 등급을 결정하고 시연용 회귀 모델이 같은 등급의 기사 순위를 결정한다.
화주는 [같은 후보를 운임별로 비교한 결과](reports/comparison.md)를 확인할 수 있다.
기사의 [혼적 제안](../docs/혼적_검사_계산.md)은 적재와 일정을 통과한 요청을 예상 추가 순수익이 큰 순서로 정렬한다.
순수익이 같을 때는 고정 경로에서 빈 차로 달리는 시간이 짧은 요청이 앞선다.

아래 1주차 실험과 이번 서비스의 평가 조건은 서로 다르다.

| 작업 | 지금 확인할 수 있는 것 | 다음 확인 |
| --- | --- | --- |
| [01 · 모델 비교](MODELS.md) | 같은 가상 요청 4,716건, 5개 방식, 10회 반복. 저장한 모델을 다시 읽어 추론 | 가상 응답 가정과 DB v0.5 입력을 바꿔 재검증 |
| [02 · 기사 점수](SCORING.md) | 설계 T1~T13과 추가 경계값, 1042번 점수·등급과 공개 순서 | 서버가 넘겨줄 운행 기록과 필드 매핑 확인 |
| [03 · 공개 시간](POLICY.md) | 같은 후보·응답으로 전원 즉시, 절반 간격, v0.7 비교 | 팀에서 배차 시간과 알림 수의 우선순위 결정 |

![가상 응답으로 비교한 다섯 추천 방식의 10회 수락률과 변화](images/comparison.png)

### 재현 방법

저장소의 `feat/명현-model_evidence` 브랜치 최상위에서 실행한다. Python 3.12 패키지는 `uv`가 스크립트에 명시된 버전으로 준비한다. 첫 줄은 단위 시험, 둘째 줄은 3종 재학습과 5개 방식 평가, 셋째 줄은 저장 모델로 1042번을 다시 계산한다. 마지막 두 줄은 공개 시점 실험과 차트 생성을 담당한다.

```sh
uv run --python 3.12 python -B -m unittest model.test_scoring model.test_policy -v
uv run --script model/experiment.py
uv run --script model/experiment.py --predict-1042
uv run --python 3.12 python -B model/policy.py
uv run --python 3.12 --with pillow==11.3.0 model/figures.py
```

Windows 외 환경에서는 `KOREAN_FONT`와 `KOREAN_FONT_BOLD`에 사용할 한글 글꼴 경로를 지정한다. 실험 재실행 시 `results`의 동명 산출물이 갱신된다. 새 가정을 시험할 때는 브랜치를 나누고 원래 결과와 함께 비교한다. 원자료는 모두 가상이다. 연락처나 실제 운송 기록은 이 저장소에 넣지 않는다.

### 설계와 실험의 출처

- [12/15 발표 버전의 회차별 기록](https://github.com/gomsik811-png/ieumro/blob/3b73c3c8dec61289ce76cc31a7e64ff3dfa7b0b8/모델비교/runs.csv)에서 출발했다. 이전 발표와 이번 검증 코드는 별도 버전으로 관리한다.
- 팀 설계는 [기획서 v0.7](https://github.com/gomsik811-png/ieumro/blob/c4ddb719fec841309949a11181f307a5149d4047/docs/기획서.md), [기사 점수 설계 v1.1](https://github.com/gomsik811-png/ieumro/blob/c4ddb719fec841309949a11181f307a5149d4047/docs/기사점수_알고리즘_설계.md), [공통 데이터 명세서 v0.4](https://github.com/gomsik811-png/ieumro/blob/c4ddb719fec841309949a11181f307a5149d4047/docs/공통_데이터_명세서.md)를 참조했다. 세 링크는 검토한 DB 설계 브랜치의 같은 커밋을 가리킨다.
- 이 폴더에서 재현한 범위는 점수 계산, 모델 학습·추론, 공개 일정의 모의실험이다. 사용자 화면과 DB에서의 배차 확정은 통합 시험 전이다.

[다음 작업 기록 양식](TEMPLATE.md)
