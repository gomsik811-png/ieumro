import { cleanup, fireEvent, screen, waitFor, within } from '@testing-library/react'
import { http, HttpResponse } from 'msw/http'
import { setupServer } from 'msw/node'
import { Route, Routes } from 'react-router'
import { afterAll, afterEach, beforeAll, expect, it, vi } from 'vitest'
import { handlers } from '@/mocks/handlers'
import { renderAs } from '@/mocks/testing'
import type { components } from '@/shared/api/schema'
import ShipperRoutes from './routes'

vi.stubGlobal('matchMedia', () => ({ matches: true }))
const server = setupServer(...handlers)
beforeAll(() => server.listen())
afterEach(() => { cleanup(); server.resetHandlers() })
afterAll(() => server.close())

// 모의 응답으로 화면과 HTTP 요청만 검사한다. 운임·추천 지수는 실제 모델 평가값이 아니다.
const farePath = '*/api/requests/fare/preview/'
const fare = {
  status: 'OK', estimate_krw: 132500, mae_krw: 12800, sample_count: 2456,
  vehicle_label: '3.5톤 윙바디', model_version: 'test-fare', price_month: '2026-11',
  message: '시장 예상 운임입니다. 실제 계약액과 다를 수 있습니다.', route_km: 55, distance_source: 'DEMO',
} satisfies components['schemas']['FarePreview']

function show(id = 'new') {
  renderAs('shipper', `/shipper/requests/${id}`, <Routes><Route path="/shipper/*" element={<ShipperRoutes />} /></Routes>)
}
const change = (name: string, value: string) => fireEvent.change(screen.getByLabelText(name), { target: { value } })
const click = (name: string) => fireEvent.click(screen.getByRole('button', { name }))
const manual = () => screen.getByLabelText<HTMLInputElement>('운임(원)').value
async function openQuote() {
  show()
  await screen.findByLabelText('상차지')
  change('상차지', 'YI')
  change('하차지', 'HS')
  change('중량(kg)', '500')
  change('화물 종류', 'AMBIENT_FOOD')
  change('운임(원)', '110000')
  change('받는 사람', '김인수')
  change('받는 사람 휴대폰', '010-1234-5678')
  click('추천 운임 보기')
  await screen.findByLabelText('비교용 적재함')
  change('비교용 적재함', 'WING')
  change('비교용 톤급', 'T3_5')
}

it('비교용 차량으로 운임을 조회하고 근거와 오차를 확인한 뒤 선택한 금액만 등록한다', async () => {
  const quotes: unknown[] = []
  const saved: unknown[] = []
  server.use(
    http.post(farePath, async ({ request }) => { quotes.push(await request.json()); return HttpResponse.json(fare) }),
    http.post('*/api/requests/', async ({ request }) => {
      saved.push(await request.json())
      return HttpResponse.json({ code: 'INVALID_INPUT', message: '저장 요청 확인' }, { status: 400 })
    }),
  )
  await openQuote()
  expect(quotes).toHaveLength(0)
  click('추천 운임 확인')
  const panel = within(screen.getByRole('region', { name: '추천 운임' }))
  expect(await panel.findByText('132,500원')).toBeTruthy()
  expect(panel.getByText(/3.5톤 윙바디 · 시연 거리 55km/)).toBeTruthy()
  expect(panel.getByText(/2026-11 기준 · 해당 차량 검증 표본 2,456건/)).toBeTruthy()
  expect(panel.getByText('평균 절대 오차 12,800원')).toBeTruthy()
  expect(panel.getByText(fare.message)).toBeTruthy()
  expect(quotes).toEqual([{
    origin_hub_id: 'YI', destination_hub_id: 'HS', required_type: 'DRY', weight_kg: 500,
    category_code: 'AMBIENT_FOOD', body_type: 'WING', tonnage_class: 'T3_5',
  }])
  expect(manual()).toBe('110000')
  click('이 금액 적용')
  expect(manual()).toBe('132500')
  expect(saved).toHaveLength(0)
  click('콜 목록에 올리기')
  await screen.findByText('저장 요청 확인')
  expect(saved).toHaveLength(1)
  expect(saved[0]).toMatchObject({ fare_krw: 132500, weight_kg: 500 })
  expect(saved[0]).not.toHaveProperty('body_type')
  expect(saved[0]).not.toHaveProperty('tonnage_class')
})

it('상하차지·중량·화물·차종·적재함·톤급을 바꾸면 이전 추천을 적용할 수 없다', async () => {
  server.use(http.post(farePath, () => HttpResponse.json(fare)))
  await openQuote()
  const changes = [
    ['상차지', 'DJ'], ['하차지', 'BS'], ['중량(kg)', '600'], ['화물 종류', 'PRODUCE'],
    ['비교용 톤급', 'T5'], ['비교용 적재함', 'CARGO'], ['차종', 'COLD'],
  ] as const
  for (const [label, value] of changes) {
    click('추천 운임 확인')
    await screen.findByText('이 금액 적용')
    change(label, value)
    expect(screen.queryByText('이 금액 적용')).toBeNull()
    if (label === '비교용 적재함') change('비교용 톤급', 'T1')
  }
  expect(manual()).toBe('110000')
  expect(screen.queryByRole('option', { name: '카고' })).toBeNull()
  change('비교용 적재함', 'BOX')
  expect(screen.queryByRole('option', { name: '1.4톤' })).toBeNull()
  expect(screen.getByLabelText('비교용 톤급')).toHaveProperty('value', '')
})

it('적용 뒤 조건을 바꿔도 운임을 임의로 바꾸지 않고 다시 확인하도록 안내한다', async () => {
  server.use(http.post(farePath, () => HttpResponse.json(fare)))
  await openQuote()
  click('추천 운임 확인')
  fireEvent.click(await screen.findByText('이 금액 적용'))
  click('추천 운임 닫기')
  change('하차지', 'BS')
  expect(screen.getByText(/이전에 적용한 운임/)).toBeTruthy()
  expect(manual()).toBe('132500')
  change('운임(원)', '124000')
  expect(screen.queryByText(/이전에 적용한 운임/)).toBeNull()
  expect(manual()).toBe('124000')
})

it('입력 변경 후 원래 중량으로 되돌려도 이전 조회의 늦은 응답을 새 결과로 쓰지 않는다', async () => {
  const pending = Promise.withResolvers<void>()
  let sent = 0
  server.use(http.post(farePath, async () => {
    if (++sent === 1) {
      await pending.promise
      return HttpResponse.json(fare)
    }
    return HttpResponse.json({ ...fare, estimate_krw: 149000 })
  }))
  await openQuote()
  click('추천 운임 확인')
  await waitFor(() => expect(sent).toBe(1))
  expect(screen.getByText('운임을 확인하는 중')).toHaveProperty('disabled', true)
  change('중량(kg)', '1.5')
  expect(screen.getByText(/중량을 1kg 이상/)).toBeTruthy()
  change('중량(kg)', '500')
  click('추천 운임 확인')
  pending.resolve()
  await screen.findByText('149,000원')
  click('이 금액 적용')
  expect(manual()).toBe('149000')
})

it.each([
  ['ROUTE_PENDING', null, '경로 확인 대기 중입니다.'],
  ['UNSUPPORTED_VEHICLE', 132500, '해당 차량의 자료가 없습니다.'],
  ['OK', null, '금액을 확인할 수 없습니다.'],
] as const)('운임을 적용할 수 없는 응답이면 수동 입력을 유지한다 (%s)', async (status, estimate_krw, message) => {
  server.use(http.post(farePath, () => HttpResponse.json({ ...fare, status, estimate_krw, message })))
  await openQuote()
  click('추천 운임 확인')
  expect(await screen.findByText((text) => text.includes(message))).toBeTruthy()
  expect(screen.queryByText('이 금액 적용')).toBeNull()
  expect(manual()).toBe('110000')
  expect(screen.getByText('콜 목록에 올리기')).toHaveProperty('disabled', false)
})

it('재조회 오류 시 기존 운임 적용 버튼을 없애고 수동 입력과 재조회는 열어 둔다', async () => {
  server.use(http.post(farePath, () => HttpResponse.json(fare)))
  await openQuote()
  click('추천 운임 확인')
  await screen.findByText('이 금액 적용')
  server.use(http.post(farePath, () => HttpResponse.json({ code: 'INVALID_INPUT', message: '차량 조건 오류' }, { status: 400 })))
  click('추천 운임 확인')
  await screen.findByText(/차량 조건 오류/)
  expect(screen.queryByText('이 금액 적용')).toBeNull()
  expect(manual()).toBe('110000')
  expect(screen.getByText('추천 운임 확인')).toHaveProperty('disabled', false)
})

const ranking = {
  source: 'MODEL' as const, score: 83.25, reasons: ['상차지 접근 여건 양호', '작업 시간 확보'],
  fallback_reason: null, model_version: 'test-driver',
  driver_id: '비공개-기사번호', phone: '비공개-연락처',
}
const slots = [ranking, {
  source: 'SCORE', score: 77, reasons: ['운행 시간 여유'], fallback_reason: '모델 확인 불가', model_version: null,
}, {
  source: 'DISTANCE', score: null, reasons: [], fallback_reason: '거리 기준만 사용', model_version: null,
}, ranking].map((result, index) => ({
  pickup_at: new Date(Date.now() + (index + 1) * 3600000).toISOString(),
  expected_unload_at: new Date(Date.now() + (index + 3) * 3600000).toISOString(),
  eligible_count: 3 - index, reason_codes: index === 3 ? ['TOO_LATE'] : [], ranking: result,
}))
const snapshot = { evaluated_at: new Date().toISOString(), selected_pickup_at: slots[0]!.pickup_at, slots }

it('시간대별로 적격 후보의 모델·점수식·거리순 근거만 표시하고 0명일 때는 탈락 이유만 표시한다', async () => {
  server.use(http.post('*/api/requests/slots/preview/', () => HttpResponse.json(snapshot)))
  await openQuote()
  change('배차 방식', 'AUTO')
  click('등록 전 후보 수 확인')
  await screen.findByText('추천 지수 83.25점')
  expect(screen.getByText(/가상 기사 응답/)).toBeTruthy()
  expect(screen.getByText(/동시에 콜을 공개하며, 지수는 실제 수락률이나 배차 성공률이 아닙니다/)).toBeTruthy()
  expect(screen.getByText('상차지 접근 여건 양호 · 작업 시간 확보')).toBeTruthy()
  expect(screen.getByText('1순위 기준 · 기본 점수식')).toBeTruthy()
  expect(screen.getByText('점수 77점')).toBeTruthy()
  expect(screen.getByText('모델 확인 불가')).toBeTruthy()
  expect(screen.getByText('1순위 기준 · 거리순')).toBeTruthy()
  expect(screen.getByText('거리 기준만 사용')).toBeTruthy()
  expect(screen.getByText('근무 종료 또는 배송 마감 초과')).toBeTruthy()
  expect(screen.getAllByText('이 시각으로 찾기')).toHaveLength(3)
  expect(within(screen.getByText('적격 기사 1명').parentElement!).getByRole('button', { name: '이 시각으로 찾기' })).toBeTruthy()
  expect(screen.queryByText(/비공개-|%|수락 확률/)).toBeNull()
  change('운임(원)', '150000')
  expect(screen.queryByText('추천 지수 83.25점')).toBeNull()
})

it('후보 미리보기에서 0원을 지우거나 원래 운임으로 돌아가면 다시 조회하기 전까지 결과를 비운다', async () => {
  const reply = vi.fn(() => HttpResponse.json(snapshot))
  server.use(http.post('*/api/requests/slots/preview/', reply))
  await openQuote()
  change('배차 방식', 'AUTO')
  change('운임(원)', '0')
  click('등록 전 후보 수 확인')
  await screen.findByText('적격 기사 3명')
  change('운임(원)', '')
  expect(screen.queryByText('적격 기사 3명')).toBeNull()
  expect(screen.queryAllByText('이 시각으로 찾기')).toHaveLength(0)
  click('등록 전 후보 수 확인')
  change('운임(원)', '0')
  expect(screen.queryByText('적격 기사 3명')).toBeNull()
  expect(reply).toHaveBeenCalledTimes(1)
  click('등록 전 후보 수 확인')
  await screen.findByText('적격 기사 3명')
  change('운임(원)', '120000')
  change('운임(원)', '0')
  expect(screen.queryByText('적격 기사 3명')).toBeNull()
  expect(reply).toHaveBeenCalledTimes(2)
})

it('후보 미리보기 응답을 기다리던 중 입력을 수정하고 되돌려도 새 조회만 표시한다', async () => {
  const pending = Promise.withResolvers<void>()
  let sent = 0
  server.use(http.post('*/api/requests/slots/preview/', async () => {
    if (++sent === 1) {
      await pending.promise
      return HttpResponse.json(snapshot)
    }
    return HttpResponse.json({ ...snapshot, slots: [slots[3]] })
  }))
  await openQuote()
  change('배차 방식', 'AUTO')
  click('등록 전 후보 수 확인')
  await waitFor(() => expect(sent).toBe(1))
  change('운임(원)', '120000')
  change('운임(원)', '110000')
  expect(screen.getByText('등록 전 후보 수 확인')).toHaveProperty('disabled', false)
  click('등록 전 후보 수 확인')
  pending.resolve()
  await screen.findByText('적격 기사 0명')
  expect(screen.queryByText('적격 기사 3명')).toBeNull()
  expect(sent).toBe(2)
})

it('자동 추천 요청 상세에서도 서버가 돌려준 1순위 근거를 표시한다', async () => {
  server.use(http.get('*/api/requests/1042/slots/', () => HttpResponse.json({ ...snapshot, request_id: '1042', revision: 1 })))
  show('1042')
  await screen.findByText('시간대별 배차 가능 기사')
  expect(await screen.findByText('추천 지수 83.25점')).toBeTruthy()
  expect(screen.getByText('모델 확인 불가')).toBeTruthy()
  expect(screen.queryByText(/비공개-/)).toBeNull()
})

const comparePath = '*/api/requests/fare/compare/'
const customLabel = '추가 비교액(원, 선택)'
const compare = () => click('운임별 추천 비교하기')
const comparisonPanel = () => within(screen.getByRole('region', { name: '운임별 추천 비교' }))
const scenario = (source: 'CURRENT' | 'MODEL' | 'CUSTOM', fare_krw: number, score: number) => ({
  source, fare_krw, slots: [
    { ...slots[0]!, ranking: { ...ranking, score } },
    { ...slots[3]!, ranking: undefined },
  ],
})
// 원점수 차이는 4.122점이지만, 표시한 76.23점에서 72.10점을 빼면 4.13점이다.
const current = scenario('CURRENT', 110000, 72.104)
const reference = scenario('MODEL', 132500, 76.226)
const extra = scenario('CUSTOM', 98000, 61.95)
const comparison = {
  evaluated_at: snapshot.evaluated_at, fare_preview: fare, scenarios: [current, reference],
} satisfies components['schemas']['FareCompare']

async function openComparison() {
  await openQuote()
  expect(screen.queryByText('운임별 추천 비교하기')).toBeNull()
  change('배차 방식', 'AUTO')
}

it('한 요청에서 운임 세 개를 비교하고 상차 시각이 같은 모델 지수끼리만 증감을 표시한다', async () => {
  const sent: unknown[] = []
  const unexpected = vi.fn(() => HttpResponse.error())
  server.use(
    http.post(comparePath, async ({ request }) => {
      sent.push(await request.json())
      return HttpResponse.json({ ...comparison, scenarios: [current, { ...reference, slots: [...reference.slots].reverse() }, extra] })
    }),
    http.post(farePath, unexpected), http.post('*/api/requests/slots/preview/', unexpected), http.post('*/api/requests/', unexpected),
  )
  await openComparison()
  change(customLabel, '98000')
  compare()
  const panel = comparisonPanel()
  expect(await panel.findByText('+4.13점')).toBeTruthy()
  expect(panel.getByText('-10.15점')).toBeTruthy()
  expect(panel.getAllByText('3명')).toHaveLength(3)
  expect(panel.getAllByText('0명')).toHaveLength(3)
  expect(panel.getByText('근무 종료 또는 배송 마감 초과')).toBeTruthy()
  expect(panel.getByText(/가상 기사 응답/)).toBeTruthy()
  expect(panel.getByText(/동시에 콜을 공개하며, 지수는 실제 수락률이나 배차 성공률이 아닙니다/)).toBeTruthy()
  expect(panel.getByText(/모든 후보에 같은 운임/)).toBeTruthy()
  expect(panel.queryByText(/비공개-|%|수락 확률/)).toBeNull()
  expect(sent).toHaveLength(1)
  expect(sent[0]).toMatchObject({
    body_type: 'WING', tonnage_class: 'T3_5', custom_fare_krw: 98000,
    request: { fare_krw: 110000, weight_kg: 500, dispatch_mode: 'AUTO', origin_hub_id: 'YI', destination_hub_id: 'HS' },
  })
  expect(sent[0]).not.toHaveProperty('request.submission_id')
  expect(sent[0]).not.toHaveProperty('request.custom_fare_krw')
  expect(manual()).toBe('110000')
  click('추가 비교액 적용')
  expect(manual()).toBe('98000')
  expect(panel.queryByText('참고 운임 적용')).toBeNull()
  expect(unexpected).not.toHaveBeenCalled()
})

it('이전 단일 조회와 비교 조회의 운임이 다르면 최신 응답만 적용할 수 있다', async () => {
  let body: unknown
  server.use(
    http.post(farePath, () => HttpResponse.json({ ...fare, estimate_krw: 119000 })),
    http.post(comparePath, async ({ request }) => { body = await request.json(); return HttpResponse.json(comparison) }),
  )
  await openComparison()
  click('추천 운임 확인')
  await screen.findByText('119,000원')
  compare()
  await screen.findByText('참고 운임 적용')
  expect(body).not.toHaveProperty('custom_fare_krw')
  expect(screen.queryByText('119,000원')).toBeNull()
  expect(screen.queryByText('이 금액 적용')).toBeNull()
  expect(manual()).toBe('110000')
  click('참고 운임 적용')
  expect(manual()).toBe('132500')
  expect(screen.queryByText('참고 운임 적용')).toBeNull()
})

it('같은 금액 세 개가 한 건으로 합쳐지면 중복 안내만 표시하고 적용을 막는다', async () => {
  server.use(http.post(comparePath, () => HttpResponse.json({
    ...comparison, fare_preview: { ...fare, estimate_krw: 110000 }, scenarios: [current],
  })))
  await openComparison()
  change(customLabel, '110000')
  compare()
  expect(await screen.findByText('같은 금액은 한 번만 표시합니다.')).toBeTruthy()
  expect(comparisonPanel().getAllByText('110,000원')).toHaveLength(1)
  expect(comparisonPanel().queryByRole('button', { name: /적용/ })).toBeNull()
})

it('화물 종류에 맞는 참고 운임이 없으면 수동 비교를 유지하고 점수식과 모델 지수는 따로 표시한다', async () => {
  const fallback = { ...extra, slots: [{ ...slots[0], ranking: slots[1]!.ranking }] }
  server.use(http.post(comparePath, () => HttpResponse.json({
    ...comparison, fare_preview: { ...fare, status: 'UNSUPPORTED_CARGO', message: '특수 운송 조건과 비용 확인 필요', estimate_krw: null },
    scenarios: [current, fallback],
  })))
  await openComparison()
  change(customLabel, '98000')
  compare()
  const panel = comparisonPanel()
  expect(await panel.findByText(/특수 운송 조건과 비용 확인 필요/)).toBeTruthy()
  expect(panel.getByText(/모델 확인 불가/)).toBeTruthy()
  expect(panel.getByText(/같은 상차 시각의 결과가 없습니다/)).toBeTruthy()
  expect(panel.queryByText(/^[+-].*점$/)).toBeNull()
  expect(panel.queryByText('참고 운임 적용')).toBeNull()
  click('추가 비교액 적용')
  expect(manual()).toBe('98000')
})

it('직접 비교액의 음수·소수·문자·10억 원 초과를 막고 0원과 10억 원은 허용한다', async () => {
  const sent: number[] = []
  server.use(http.post(comparePath, async ({ request }) => {
    const { custom_fare_krw: amount } = await request.json() as { custom_fare_krw: number }
    sent.push(amount)
    return HttpResponse.json({ ...comparison, scenarios: [...comparison.scenarios, scenario('CUSTOM', amount, 51.25)] })
  }))
  await openComparison()
  for (const amount of ['-1', '9.5', '5e3', '1,000', '1000000001']) {
    change(customLabel, amount)
    expect(screen.getByText('운임별 추천 비교하기')).toHaveProperty('disabled', true)
  }
  expect(screen.getByText('등록 전 후보 수 확인')).toHaveProperty('disabled', false)
  for (const amount of ['0', '1000000000']) {
    change(customLabel, amount)
    compare()
    await screen.findByText('추가 비교액 적용')
  }
  expect(sent).toEqual([0, 1000000000])
  change('운임(원)', '1000000001')
  expect(screen.getByLabelText<HTMLInputElement>('운임(원)').validity.rangeOverflow).toBe(true)
  compare()
  expect(sent).toHaveLength(2)
})

it('저장되지 않은 조건이나 금액이 바뀌면 비교를 폐기하고 늦은 응답도 적용하지 않는다', async () => {
  const pending = Promise.withResolvers<void>()
  let sent = 0
  server.use(http.post(comparePath, async () => {
    if (++sent === 1) await pending.promise
    return HttpResponse.json(comparison)
  }))
  await openComparison()
  compare()
  await waitFor(() => expect(sent).toBe(1))
  expect(screen.getByText('같은 시각 기준으로 비교하는 중')).toHaveProperty('disabled', true)
  change('상차 작업 시간(분)', '16')
  change('상차 작업 시간(분)', '15')
  pending.resolve()
  for (const [field, value] of [['품명 (선택)', '바나나'], ['중량(kg)', '501'], ['비교용 톤급', 'T5'], [customLabel, '350000']] as const) {
    compare()
    await screen.findByText('참고 운임 적용')
    change(field, value)
    expect(screen.queryByText('참고 운임 적용')).toBeNull()
  }
  expect(manual()).toBe('110000')
})

it('운임 비교 권한이 없거나 서버 오류가 나면 적용할 수 없고 기존 입력은 그대로 둔다', async () => {
  let sent = 0
  server.use(http.post(comparePath, () => HttpResponse.json(
    { code: 'ERROR', message: '비교 실패' }, { status: ++sent === 1 ? 403 : 500 },
  )))
  await openComparison()
  compare()
  await screen.findByText(/운임 비교 권한/)
  compare()
  await screen.findByText('비교 실패')
  expect(comparisonPanel().queryByRole('button', { name: /적용/ })).toBeNull()
  expect(manual()).toBe('110000')
})

it('등록되지 않은 구간의 400 오류는 경로 확인 대기로 안내한다', async () => {
  server.use(http.post(comparePath, () => HttpResponse.json(
    { code: 'LANE_NOT_SUPPORTED', message: '지원되지 않는 구간' }, { status: 400 },
  )))
  await openComparison()
  compare()
  await screen.findByText(/경로 확인 대기 중입니다/)
  expect(screen.queryByText(/기사 없음|0명/)).toBeNull()
  expect(manual()).toBe('110000')
})
