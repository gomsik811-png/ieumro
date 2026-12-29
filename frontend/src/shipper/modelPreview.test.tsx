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
  source: 'MODEL', score: 83.25, reasons: ['상차지 접근 여건 양호', '작업 시간 확보'],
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
  expect(screen.getByText('상차지 접근 여건 양호 · 작업 시간 확보')).toBeTruthy()
  expect(screen.getByText('1순위 기준 · 기본 점수식')).toBeTruthy()
  expect(screen.getByText('점수 77점')).toBeTruthy()
  expect(screen.getByText('모델 확인 불가')).toBeTruthy()
  expect(screen.getByText('1순위 기준 · 거리순')).toBeTruthy()
  expect(screen.getByText('거리 기준만 사용')).toBeTruthy()
  expect(screen.getByText('하차 완료 시각 조건 불충족')).toBeTruthy()
  expect(screen.getAllByText('이 시각으로 찾기')).toHaveLength(3)
  expect(within(screen.getByText('적격 기사 1명').parentElement!).getByRole('button', { name: '이 시각으로 찾기' })).toBeTruthy()
  expect(screen.queryByText(/비공개-|%|수락 확률/)).toBeNull()
  change('운임(원)', '150000')
  expect(screen.queryByText('추천 지수 83.25점')).toBeNull()
})

it('자동 추천 요청 상세에서도 서버가 돌려준 1순위 근거를 표시한다', async () => {
  server.use(http.get('*/api/requests/1042/slots/', () => HttpResponse.json({ ...snapshot, request_id: '1042', revision: 1 })))
  show('1042')
  await screen.findByText('시간대별 배차 가능 기사')
  expect(await screen.findByText('추천 지수 83.25점')).toBeTruthy()
  expect(screen.getByText('모델 확인 불가')).toBeTruthy()
  expect(screen.queryByText(/비공개-/)).toBeNull()
})
