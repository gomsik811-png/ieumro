# 이음로 웹

화주 웹과 기사 화면입니다. 1041번 같은 화물을 직접 배차로 등록하고, 수락, 계약 서명, 상차부터 하차까지 진행할 수 있습니다.

화면과 버튼의 기준은 `docs/기능_명세서.md`, 모양의 기준은 [design/](../design/화면설계.md)입니다.

## 실행

Node.js 22.22 이상이 필요합니다.

```bash
npm install
```

**서버 없이 화면만 볼 때.** 모의 서버로 실행합니다. 아이디는 `shipper`, `d1`, `d3`이고 비밀번호는 아무 값이나 됩니다. 주소에 `?reset`을 붙이면 처음 상태로 돌아갑니다.

```bash
npm run dev:mock
```

**실제 서버에 연결할 때.** [backend/README.md](../backend/README.md)대로 백엔드를 켠 뒤 실행합니다. 백엔드 주소가 다르면 `.env.example`을 `.env`로 복사해 `API_TARGET`을 바꿉니다.

```bash
npm run dev
```

`http://localhost:5173`을 엽니다. 로그인은 탭마다 따로 보관하므로, 한 브라우저의 두 탭에서 화주와 기사로 각각 로그인해 함께 볼 수 있습니다.

## 시험

```bash
npm run lint
npm run typecheck
npm test
```

전체 흐름은 브라우저로 시험합니다. 처음 한 번 `npx playwright install --with-deps chromium-headless-shell`이 필요합니다.

```bash
E2E_MODE=mock npm run e2e
```

실제 서버로 시험하면 **요청과 배차가 만들어집니다.** 팀원이 쓰는 DB가 아니라 따로 만든 DB에서, `seed_demo --reset` 직후에 실행하세요.

```bash
API_TARGET=http://127.0.0.1:8055 DEMO_PASSWORD=시연비밀번호 npm run e2e
```

## 구조

| 위치 | 맡을 일 |
| --- | --- |
| `src/auth`, `src/driver`, `src/shipper` | 화면. 배치와 입력 |
| `src/features` | 조회와 변경. 버튼 하나는 변경 API 하나만 부름 |
| `src/shared/ui` | 노선 표지판, 시간 띠, 계약서 같은 공통 부품 |
| `src/shared/state` | 서버 값을 화면용으로 바꾸는 순수 함수 |
| `src/shared/api` | 통신, 토큰 갱신, 오류 구분 |
| `src/mocks` | 모의 서버. 배포 빌드에는 들어가지 않음 |

화면에서 `shared/api/client`를 직접 가져오거나 `fetch`를 쓰면 `npm run lint`가 실패합니다. 조건 검사, 시간 겹침, 금액은 화면에서 계산하지 않고 서버 값을 씁니다.

## 서버 형식이 바뀌었을 때

백엔드를 켠 상태에서 타입을 다시 만들고 `npm run typecheck`로 어긋난 곳을 찾습니다. `schema.d.ts`는 직접 고치지 않습니다.

```bash
npm run api:types
```

TypeScript는 5.9에 고정했습니다. `openapi-typescript`가 6 이상을 지원하지 않습니다.

## 아직 없는 것

추천 콜, 시간대 비교, 추가 비용, 정산과 결제, 혼적은 서버 API가 생기면 추가합니다. 자동 추천(`AUTO`) 요청은 목록에 보이지만 기사를 찾지 않습니다. 안드로이드 앱은 아직 만들지 않았습니다.
