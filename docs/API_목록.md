# 이음로 API 목록

| 항목 | 내용 |
| --- | --- |
| 작성일 | 2026-12-21 |
| 담당 | 류현우 |
| 범위 | 1단계 기본 배차콜, 2단계 자동 추천과 재매칭, 계약서 보기와 서명, 인수증 사진, 정산 조회와 모의 결제 |
| 상태 | 이수성의 1단계 화면 요청 6가지를 반영함(2026-12-21). 1~5장의 API는 구현하고 시험함 |

항목의 자세한 형식은 서버를 켠 뒤 `/api/docs/`에서 확인합니다. 실행 방법은 [backend/README.md](../backend/README.md)에 있습니다.

## 공통 규칙

- 주소는 모두 `/api/`로 시작하고 `/`로 끝납니다. 본문은 JSON입니다.
- 로그인, 토큰 갱신, 가입, 아이디 중복 확인을 빼고 모두 `Authorization: Bearer <access>` 헤더가 필요합니다.
- 시각은 `2026-12-24T09:00:00+09:00`처럼 시간대를 붙입니다. 무게는 kg, 거리는 km, 시간은 분, 금액은 원입니다.
- 차종은 `DRY`(일반)와 `COLD`(냉장), 배차 방식은 `DIRECT`(직접 배차)와 `AUTO`(자동 추천)입니다.

오류는 항상 같은 모양입니다. 화면은 `code`로 구분하고 `message`를 그대로 보여 주면 됩니다.

```json
{
  "code": "NOT_ELIGIBLE",
  "message": "조건이 맞지 않아 이 콜을 받을 수 없습니다.",
  "reasons": [{"code": "CAPACITY", "message": "적재 한도를 넘습니다."}]
}
```

입력 오류(`INVALID_INPUT`)에는 `reasons` 대신 항목별 오류인 `fields`가 붙습니다.

서버 시각은 응답의 `Date` 헤더에서 읽습니다. 웹과 앱에서 읽을 수 있게 허용해 두었습니다.

### 요청과 콜의 공통 모양

요청(2장), 콜(3장), 배차 안의 `request`(4장)는 아래 값을 똑같이 씁니다.

- `request_id`, `revision`, `status`, `dispatch_mode`, `origin`, `destination`
- `required_type`, `cargo_category`(품명), `category_code`(화물 종류 코드, 없으면 `null`), `weight_kg`, `volume_m3`, `allow_consolidation`
- `preferred_at`, `latest_at`, `pickup_at`(지금 적용된 상차 시각), `delivery_deadline_at`
- `load_min`, `drive_min`, `unload_min`, `total_min`, `route_km`, `fare_krw`, `fare_per_km`(소수 첫째 자리까지)

## 1. 회원

| 방법 | 주소 | 사용자 | 내용 |
| --- | --- | --- | --- |
| POST | `/api/auth/signup/` | 누구나 | 화주 또는 기사로 가입 |
| GET | `/api/auth/username-check/?username=` | 누구나 | 아이디 중복 확인. 접속 주소마다 1분에 30번까지 |
| POST | `/api/auth/login/` | 누구나 | `access`(30분)와 `refresh`(7일) 발급 |
| POST | `/api/auth/refresh/` | 누구나 | 새 토큰 발급. 쓴 `refresh`는 다시 쓸 수 없으므로 새 값으로 교체 |
| POST | `/api/auth/logout/` | 회원 | `refresh` 차단 |
| GET | `/api/me/` | 회원 | 역할, 이름. 기사는 연락처, 승인 상태, 콜 받기 여부와 상태 포함 |

아이디 중복 확인은 쓸 수 있으면 `{"available": true}`, 이미 있으면 200과 아래 값을 보냅니다. 형식이 틀리면 가입과 같은 400 `INVALID_INPUT`, 너무 자주 부르면 429 `THROTTLED`입니다. 대소문자는 구분합니다.

```json
{"available": false, "code": "USERNAME_TAKEN", "message": "이미 사용 중인 아이디입니다."}
```

확인한 뒤 다른 사람이 먼저 가입할 수 있으므로 가입할 때 서버가 다시 검사합니다. 화면은 가입의 409 `USERNAME_TAKEN`도 계속 처리해야 합니다.

## 2. 화주

| 방법 | 주소 | 내용 |
| --- | --- | --- |
| GET | `/api/hubs/` | 상하차 거점 목록(기사도 사용) |
| GET | `/api/hubs/path/?origin_hub_id=…&destination_hub_id=…` | 두 거점 사이의 도로 경로 `path`([[위도, 경도], …]). 준비하지 않은 구간이면 빈 목록 |
| POST | `/api/routes/preview/` | 화주가 입력한 주소의 도로 거리, 시간, 통행료와 연결할 거점. 아래 "주소로 등록" |
| GET | `/api/cargo-categories/` | 고를 수 있는 화물 종류 목록(기사도 사용) |
| GET | `/api/requests/` | 내 요청 목록 |
| POST | `/api/requests/` | 화물 등록 |
| GET | `/api/requests/{요청 번호}/` | 요청 상세 |
| POST | `/api/requests/{요청 번호}/cancel/` | 배차 확정 전 취소 |
| POST | `/api/requests/fare/preview/` | 비교 차량과 서버 구간 거리로 참고 운임 계산(화주 전용, 저장 없음) |
| POST | `/api/requests/fare/compare/` | 같은 기사 일정으로 현재·참고·추가 운임별 결과 동시 비교(자동 추천 화주 전용, 저장 없음) |
| POST | `/api/requests/slots/preview/` | A33 등록 전 시각별 후보 수(자동 추천 입력, 저장 없음) |
| GET | `/api/requests/{요청 번호}/slots/` | 시각별 후보 수(자동 추천 요청만) |
| POST | `/api/requests/{요청 번호}/matchings/` | 기사 찾기, 시각을 바꿔 다시 찾기(자동 추천 요청만) |
| PUT | `/api/requests/{요청 번호}/waiting/` | 화주만. 기사 기다리기 켜고 끄기. `{"waiting": true}` |

화물 등록 예시입니다.

```json
{
  "origin_hub_id": "YI",
  "destination_hub_id": "HS",
  "required_type": "DRY",
  "cargo_category": "사과",
  "category_code": "PRODUCE",
  "weight_kg": 2000,
  "preferred_at": "2026-12-24T09:00:00+09:00",
  "latest_at": "2026-12-24T09:00:00+09:00",
  "load_min": 20,
  "unload_min": 20,
  "fare_krw": 110000,
  "dispatch_mode": "DIRECT",
  "submission_id": "6f1c0f5e-2d0b-4b8e-9a53-1f0f4c0b7a11"
}
```

`submission_id`는 등록 화면을 열 때 한 번 만들고, 응답이 없어 다시 보낼 때도 같은 값을 씁니다. 처음이면 201, 같은 번호가 이미 있으면 200과 처음 등록한 요청이 옵니다. 길찾기가 되지 않거나 상차 시각이 지난 뒤에 다시 보내도 처음 결과가 옵니다. 바뀐 입력값은 반영하지 않으므로, 내용을 고쳐 새로 등록할 때는 새 번호를 만듭니다. 같은 번호로 중량, 운임, 차종, 품명, 배차 방식을 바꿔 보내면 409 `SUBMISSION_CONFLICT`입니다. 번호를 보내지 않으면 매번 새로 등록됩니다.

계약서에 옮겨 적는 값도 등록할 때 보낼 수 있습니다. 모두 선택입니다.

| 보낼 값 | 내용 |
| --- | --- |
| `payment_due_on` | 지급 예정일(`YYYY-MM-DD`). 오늘보다 앞이면 400. 콜과 요청 응답에도 있어 기사가 수락하기 전에 볼 수 있음 |
| `loading_requester_name`, `loading_requester_phone` | 화물적재요청자. 화주와 다를 때만 보냄. 연락처만 보내면 400. 계약서에서만 보임 |

화물 종류 목록은 화면에 보여 줄 순서대로 오고, `group_name`으로 묶어 보여 줍니다.

```json
[{"code": "AMBIENT_FOOD", "name": "상온 식품", "group_name": "식품"}]
```

- 고른 종류의 `code`를 등록할 때 `category_code`로 보냅니다. 지금은 선택이며, 목록에 없거나 숨긴 코드를 보내면 400 `INVALID_INPUT`입니다.
- `cargo_category`는 자세한 품명이며 계속 필수입니다. 품명을 따로 받지 않으면 고른 종류의 `name`을 보냅니다.
- 혼적은 품목별 `category_code`로 판정합니다.
  품명이 종류 코드와 같은 문자열이어도 종류를 고르지 않은 품목은 혼적을 보류합니다.
  최초 배차의 기사 순위와 직접 콜 목록에는 이 규칙을 적용하지 않습니다.

화물의 부피는 크기나 부피 중 하나로 보냅니다. 둘 다 비워 둘 수도 있습니다.

| 보낼 값 | 내용 |
| --- | --- |
| `length_cm`, `width_cm`, `height_cm` | 화물 한 개의 가로, 세로, 높이(cm, 소수 첫째 자리까지). 셋을 함께 보냄 |
| `quantity` | 같은 크기의 화물 수. 비우면 1 |
| `volume_m3` | 크기를 모를 때만 보내는 화물 전체의 부피 |

- 크기를 보내면 서버가 `가로 × 세로 × 높이 × 수량 ÷ 1,000,000`으로 계산해 응답의 `volume_m3`로 돌려줍니다. 소수 넷째 자리에서 올립니다.
- `delivery_deadline_at`(배송 마감, 선택)이 예상 하차 시각(희망 상차 시각 + 상차·주행·하차 시간)보다 빠르면 400 `INVALID_INPUT`입니다. 같은 시각이면 등록됩니다.
- 크기와 `volume_m3`를 함께 보내거나 세 변 중 일부만 보내면 400 `INVALID_INPUT`입니다.
- `weight_kg`는 화물 전체의 무게라 수량을 곱하지 않습니다.
- 등록 전 시간대 비교(`slots/preview/`)에도 같은 값을 보냅니다.
- **직접 배차와 자동 추천은 최초 배차의 적재 기준이 같습니다.**
  등록 전 후보 조회, 등록 후 시간대 조회, 제안·재매칭, 수락 시점에 적용합니다.
  수락할 때는 차량 정보를 다시 읽습니다.
- 중량이 한도를 넘거나 총부피가 차량 적재 부피에 서버 적재율(기본 80%)을 곱한 값을 넘으면 `CAPACITY`입니다.
  부피를 입력했는데 차량 적재 부피가 없으면 `MISSING_DATA`입니다.
- 개별 치수가 있으면 높이를 유지한 채 바닥에서 돌려 적재함에 들어가는지 확인합니다.
  들어가지 않으면 `CARGO_DIMENSIONS`, 차량 적재함 치수가 부족하면 `MISSING_DATA`입니다.
  총부피만 보내면 단품 치수를 추정하지 않습니다.
  치수와 수량이 있으면 겹치지 않는 바닥 배치가 확인된 경우만 자동 통과합니다. 두 포장이 적층을 가정해도 들어갈 수 없으면 `CARGO_DIMENSIONS`, 배치를 확인하지 못하면 `CARGO_PLACEMENT_REVIEW`입니다.
  적층 허용 여부·문 크기·고정 공간·하중 분포는 최초 배차에서 보장하지 않습니다.

화주 요청의 목록, 상세, 등록, 취소 응답에는 다시 등록할 수 있도록 현재 차수의 `cargo_input`이 붙습니다.
기사의 콜 목록에는 이 필드를 추가하지 않습니다.

```json
{"volume_m3":"2.5100","cargo_input":{"length_cm":"251.0","width_cm":"100.0","height_cm":"50.0","quantity":2}}
```

- 치수 세 값이 있으면 재등록할 때 그 값과 수량만 보내고 `volume_m3`는 보내지 않습니다.
- 치수 세 값이 모두 `null`이면 수량과 원래 입력한 총부피만 보냅니다. 원래 총부피도 없으면 생략합니다.
- 원본 품목을 하나로 특정할 수 없으면 `cargo_input` 자체가 `null`입니다. 이 경우와 이전 서버에서 필드가 빠진 경우에는 입력 방식을 다시 확인합니다.

목록, 상세, 등록, 취소의 응답에는 공통 모양에 `assignment`가 더 붙습니다. 배차 전이면 `null`입니다. 자동 추천으로 등록하면 기사 찾기까지 한 번에 처리합니다. 등록은 됐는데 기사를 찾지 못했으면(서버 장애) `OPEN`으로 남으므로 `matchings/`로 다시 찾습니다.

```json
{"assignment": {"assignment_id": "asg-…", "contract_status": "PENDING_SIGN", "signed_roles": ["DRIVER"]}}
```

거리와 주행 시간은 서버가 채웁니다. 용인 → 화성, 대전 → 부산, 광주 북구 → 강릉은 정해 둔 시연 값이고, 나머지 거점 사이는 카카오 길찾기로 구합니다. 위치가 없는 가상 거점(서울, 천안, 대구)은 400 `LANE_NOT_SUPPORTED`입니다.

기사를 찾는 중(`OFFERING`)이면 `offering`, 보류(`ON_HOLD`)면 `hold`, 하차를 완료했으면(`COMPLETED`) `settlement`가 붙고, 나머지는 `null`입니다.

```json
{
  "offering": {
    "expires_at": "2026-12-24T07:10:00+09:00",
    "grades": [
      {"grade": "A", "count": 1, "opened": true, "open_at": "2026-12-24T07:00:00+09:00"},
      {"grade": "B", "count": 1, "opened": false, "open_at": "2026-12-24T07:01:00+09:00"},
      {"grade": "C", "count": 0, "opened": false, "open_at": null}
    ],
    "pending_count": 2,
    "rejected_count": 0
  },
  "hold": {"checked_at": "2026-12-24T07:00:00+09:00", "available_slot_count": 2, "reason_codes": ["TOO_EARLY"]},
  "settlement": {"status": "PENDING", "pending_fare_item_count": 1, "last_payment_status": null}
}
```

`available_slot_count`는 지금 시각을 뺀 다른 시각 중 기사가 있는 시각의 수입니다. 확인하지 못했으면 `null`입니다.

### 기사 찾기와 재매칭

```json
{"expected_revision": 1, "pickup_at": "2026-12-24T11:00:00+09:00", "submission_id": "…"}
```

- `pickup_at`을 보내면 상차 시각을 바꾸고 차수를 1 올립니다. **요청 번호는 그대로**이고 이전 콜은 `REVISED`로 닫힙니다.
- `pickup_at`이 없으면 같은 시각으로 다시 찾습니다. 앞서 거절한 기사도 다시 받습니다.
- 응답은 요청 상세와 같은 모양입니다. 후보가 있으면 `OFFERING`, 없으면 `ON_HOLD`입니다.
- 같은 `submission_id`로 다시 보내면 콜을 또 보내지 않습니다.
- 503이면 시각, 차수, 이전 콜이 모두 처음 그대로입니다.

| 응답 | `code` | 뜻 |
| --- | --- | --- |
| 409 | `STALE_REQUEST` | 화면에서 보던 차수가 최신이 아님 |
| 409 | `ALREADY_OFFERING` | 이미 같은 시각으로 찾는 중 |
| 409 | `INVALID_PICKUP` | 허용 범위나 30분 간격을 벗어났거나 지난 시각 |
| 409 | `REQUEST_LOCKED` | 이미 배차되었거나 끝난 요청 |
| 409 | `NOT_AUTO` | 직접 배차 요청 |
| 503 | `LOOKUP_UNAVAILABLE` | 후보를 확인하지 못함 |

### 등록 전 추천 운임

화주가 `POST /api/requests/fare/preview/`로 다음과 같이 보냅니다.
비교용 적재함과 톤급은 등록할 화물의 차량 조건과 구분합니다.

```json
{"origin_hub_id":"DJ","destination_hub_id":"BS","required_type":"COLD","weight_kg":800,"category_code":"CHILLED_FOOD","body_type":"BOX","tonnage_class":"T1"}
```

- `category_code`만 선택 입력입니다.
  거리, 가격, 모델 버전은 입력받지 않습니다.
  화주 외 403, 미인증 401, 미등록 거점·잘못된 코드·허용하지 않은 필드 400입니다.
- 응답에는 `status`, `estimate_krw`, `mae_krw`, `sample_count`, `vehicle_label`, `model_version`, `price_month`, `message`, `route_km`, `distance_source`가 들어갑니다.
  시연 거리 260km의 1톤 냉장탑은 `OK`, 참고 운임 324,500원(원본 모델 324,518원), 검증 표본 5,520행, 평균 절대 오차 22,192원입니다.
  참고 운임만 100원 단위로 반올림하며 50원 경계는 올립니다.
  원본 모델 예측값·검증 오차는 변경하지 않고 화주가 직접 입력하는 운임과 계약·정산 금액은 1원 단위 그대로 유지합니다.
  적용 버튼을 눌러야 화주의 입력값이 바뀝니다.
- 경로 확인 대기(`ROUTE_PENDING`), 차종·화물 미지원(`UNSUPPORTED_VEHICLE`, `UNSUPPORTED_CARGO`), 비교 중량 초과(`WEIGHT_OUT_OF_RANGE`), 거리 범위 밖(`OUT_OF_RANGE`), 모형 장애(`MODEL_UNAVAILABLE`)에서는 HTTP 200과 사유를 반환합니다.
  운임과 오차는 null, 검증 표본 수는 0입니다.
  냉장 식품(`CHILLED_FOOD`)에 일반 차종(`DRY`)을 선택하면 별도 상태 `CARGO_VEHICLE_MISMATCH`를 반환합니다.
  등록·등록 전 후보 비교·운임별 비교에서는 실제 필수 조건 위반으로 HTTP 400(`INVALID_INPUT`, `required_type`)을 반환합니다.
  참고 운임 모델의 미지원 품목과 실제 운송 조건 위반은 구분합니다.
  `distance_source=DEMO`는 시연 구간 거리이며 실제 길찾기까지 확인한 값은 아닙니다.

### 같은 시각의 운임별 추천 비교

`POST /api/requests/fare/compare/`는 신규 화물 등록 화면의 **자동 추천**에서 사용합니다.
`request`에는 등록 전 입력을 넣습니다.
`submission_id`는 빼고 날짜는 시연일에 맞는 미래 시각으로 바꿉니다.

```json
{
  "request": {
    "origin_hub_id": "DJ", "destination_hub_id": "BS",
    "required_type": "COLD", "weight_kg": 800, "category_code": "CHILLED_FOOD", "cargo_category": "냉장 식품",
    "preferred_at": "2026-12-31T10:00:00+09:00", "latest_at": "2026-12-31T11:00:00+09:00",
    "dispatch_mode": "AUTO", "fare_krw": 312000
  },
  "body_type": "BOX", "tonnage_class": "T1", "custom_fare_krw": 364000
}
```

- `evaluated_at`은 공통 평가 시각, `fare_preview`는 위 운임 조회와 같은 형태입니다.
  `scenarios[]`에 `source`, `fare_krw`, 기존 후보 미리보기와 같은 형식의 `slots[]`가 포함됩니다.
  `CURRENT` 312000 → `MODEL` 324500 → `CUSTOM` 364000 순이고, 참고 운임 반올림 후 같은 금액은 먼저 나온 항목 하나만 남깁니다.
- `custom_fare_krw`는 생략 가능하며 입력 시 현재 운임과 동일하게 0원부터 10억 원까지 정수입니다.
  비교용 차량 정보는 시장 운임을 추정할 때만 사용합니다.
  실제 배차 후보는 `request`의 조건을 사용합니다.
- 시장 운임 미지원·모델 장애는 사유와 함께 현재 운임 및 선택한 추가 비교액만 반환합니다.
  후보가 없으면 해당 시각에 0명과 사유를 보냅니다.
  시연 거리 미확인은 400 `LANE_NOT_SUPPORTED`, 조회 장애는 503 `LOOKUP_UNAVAILABLE`입니다.
  미인증 401, 화주 외 403, 직접 배차·등록 번호·클라이언트 거리나 기사 값 등 잘못된 입력은 400입니다.
- 지수 차이는 같은 시각에 같은 모델로 계산한 값에서만 표시합니다.
  실제 수락률로 사용하지 않습니다.
  비교·금액 적용 단계에서 배차를 만들지 않으며 등록할 때 다시 계산합니다.

[출력 예시와 실제 화면](../model/reports/comparison.md) · [서버 계약 시험](../backend/tests/test_fare_compare.py)

### 시각별 후보 수

희망 시각부터 허용 시각까지 30분 간격으로 받을 수 있는 기사 수를 비교합니다. **조회만 하며** 상차 시각, 차수, 제안을 바꾸지 않습니다. 계산은 김명현의 추천 모듈(`model/`)이 합니다.

```json
{
  "request_id": "1042",
  "revision": 1,
  "evaluated_at": "2026-12-21T14:00:00+09:00",
  "selected_pickup_at": "2026-12-24T10:00:00+09:00",
  "slots": [
    {"pickup_at": "2026-12-24T10:00:00+09:00", "expected_unload_at": "2026-12-24T14:00:00+09:00", "eligible_count": 0, "reason_codes": ["TOO_EARLY"]},
    {"pickup_at": "2026-12-24T10:30:00+09:00", "expected_unload_at": "2026-12-24T14:30:00+09:00", "eligible_count": 1, "reason_codes": [],
     "ranking": {"source":"MODEL","model_version":"driver-logit-sim-v1","score":16.7902,"fallback_reason":null,"reasons":["공차 거리·운임 단가·시간 여유·적재율·선호 반영","같은 공개 등급 안에서 비교"]}},
    {"pickup_at": "2026-12-24T11:00:00+09:00", "expected_unload_at": "2026-12-24T15:00:00+09:00", "eligible_count": 2, "reason_codes": [],
     "ranking": {"source":"MODEL","model_version":"driver-logit-sim-v1","score":51.4619,"fallback_reason":null,"reasons":["공차 거리·운임 단가·시간 여유·적재율·선호 반영","같은 공개 등급 안에서 비교"]}}
  ]
}
```

- 위 예시는 기존 운임 312,000원을 사용했습니다.
  적격자가 있으면 등록 전후 모두 `ranking`에 첫 공개 등급 1순위의 비교 지수를 표시합니다.
  `MODEL`은 합성 응답 모델, `SCORE`는 기본 점수식, `DISTANCE`는 거리순입니다.
  점수를 계산할 수 없는 거리순에서는 `score`가 null입니다.
  [모델 동작과 한계](../model/reports/service.md)를 참고하세요.
- 0명인 시각에는 같은 방향의 기사에게 가장 많이 걸린 이유가 옵니다. 동률이면 정해진 순서에서 하나만 선택합니다.
다른 방향의 기사만 조회되면 `ROUTE`, 조회된 기사가 아예 없으면 빈 배열입니다.
- **조회에 실패하면 0명이 아니라 503과 `LOOKUP_UNAVAILABLE`이 옵니다.** 화면에서 "후보 없음"으로 표시하면 안 됩니다.
- 이미 예약이 있는 기사는 다음 상차지까지의 이동 시간을 알 때만 셉니다. 지금은 시연 구간 3개와 같은 장소만 알 수 있어 대부분 제외됩니다.

| 응답 | `code` | 뜻 |
| --- | --- | --- |
| 400 | `TOO_MANY_SLOTS` | 비교할 시각이 96개를 넘음. 자동 추천 등록·등록 전 후보 수·운임 비교도 같은 한도를 적용 |
| 409 | `NOT_AUTO` | 직접 배차 요청 |
| 409 | `STALE_REQUEST` | 이미 배차되었거나 끝난 요청 |
| 503 | `LOOKUP_UNAVAILABLE` | 후보를 확인하지 못함. 다시 시도 |

## 3. 기사

| 방법 | 주소 | 내용 |
| --- | --- | --- |
| PATCH | `/api/driver/me/` | 콜 받기(`accepting_calls`), 이름(`display_name`), 연락처(`contact_phone`) 바꾸기. 바꿀 값만 보냄 |
| GET, POST, DELETE | `/api/driver/location-consent/` | 위치 제공 동의 확인, 동의(`version`), 거두기. 거두면 저장된 실제 위치도 지움 |
| GET | `/api/vehicle-codes/` | 고를 수 있는 적재함 형태(`body_types`)와 톤급(`tonnage_classes`). 화주도 볼 수 있음 |
| GET | `/api/driver/vehicles/` | 내 차량 목록. 등록한 순서 |
| POST | `/api/driver/vehicles/` | 차량 등록 |
| PATCH | `/api/driver/vehicles/{차량 번호}/` | 차량 수정. 바꿀 값만 보냄 |
| GET | `/api/regions/` | 고를 수 있는 지역 목록(`code`, `name`, `full_name`). 화주도 볼 수 있음 |
| GET | `/api/driver/preferred-regions/` | 내 선호 지역. 고르지 않았으면 빈 목록. 신규 자동 추천 점수 입력 |
| PUT | `/api/driver/preferred-regions/` | 선호 지역 저장. `region_codes`로 보낸 목록 전체로 바꾸고, 빈 목록이면 모두 지움. 목록에 없는 지역은 400 `INVALID_INPUT`. 저장 이후 신규 자동 추천에 반영하고 이미 발송된 제안의 점수·공개 등급은 보존 |
| GET | `/api/driver/availability/` | 내 운행 정보 |
| POST | `/api/driver/availability/` | 구간, 차량, 근무 시간 등록 |
| PATCH | `/api/driver/availability/{일정 번호}/` | 운행 정보 수정. 바꿀 값만 보냄 |
| DELETE | `/api/driver/availability/{일정 번호}/` | 운행 정보 삭제. 성공하면 204 |
| GET | `/api/offers/` | 나에게 공개된 추천 콜. 최근 10분 안에 마감된 콜도 포함 |
| GET | `/api/offers/?trip_id={운행 번호}` | 그 운행의 혼적 제안. 추가 순수익이 큰 순서 |
| POST | `/api/offers/{제안 번호}/respond/` | 추천 콜과 혼적 제안 수락, 거절 |
| POST | `/api/trips/{운행 번호}/add-ons/` | 함께 실을 화물 찾기 |
| GET | `/api/calls/` | 직접 배차 콜 목록. `can_accept`와 못 받는 이유 포함 |
| POST | `/api/calls/{요청 번호}/accept/` | 콜 수락 |

차량 등록과 수정의 규칙입니다(#57).

```json
{"plate_no": "99가9999", "body_type": "CARGO", "tonnage_class": "T5", "vehicle_type": "DRY", "capacity_kg": 5000}
```

- 위 다섯 값은 등록할 때 모두 필수입니다. 적재 부피, 적재함 크기, 문 크기는 아래 표와 같은 선택 값이며, 수정할 때 `null`을 보내면 지웁니다.
- 적재함 크기 세 값과 문 크기 두 값은 저장된 값과 합친 결과가 모두 있거나 모두 없어야 합니다. 이미 세 값이 있으면 길이만 보내도 됩니다.
- 응답의 `body_type`, `tonnage_class`가 `null`이면 일정에서 바로 등록한 차량입니다. 형태와 톤급은 저장하고 보여 주기만 하며 배차 판정에는 쓰지 않습니다.
- 이미 만든 계약서의 차량 내용은 차량을 고쳐도 바뀌지 않습니다.

| 응답 | `code` | 뜻 |
| --- | --- | --- |
| 404 | `VEHICLE_NOT_FOUND` | 없는 차량이거나 내 차량이 아님 |
| 409 | `VEHICLE_MISMATCH` | 이미 등록된 차량번호, 또는 다른 기사도 쓰는 차량의 수정 |
| 409 | `VEHICLE_IN_USE` | 아직 끝나지 않은 배차에 쓰는 차량의 수정 |

차량을 고치면 받은 추천 콜을 다시 검사해, 조건이 맞지 않는 콜은 `INELIGIBLE`로 마감합니다.

운행 정보의 `vehicle`에는 `plate_no`, `vehicle_type`, `capacity_kg`를 보냅니다. 아래 값은 선택입니다. 비워 두고 등록한 차량은 나중에 한 번 채울 수 있고, 이미 있는 값과 다르면 `VEHICLE_MISMATCH`입니다.

| 선택 값 | 내용 |
| --- | --- |
| `capacity_volume_m3` | 적재 부피(m³) |
| `cargo_bay_length_m`, `cargo_bay_width_m`, `cargo_bay_height_m` | 적재함 안쪽의 길이, 너비, 높이. **화물 크기(cm)와 달리 m**이며 소수 셋째 자리, 30m까지. 셋을 함께 보냄 |
| `door_width_m`, `door_height_m` | 적재함 문의 너비와 높이(m). 둘을 함께 보냄. 혼적을 찾을 때만 필요 |

이미 등록한 내 차량은 `vehicle` 대신 `vehicle_id`만 보내면 됩니다. `vehicle_id`는 내 차량 목록과 운행 정보 응답의 `vehicle` 안에 있습니다. 일정에 쓴 적 없는 차량도 됩니다. 둘 중 하나만 보냅니다. 등록할 때 `submission_id`(선택)를 함께 보내면 같은 번호로 다시 보내도 한 건만 등록되고, 두 번째부터는 200과 처음 등록한 일정이 옵니다.

수정과 삭제의 규칙입니다.

- 아직 끝나지 않은 배차와 시간·차량이 겹치는 일정은 409 `SCHEDULE_IN_USE`로 막습니다. 운송을 마치면 다시 바꿀 수 있습니다.
- 차량은 바꿀 수 없습니다. 일정을 지우고 새로 등록합니다. `vehicle`이나 `vehicle_id`를 보내면 400입니다.
- 바꾸거나 지우면 이 일정으로 받은 추천 콜을 다시 검사해, 조건이 맞지 않는 콜은 `INELIGIBLE`로 마감합니다.
- 내 일정이 아니거나 이미 지운 일정을 수정하면 404 `SCHEDULE_NOT_FOUND`입니다. 같은 삭제를 다시 보내면 204입니다.
- 삭제한 일정은 추천 이력 때문에 DB에 남기고 목록과 후보에서만 뺍니다. 차량번호의 등록자도 그대로입니다.

적재함 안쪽 크기는 직접 배차와 추천 콜에서 화물의 개별 치수를 검사할 때 사용합니다.
적재 부피는 적재함 크기에서 추정하지 않으므로 따로 보냅니다.
혼적의 구간별 적재량과 문 크기 검사는 별도 기준을 유지합니다.

콜 목록에는 공통 모양에 `can_accept`, `reasons`, `fit`이 더 붙습니다. `fit`은 이 콜을 받았을 때의 시각과 여유입니다.

```json
{
  "can_accept": true,
  "reasons": [],
  "fit": {
    "depart_at": "2026-12-24T08:45:00+09:00",
    "expected_unload_at": "2026-12-24T11:00:00+09:00",
    "work_ends_at": "2026-12-24T12:00:00+09:00",
    "remaining_min": 60,
    "deadhead_km": 6.0,
    "capacity_kg": 3000
  }
}
```

- 받을 수 없는 콜에도 `fit`이 옵니다. 근무 종료를 넘기면 `remaining_min`이 음수입니다.
- 이 구간의 운행 정보를 등록하지 않은 기사에게는 상차지까지의 거리를 알 수 없어 `fit`이 `null`입니다.

수락 결과는 다음과 같습니다.

| 응답 | `code` | 뜻 |
| --- | --- | --- |
| 201 | | 배차 확정 |
| 200 | | 이미 내가 수락한 콜. 기존 배차를 돌려줌 |
| 403 | `NOT_APPROVED` | 승인되지 않은 기사 |
| 409 | `TAKEN` | 다른 기사가 먼저 수락함 |
| 409 | `STALE_REQUEST` | 취소되는 등 모집이 끝난 요청 |
| 409 | `NOT_DIRECT` | 자동 추천 요청이라 콜 목록에서 받을 수 없음 |
| 422 | `NOT_ELIGIBLE` | 조건이 맞지 않음. `reasons` 확인 |

`reasons`의 코드는 기획서 7장과 같습니다: `ROUTE`, `TYPE`, `CAPACITY`, `CARGO_DIMENSIONS`, `CARGO_PLACEMENT_REVIEW`, `TOO_EARLY`, `TOO_LATE`, `OVERLAP`, `MISSING_DATA`, `OFF_DUTY`, `DISTANCE_LIMIT`. 콜 목록에서는 `NOT_APPROVED`도 나올 수 있습니다.

운행 일정이 여러 개면 운송 시간과 겹치는 일정의 사유를 먼저 보냅니다. 이미 끝난 일정은 비교하지 않으며, 남은 일정이 없으면 `MISSING_DATA`입니다.

운송을 예정보다 일찍 끝내도 처음 예약한 시간에는 다른 콜을 받을 수 없습니다(`OVERLAP`). SQL의 기준을 따랐습니다.

### 추천 콜

A등급은 바로, B등급은 60초 뒤, C등급은 그 120초 뒤에 공개합니다. 없는 등급은 기다리지 않고, 공개된 기사가 모두 거절하면 다음 등급을 바로 엽니다. 응답 기한은 10분입니다.

목록에는 공통 모양과 `fit`에 아래 값이 더 붙습니다. 응답할 수 있는 콜이 점수순으로 먼저 오고, 마감된 콜이 뒤에 옵니다. **점수, 등급, 추천 이유, 다음 공개 시각은 보내지 않습니다.**

| 값 | 내용 |
| --- | --- |
| `offer_id` | 응답할 때 쓰는 번호 |
| `response` | `PENDING`(응답 가능), `EXPIRED`, `CANCELLED` |
| `cancel_reason` | 마감된 이유. `TAKEN`, `OVERLAP`, `REVISED`, `REQUEST_CANCELLED`, `INELIGIBLE` |
| `expires_at` | 응답 기한 |

응답은 `{"response": "ACCEPTED"}` 또는 `{"response": "REJECTED"}`를 보냅니다.
화면에서는 PENDING인 콜에만 응답 버튼을 표시합니다.
Q5: 콜 받기를 끄면 기존 미응답 콜은 숨겨지고 응답할 수 없습니다.
OFF 기사를 제외하고 다음 등급 공개를 판단합니다.
전체 유효 후보가 OFF이면 즉시 ON_HOLD이고, `hold.paused_until`에 기존 공통 만료 시각을 표시합니다.
ON으로 바뀌면 최신 차수와 운행 조건을 검증해 유효 콜만 OFFERING으로 복원하며 기한은 연장하지 않습니다.
같은 시각으로 재발송하면 PAUSED_OFFERS(409)를 반환합니다.
새 상차 시각으로 변경하거나 요청을 취소하면 이전 콜은 복원하지 않습니다.

| 응답 | `code` | 뜻 |
| --- | --- | --- |
| 201 | | 수락 확정. 배차 상세와 같은 모양 |
| 200 | | 거절 완료, 또는 이미 내가 수락한 콜을 다시 수락함 |
| 409 | `TAKEN` | 다른 기사가 먼저 수락함 |
| 409 | `EXPIRED` | 응답 기한이 지남 |
| 409 | `OVERLAP` | 확정된 다른 운행과 겹침 |
| 409 | `REVISED`, `REQUEST_CANCELLED` | 화주가 시각을 바꾸거나 취소함 |
| 409 | `OFF_DUTY` | 콜 받기가 꺼져 응답 불가 |
| 409 | `INELIGIBLE` | 운행 정보 등 조건이 바뀜 |
| 409 | `REJECTED` | 이미 거절한 콜을 수락함 |
| 409 | `ALREADY_ACCEPTED` | 이미 수락한 콜을 거절함. `assignment_id`가 함께 옴 |
| 409 | `NOT_OPEN` | 아직 공개되지 않은 콜 |

### 함께 실을 화물 (혼적)

1. `POST /api/trips/{운행 번호}/add-ons/`로 찾습니다. `submission_id`(선택)가 같으면 다시 찾지 않습니다. 처음에 검사할 요청이 하나도 없었으면 다시 찾습니다. 응답은 `trip_id`와 `offer_count`이고, 앞서 찾은 제안은 마감됩니다.
2. `GET /api/offers/?trip_id=`로 봅니다. 조회만으로는 제안이 생기지 않습니다. 추천 콜 목록(`/api/offers/`)에는 섞이지 않습니다.
3. `POST /api/offers/{제안 번호}/respond/`로 수락하거나 거절합니다. 응답 모양은 추천 콜과 같습니다. 수락하면 남은 제안은 `STALE_ROUTE`로 마감되므로 다시 찾습니다.

제안은 추천 콜과 같은 모양에 `add_on`을 더한 것입니다. 이때 `fit`의 `depart_at`과 `deadhead_km`는 null입니다.

| `add_on`의 값 | 내용 |
| --- | --- |
| `trip_id` | 화물을 더할 운행 |
| `operating_costs` | 예상 유류비 `fuel_krw`, 통행료 `toll_krw`, 기타 운행비 `other_krw`의 합이 예상 운행 비용입니다. 총액만 알면 null입니다. |
| `cost_source`, `cost_calculated_at` | 비용 출처와 산정 시각. 시연 제안은 DEMO입니다. |
| `empty_delta_min` | 고정 방문 구간 내 공차 주행 시간 변화(분). 감소하면 음수, 과거 미기록은 null입니다. |
| `additional_profit_krw`, `additional_cost_krw` | 추가 순수익(운임 − 예상 운행 비용), 예상 운행 비용. 화주가 승인하는 추가 비용과 다름 |
| `detour_min`, `trip_ends_at` | 운행이 늦어지는 시간(분), 함께 실었을 때 끝나는 시각 |
| `delivery_slack_min` | 기존 화물의 배송 마감까지 남는 가장 짧은 시간(분) |
| `load_at` | 이 화물의 예상 상차 시작 시각 |
| `segments` | 구간별 `from_hub`, `to_hub`, `before_weight_kg`(지금), `after_weight_kg`(함께 실으면) |

제안하는 화물은 `OPEN`이고 직접 배차이며, 혼적을 허용했고, 운행이 이미 들르는 곳에서 싣고 내리는 요청입니다. 자동 추천 요청은 화주가 기사 찾기를 하므로 넣지 않습니다. 혼적 규칙이 '확인 필요'인 조합도 제안하지 않습니다.

서버는 새 혼적을 결정할 때 기존·추가 화물 모두의 활성 종류 코드와 `CARGO-v1` 규칙을 확인합니다.
동시에 싣는 서로 다른 주문의 모든 품목 쌍이 허용되어야 하며, 위험물은 독차로만 운송합니다.
수락 때 제안에 저장된 버전과 현재 버전을 대조하고, 같은 버전이라도 최신 규칙을 다시 읽습니다.
경로를 확정할 때 DB에서 거부하면 변경을 되돌리고 그 제안만 마감합니다.
자세한 예시는 [#32·#53 검증 기록](협업/명현_혼적_최종확정_20261228.md)에 있습니다.

| 오류 | 뜻 |
| --- | --- |
| 404 `TRIP_NOT_FOUND` | 내 운행이 아님 |
| 409 `TRIP_STARTED` | 상차를 시작했거나 출발 시각이 지남 |
| 409 `OFF_DUTY` | 콜 받기가 꺼져 있음 |
| 409 `CONSOLIDATION_NOT_ALLOWED` | 이미 실을 화물 중 혼적을 허용하지 않은 것이 있음 |
| 409 `VEHICLE_SIZE_REQUIRED` | 차량의 적재 부피, 적재함 크기, 문 크기 중 빈 값이 있음 |
| 409 `REVIEW_REQUIRED` | 조회할 때 기존 화물의 종류가 없거나 비활성, 크기 또는 배송 마감 미확인 |
| 409 `INELIGIBLE` | 수락할 때 종류·규칙이 유효하지 않거나 제안과 현재 버전이 다름. 새로 조회 |
| 409 `STALE_ROUTE` | 운행이 바뀜. 다시 찾기 |

예상 추가 순수익 내림차순으로 제안합니다.
같으면 공차 변화, 운행 증가 시간, 요청 번호가 작은 순서입니다.
1061번은 추가 운임 80,000원 중 예상 운행비 5,000원(3,500원 + 0원 + 1,500원)을 한 번 빼서 75,000원을 표시합니다.
계약 운임은 80,000원입니다.
수락 직전에 금액·비용 출처·기록된 내역 또는 공차 변화가 달라졌으면 409 `INELIGIBLE`로 해당 제안만 닫습니다.
새 제안은 다른 제출 번호로 검색합니다.

추가로 드는 운행 비용은 실제 유류비가 아니라 `backend/dispatch/lanes.py`에 구간별로 적어 둔 가상 값입니다. 값이 없는 구간은 제안하지 않습니다.

## 4. 배차와 운송

화주는 자기 요청의 배차만, 기사는 자기 운송만 볼 수 있습니다.

| 방법 | 주소 | 사용자 | 내용 |
| --- | --- | --- | --- |
| GET | `/api/assignments/` | 회원 | 내 배차 목록 |
| GET | `/api/assignments/{배차 번호}/` | 회원 | 배차 상세 |
| POST | `/api/assignments/{배차 번호}/status/` | 기사 | `LOADED` → `IN_TRANSIT` → `COMPLETED` |
| GET | `/api/assignments/{배차 번호}/location/` | 회원 | 운송 지도. 도로 경로 `path`와 기사의 마지막 위치 `position`. 운송 중이 아니면 `position`은 null |
| POST | `/api/assignments/{배차 번호}/location/` | 기사 | 현재 위치 `lat`, `lon` 보내기. 운송 중이 아니면 409 `NOT_IN_TRANSIT`, 동의하지 않았으면 409 `LOCATION_CONSENT_REQUIRED`. `simulated`는 시연 서버에서만 |
| POST | `/api/assignments/{배차 번호}/proofs/` | 기사 | 인수증 사진 올리기 |
| GET | `/api/assignments/{배차 번호}/proofs/{사진 번호}/` | 회원 | 인수증 사진 보기 |

배차에는 `trip_id`, `contract_status`, `signed_roles`, `depart_at`(상차지로 출발해야 하는 시각), `expected_unload_at`(지금 예정된 하차 완료 시각)이 들어 있습니다. 화주의 요청에 붙는 `assignment`에도 같은 `expected_unload_at`이 있습니다. 다른 화물을 함께 실으면 늦어질 수 있으며, 계약서의 `terms.expected_dropoff_at`은 계약한 때의 시각 그대로 남습니다. 단계별로 실제 처리한 시각은 `loaded_at`(상차 완료), `in_transit_at`(운송 시작), `completed_at`(하차 완료)이며, 아직이면 `null`입니다. 수락 응답도 같은 모양입니다.

`LOADED`에는 상차 완료를 누른 곳의 `lat`, `lon`을 함께 보낼 수 있습니다. 위치 제공에 동의하지 않은 기사의 위치는 저장하지 않고 상차만 처리합니다. 화주는 운송 지도의 `loading_gap_km`(상차지까지의 직선거리)로 봅니다.

순서를 건너뛰면 `INVALID_STATUS`, 양쪽이 서명하기 전에 상차하면 `CONTRACT_NOT_SIGNED`로 막습니다.

함께 실은 화물은 서버에서 잠근 최신 확정 경로 순서대로 상차, 출발, 도착, 인수 확인을 처리합니다.
순서가 틀리면 기사에게 409 `WRONG_ROUTE_ACTION`과 먼저 처리할 요청 번호 `next_request_id`가 옵니다.
경로 차수가 일치하지 않으면 409 `STALE_ROUTE`, 순서를 판단할 수 없으면 409 `ROUTE_REVIEW_REQUIRED`입니다.
두 경우에는 상태를 저장하지 않고 최신 배차 목록을 다시 확인합니다.
기사에게는 지금 처리할 화물만 `is_next=true`이고, 순서를 확인할 수 없는 운행의 화물은 모두 `false`입니다.
화주에게는 항상 `true`이며 승인 중 오류가 나도 다른 화물 번호를 알려 주지 않습니다.
이미 성공한 동일 단계의 재전송은 기존 응답 정책을 유지합니다.

### 인수증 사진 (기획서 D-8, 권장 기능)

하차지에 도착한 뒤 기사가 한 장씩 올립니다. 다른 API와 달리 본문이 JSON이 아니라 `multipart/form-data`입니다.

| 보낼 값 | 내용 |
| --- | --- |
| `image` | JPG 또는 PNG, 10MB까지. 배차마다 10장까지 |
| `submission_id` | 선택. 같은 번호로 다시 보내면 200과 처음 올린 사진을 돌려줌 |

처음 올리면 201과 아래 값이 옵니다. 배차의 `proofs`에도 올린 순서대로 같은 모양이 들어갑니다. 사진이 없으면 빈 목록입니다.

```json
{"proof_id": "proof-…", "url": "/api/assignments/asg-…/proofs/proof-…/", "registered_at": "2026-12-24T11:05:00+09:00"}
```

- **`<img src>`에 `url`을 바로 넣으면 보이지 않습니다.** 배차의 화주와 기사만 볼 수 있어 로그인 토큰이 필요합니다. `fetch`로 토큰을 붙여 받은 뒤 `URL.createObjectURL()`로 만든 주소를 넣습니다.
- 촬영 위치 같은 부가 정보는 지우고, 큰 사진은 긴 쪽을 3,000px로 줄여 저장합니다.
- 올린 사진을 지우거나 바꾸는 API는 없습니다.

| 응답 | `code` | 뜻 |
| --- | --- | --- |
| 400 | `INVALID_IMAGE` | JPG나 PNG 사진이 아님 |
| 400 | `FILE_TOO_LARGE` | 10MB나 6,000만 화소를 넘음 |
| 409 | `NOT_ARRIVED` | 아직 하차지에 도착하지 않음 |
| 409 | `TOO_MANY_PROOFS` | 이미 10장을 올림 |

### 기사 기다리기

배차가 보류된(`ON_HOLD`) 자동 추천 요청에서 켜면, `run_offers`가 10초마다 새 기사를 찾아 **같은 상차 시각으로** 추천 콜을 보냅니다. 화주가 화면을 닫아도 됩니다.

- **콜을 받은 적이 없는 기사에게만** 보냅니다. 거절했거나 놓친 기사에게는 다시 가지 않습니다. 그 기사에게도 보내려면 화주가 "현재 시각으로 다시 찾기"를 누릅니다.
- 상차 시각이 지나면 찾지 않습니다. 콜 받기를 끈 기사의 콜이 남아 있으면 그 콜이 끝난 뒤에 찾습니다.
- 켰는지는 요청의 `waiting`으로 옵니다. 직접 배차는 `NOT_AUTO`, 배차가 확정됐거나 끝난 요청은 `REQUEST_LOCKED`입니다.

### 주소로 등록

상차지와 하차지는 곳마다 **거점(`origin_hub_id`)이나 주소(`origin_address`, `origin_lat`, `origin_lon`) 중 하나**를 보냅니다. 하차지는 `destination_`으로 시작합니다. 화물 등록, 등록 전 후보 수, 운임 조회, 운임 비교, `routes/preview/`가 모두 같은 모양을 받습니다.

- 도로 거리와 시간은 서버가 **카카오 길찾기**로 구합니다. 같은 구간은 6시간 동안 다시 묻지 않습니다. 거점만 골라도 정해 둔 시연 구간이 아니면 같은 방법으로 구합니다.
- 매칭은 주소에서 **20km 안의 가장 가까운 거점**으로 합니다. 거점은 서버가 정하며 화면이 함께 보낸 값은 쓰지 않습니다.
- 상차지까지의 거리와 이동 시간은 기사가 등록한 거점까지의 값에 **거점에서 입력한 주소까지**를 더합니다. 직선거리에 1.4를 곱하고, 처음 10km는 시속 25km, 그 뒤는 시속 60km로 봅니다(#43). 거점을 지나는 길로 계산해 실제보다 조금 멀게 나올 수 있습니다.
- 주소를 입력한 화물은 아직 혼적할 수 없습니다(`allow_consolidation`이 `true`면 400).
- 주소로 등록한 요청은 `origin`과 `destination`의 `name`, `address`, `area`, `lat`, `lon`이 그 주소의 값이고 `by_address`가 `true`입니다. **콜과 추천 콜에는 도로명 앞의 행정구역까지만, 좌표는 소수 둘째 자리까지만** 나갑니다. 배차된 기사와 화주에게는 전체 주소가 나갑니다.
- 계약서의 상·하차지에도 입력한 주소가 들어갑니다. 받는 사람의 이름(`receiver_name`)도 들어가고 연락처는 넣지 않습니다.

`POST /api/routes/preview/`의 응답입니다. 가까운 거점이 없어도 거리는 알려 주며, 이때 `problem`에 등록할 수 없는 이유가 옵니다.

```json
{
  "origin_area": "용인", "destination_area": "화성",
  "origin_hub": {"hub_id": "YI", "area": "용인"}, "destination_hub": {"hub_id": "HS", "area": "화성"},
  "route_km": 60.1, "drive_min": 58, "toll_krw": 5800, "problem": null
}
```

| 응답 | `code` | 뜻 |
| --- | --- | --- |
| 400 | `PLACE_NOT_SERVED` | 20km 안에 거점이 없음 (등록, 후보 수, 운임 비교) |
| 400 | `SAME_HUB` | 두 곳이 같은 거점에 속함 |
| 400 | `ROUTE_NOT_FOUND` | 두 곳을 잇는 도로가 없음 |
| 503 | `ROUTE_UNAVAILABLE` | 카카오가 답하지 않거나 `KAKAO_REST_KEY`가 없음 |

주소는 도로명주소 **팝업 API**로 고릅니다. 팝업은 고른 주소를 `POST /api/address/chosen/`으로 보내고, 그 페이지가 등록 화면에 알린 뒤 닫힙니다. 좌표는 화면이 카카오맵 SDK로 구합니다.

| 키 | 넣는 곳 | 쓰는 일 |
| --- | --- | --- |
| `KAKAO_REST_KEY` | `backend/.env` | 도로 거리와 시간 |
| `VITE_KAKAO_MAP_KEY` | `frontend/.env` | 지도, 주소의 좌표 |
| `VITE_JUSO_POPUP_KEY` | `frontend/.env` | 도로명주소 팝업. 없으면 "주소 찾기"가 나오지 않고 거점만 고름 |

### 인수 번호 확인 (이슈 72)

받는 사람이 알려 준 번호나 화주의 승인으로 하차를 완료합니다. **번호는 기사와 화주의 응답 어디에도 넣지 않고**, 시연용 `receiver-messages/`에서만 보입니다.

| 방식 | 주소 | 누가 | 하는 일 |
| --- | --- | --- | --- |
| PUT | `/api/requests/{요청 번호}/receiver/` | 화주 | 받는 사람의 이름과 휴대폰(`receiver_name`, `receiver_phone`). 하차 완료 전까지 고칠 수 있음. 등록할 때 함께 보내도 됨 |
| POST | `/api/assignments/{배차 번호}/arrive/` | 기사 | 하차지 도착. 받는 사람에게 번호를 보냄 |
| POST | `/api/assignments/{배차 번호}/receipt-code/send/` | 회원 | 번호 다시 보내기. 이전 번호는 무효 |
| POST | `/api/assignments/{배차 번호}/receipt-code/verify/` | 기사 | `code` 숫자 6자리. 맞으면 하차 완료 |
| POST | `/api/assignments/{배차 번호}/receipt-exception/` | 기사 | 번호를 받지 못했을 때 `reason`으로 화주에게 승인 요청. 사진을 먼저 올려야 함 |
| POST | `/api/assignments/{배차 번호}/receipt-exception/decide/` | 화주 | `status`가 `APPROVED`면 하차 완료, `REJECTED`면 `reject_reason` 필수 |
| GET | `/api/requests/{요청 번호}/receiver-messages/` | 화주 | 받는 사람 휴대폰(시연). `DATA_MODE`가 `DEMO`가 아니면 404 |

배차와 화주 요청의 `assignment`에 아래 `receipt`가 붙습니다.

```json
{
  "receiver_name": "김인수", "receiver_phone": "010-1234-5678",
  "arrived_at": "2026-12-31T10:52:00+09:00",
  "code": {"status": "SENT", "expires_at": "2026-12-31T11:22:00+09:00", "remaining_attempts": 5, "resend_at": "2026-12-31T10:53:00+09:00"},
  "exception": null, "confirmed_at": null, "confirmed_by": null
}
```

- `code.status`: `SENT` 입력 대기, `EXPIRED` 30분이 지남, `LOCKED` 5번 틀림. 보낸 번호가 없으면 `code`가 `null`입니다.
- `exception.status`: `PENDING`, `APPROVED`, `REJECTED`. 기다리는 동안 번호로 확인하면 요청은 더 보여 주지 않고 `null`이 됩니다.
- `confirmed_by`: `CODE` 번호로 확인, `SHIPPER` 화주가 승인
- 번호는 1분 간격으로, 받는 휴대폰마다 처음 보낸 것을 포함해 5번까지 보냅니다. 도착한 뒤 화주가 이름이나 휴대폰을 고치면 이전 번호는 무효가 되고 새 번호를 바로 보냅니다.
- `status/`로 `COMPLETED`를 직접 보내면 도착을 눌렀는지와 상관없이 `RECEIPT_REQUIRED`로 막습니다. 서버를 거치지 않아도 DB가 막습니다(`0024`). 화면은 도착을 거쳐야만 하차를 끝낼 수 있습니다.

| 응답 | `code` | 뜻 |
| --- | --- | --- |
| 409 | `NOT_IN_TRANSIT`, `NOT_ARRIVED` | 운송 중이 아님, 도착을 누르지 않음 |
| 409 | `WRONG_ROUTE_ACTION` | 함께 실은 화물 중 먼저 처리할 것이 있음 |
| 409 | `ROUTE_REVIEW_REQUIRED` | 운송 순서 확인 필요. 다시 조회하고 문제가 지속되면 담당자에게 문의 |
| 409 | `STALE_ROUTE` | 잠근 운행의 경로 차수와 조회 결과가 다름. 최신 운행 다시 조회 |
| 422 | `CODE_MISMATCH` | 번호가 틀림. `remaining_attempts`가 함께 옴 |
| 409 | `CODE_EXPIRED`, `CODE_LOCKED` | 유효 시간이 지남, 잠김. 다시 보내야 함 |
| 409 | `NO_RECEIVER`, `SEND_UNAVAILABLE` | 받는 사람이 없음, 시연이 아니라 보낼 수 없음 |
| 429 | `RESEND_TOO_SOON`, `RESEND_LIMIT` | 1분이 지나지 않음, 5번을 모두 보냄 |
| 409 | `PROOF_REQUIRED`, `NO_PENDING_EXCEPTION`, `ALREADY_CONFIRMED` | 사진이 없음, 기다리는 요청이 없음, 이미 확인함 |

### 추가 비용 (기획서 S-7, D-7)

| 방법 | 주소 | 사용자 | 내용 |
| --- | --- | --- | --- |
| POST | `/api/assignments/{배차 번호}/fare-items/` | 기사 | 추가 비용 올리기 |
| POST | `/api/fare-items/{비용 번호}/decide/` | 화주 | 승인, 반려 |

```json
{"item_type": "대기료", "amount_krw": 20000, "reason": "하차지에서 40분 대기", "submission_id": "화면이 만든 번호"}
```

양쪽이 서명한 뒤부터 정산이 끝나기 전까지 올릴 수 있습니다. 올린 비용은 고치거나 지울 수 없으므로, 잘못 올렸으면 화주가 반려한 뒤 새로 올립니다. `submission_id`는 인수증과 같게 처리해 처음이면 201, 같은 번호가 이미 있으면 200과 처음 올린 비용이 옵니다.

승인은 `{"status": "APPROVED"}`, 반려는 `{"status": "REJECTED", "reject_reason": "사유"}`를 보냅니다. 같은 결정을 다시 보내면 200과 처음 결과가 옵니다. 등록과 처리의 응답은 모양이 같습니다.

```json
{"fare_item_id": "fare-…", "item_type": "대기료", "amount_krw": 20000, "reason": "하차지에서 40분 대기", "status": "PENDING", "reject_reason": null}
```

| 응답 | `code` | 뜻 |
| --- | --- | --- |
| 404 | `FARE_ITEM_NOT_FOUND` | 없는 비용이거나 자기 요청의 비용이 아님 |
| 409 | `CONTRACT_NOT_SIGNED` | 양쪽이 아직 서명하지 않음 |
| 409 | `ALREADY_DECIDED` | 이미 다르게 처리한 비용 |
| 409 | `SETTLED` | 정산을 마친 배차 |

항목 이름은 종류를 정하기 전까지 자유 입력(50자)입니다. 한 배차의 비용 목록은 아래 정산 조회의 `fare_items`에서 봅니다.

## 5. 계약

| 방법 | 주소 | 사용자 | 내용 |
| --- | --- | --- | --- |
| GET | `/api/assignments/{배차 번호}/contract/` | 회원 | 배차와 함께 자동 생성된 계약서 |
| POST | `/api/assignments/{배차 번호}/contract/sign/` | 회원 | 계약서의 `content_sha256`을 그대로 보내 서명 |

`terms`는 수락한 조건의 사본이라 나중에 요청, 차량, 프로필이 바뀌어도 그대로입니다. 이미 만든 계약서도 새로 만들지 않습니다.

| 값 | 내용 |
| --- | --- |
| `payment_due_on` | 지급 예정일. 정하지 않았으면 `null` |
| `created_at`, `signatures` | 계약서를 만든 시각, 서명한 쪽(`role`)과 시각(`signed_at`) |
| `terms.loading_requester` | 화물적재요청자의 `name`, `phone`. 따로 적지 않았으면 화주 |
| `terms.vehicle.body_type`, `terms.vehicle.tonnage_class` | 적재함 형태와 톤급의 **이름**(예: 윙바디, 3.5톤). 등록하지 않았으면 `null` |
| `terms.cargo[].category`, `category_name` | 품명, 화물 종류의 이름. 종류를 고르지 않았으면 `null` |
| `terms.pickup_at`, `terms.expected_dropoff_at` | 상차와 하차 예정 시각. 혼적은 제안에서 본 예정 시각 |

내용이 바뀐 계약서에 서명하면 `STALE_CONTRACT`가 나옵니다. 계약서를 다시 불러와 확인한 뒤 서명합니다.

### 정산과 모의 결제 (기획서 S-9, C-7, C-9)

| 방법 | 주소 | 사용자 | 내용 |
| --- | --- | --- | --- |
| GET | `/api/assignments/{배차 번호}/settlement/` | 회원 | 비용, 정산액, 결제 기록 |
| POST | `/api/assignments/{배차 번호}/payments/` | 화주 | 모의 결제. 실제 돈은 오가지 않음 |

하차를 완료하면 정산이 `PENDING`으로 생기고, 결제가 승인되면 `COMPLETED`가 됩니다. 하차 전에는 `status`가 `null`이고 금액은 예정액입니다. `shipper` 묶음(수수료, 결제액, 결제 기록)은 화주에게만 보내고 기사에게는 `null`입니다.

```json
{
  "status": "PENDING", "contract_fare_krw": 312000, "approved_extra_krw": 20000, "settlement_krw": 332000,
  "settled_at": null,
  "fare_items": [{"fare_item_id": "fi-1", "item_type": "대기료", "amount_krw": 20000, "reason": "하차지에서 40분 대기", "status": "APPROVED", "reject_reason": null}],
  "shipper": {"fee_rate": 0.05, "fee_krw": 16600, "total_krw": 348600, "payments": []}
}
```

수수료율은 서버의 `PLATFORM_FEE_RATE`이며 정해지기 전까지 5%입니다. 결제할 때의 요율과 금액을 함께 저장하므로 요율을 바꿔도 이전 결제는 그대로입니다.

결제 요청은 아래와 같습니다. `total_krw`에는 화면에 보이던 결제액을 보냅니다.

```json
{"payment_key": "화면이 만든 번호", "total_krw": 348600, "card": "APPROVE"}
```

| `card` | 결과 |
| --- | --- |
| `APPROVE` | 승인 |
| `DECLINE` | 거절 |
| `NO_RESPONSE` | 응답 없음(`REQUESTED`). 같은 번호로 다시 보내면 승인 |

응답은 결제 한 건이며 `payments`에도 같은 모양으로 들어갑니다.

```json
{"payment_id": "pay-…", "payment_key": "…", "status": "DECLINED", "card": "DECLINE", "total_krw": 348600, "mock_transaction_id": "MOCK-…", "failure_reason": "카드사에서 승인을 거절했습니다.", "requested_at": "…", "responded_at": "…"}
```

| 응답 | 뜻 | 화면이 할 일 |
| --- | --- | --- |
| 201 | 결제를 마침. **거절도 201**이므로 `status`를 확인 | `DECLINED`면 새 `payment_key`로 다시 결제 |
| 202 | `REQUESTED`. 결과를 받지 못함 | 같은 `payment_key`로 다시 보내 확인. 새로 고쳤으면 정산 조회의 `payments`에서 번호를 찾음 |
| 200 | 이미 보낸 번호. 처음 결제의 결과 | 201과 같음 |
| 409 `NOT_COMPLETED` | 아직 하차를 완료하지 않음 | |
| 409 `FARE_ITEM_PENDING` | 승인 대기 중인 추가 비용이 있음 | 비용부터 처리 |
| 409 `AMOUNT_CHANGED` | 보고 있던 금액이 바뀜 | 다시 조회 |
| 409 `PAYMENT_IN_PROGRESS` | 다른 결제의 결과를 기다리는 중 | 새 결제를 만들지 않음 |
| 503 `PAYMENT_UNAVAILABLE` | 시연이 아닌 요청. 모의 결제로 실제 정산을 끝내지 않음 | 실제 결제를 연결할 때까지 결제할 수 없음 |
| 409 `SETTLED` | 이미 결제를 마침 | 다시 조회 |

결과를 기다리는 동안 추가 비용을 등록하거나 처리하면 DB가 `PAYMENT_IN_PROGRESS`로 막습니다.

## 6. 다음에 추가할 것

| 마감 | API |
| --- | --- |
| 12/29 | 알림 토큰 등록 |

## 7. 함께 정할 것

- [x] **이수성:** 화면에 더 필요한 항목이 있나요? → 6가지 반영 (2026-12-21)
- [ ] **이수성:** 인수증 사진의 형식과 제한이 화면과 맞나요?
- [x] **김승민:** SQL 초안을 Django 마이그레이션으로 그대로 실행하는 방식으로 확정하나요? → 확정 (2026-12-22)
- [ ] **김승민:** 구간별 거리와 주행 시간을 저장할 테이블이 없습니다. 지금은 코드에 적어 두었습니다. 테이블을 추가하나요?
- [x] **김명현:** 화물의 부피를 입력했는데 차량의 부피 한도가 없으면 어떻게 하나요? → 시간대 비교와 직접 수락 모두 `MISSING_DATA`로 제외 (2026-12-22, #24)
- [ ] **김승민, 김명현:** 예약된 기사의 다음 상차지까지 이동 시간을 어디서 가져오나요?
- [ ] **김명현:** 직접 수락 때 쓰는 기사 한 명의 조건 검사를 추천 모듈의 함수로 바꿔도 되나요?
- [ ] **팀:** 가입한 기사를 누가 승인하나요? 지금은 시연 모드에서만 바로 승인합니다.
