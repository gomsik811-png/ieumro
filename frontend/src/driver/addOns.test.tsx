import { cleanup, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw/http'
import { setupServer } from 'msw/node'
import { Route, Routes } from 'react-router'
import { afterAll, afterEach, beforeAll, expect, it, vi } from 'vitest'
import { canAnswer, type AddOnOffer } from '@/features/addOns'
import { order } from '@/mocks/db'
import { handlers } from '@/mocks/handlers'
import { renderAs } from '@/mocks/testing'
import type { Assignment } from '@/shared/api/types'
import DriverRoutes from './routes'

const server = setupServer(...handlers)
beforeAll(() => server.listen())
afterEach(() => { cleanup(); server.resetHandlers() })
afterAll(() => server.close())

const GET = '*/api/offers/'
const SEARCH = '*/api/trips/:trip/add-ons/'
const RESPOND = '*/api/offers/:id/respond/'
const pickup = '2099-01-10T10:00:00+09:00'
const unload = '2099-01-10T12:00:00+09:00'
const settings = {
  required_type: 'DRY', weight_kg: 400, fare_krw: 52_000, dispatch_mode: 'DIRECT',
  allow_consolidation: true, delivery_deadline_at: unload,
}
function assignment(id = '1041', trip = 'A'): Assignment {
  return {
    assignment_id: `asg-${id}`, trip_id: trip, request_id: id, status: 'ASSIGNED',
    request: order(id, 'YI-HS', pickup, { ...settings, status: 'ASSIGNED' }),
    driver_name: '기사', plate_no: null, assigned_at: pickup, depart_at: pickup, expected_unload_at: unload,
    contract_status: 'PENDING_SIGN', signed_roles: [], loaded_at: null, in_transit_at: null, completed_at: null, proofs: [], is_next: true,
    receipt: { receiver_name: null, receiver_phone: null, arrived_at: null, code: null, exception: null, confirmed_at: null, confirmed_by: null },
  }
}
const offer: AddOnOffer = {
  ...order('1101', 'YI-HS', pickup, settings),
  offer_id: 'mix-1', expires_at: pickup, response: 'PENDING', cancel_reason: null,
  fit: { expected_unload_at: unload, remaining_min: 0, work_ends_at: unload, capacity_kg: 800, deadhead_km: null, depart_at: null },
  add_on: {
    trip_id: 'A', additional_profit_krw: 39_000, additional_cost_krw: 13_000,
    operating_costs: { fuel_krw: 9_000, toll_krw: 0, other_krw: 4_000 },
    cost_source: 'DEMO', cost_calculated_at: '2099-01-10T09:30:00+09:00',
    empty_delta_min: -12, detour_min: 15, delivery_slack_min: 0, load_at: pickup, trip_ends_at: unload,
    segments: [{ from_hub: '용인', to_hub: '화성', before_weight_kg: 400, after_weight_kg: 800 }],
  },
}
const extra = (change: Partial<AddOnOffer['add_on']>) => ({ ...offer, add_on: { ...offer.add_on, ...change } })
const button = (name: string) => screen.findByRole('button', { name })
function open(rows = [assignment()]) {
  server.use(
    http.get('*/api/assignments/', () => HttpResponse.json(rows)),
    http.get('*/api/assignments/:id/location/', () => HttpResponse.json({ status: 'ASSIGNED', path: [], position: null })),
  )
  renderAs('d3', '/driver/trip', <Routes><Route path="/driver/*" element={<DriverRoutes />} /></Routes>)
}

it('직접 검색한 운행의 순수익과 적재량을 표시하고 확인 후 한 번만 수락해 계약서를 연결한다', async () => {
  const rows = [assignment()]
  let offers: AddOnOffer[] = []
  const queries: string[] = []
  const search = vi.fn(({ params }) => {
    offers = [offer]
    return HttpResponse.json({ trip_id: params.trip, offer_count: 1 })
  })
  const respond = vi.fn(async ({ params, request }) => {
    const answer = (await request.json()).response
    if (answer !== 'ACCEPTED' || params.id !== 'mix-1') return HttpResponse.json({}, { status: 400 })
    rows.push(assignment('1101'))
    offers = []
    return HttpResponse.json(rows[1], { status: 201 })
  })
  server.use(
    http.get(GET, ({ request }) => { queries.push(new URL(request.url).search); return HttpResponse.json(offers) }),
    http.post(SEARCH, search), http.post(RESPOND, respond),
  )
  open(rows)
  const start = await button('함께 실을 화물 찾기')
  expect(search).not.toHaveBeenCalled()
  await userEvent.click(start)
  const card = within(await screen.findByRole('article'))
  expect(search).toHaveBeenCalledOnce()
  expect(queries).toEqual(['?trip_id=A', '?trip_id=A'])
  expect(card.getByText('39,000원')).toBeTruthy()
  expect(card.getByText('추가 운임 52,000원 − 추가 운행비 13,000원')).toBeTruthy()
  expect(card.getByText('기존 화물 마감 여유 최소 0분')).toBeTruthy()
  await userEvent.click(card.getByText('비용 근거와 구간별 적재량'))
  expect(card.getByText('9,000원')).toBeTruthy()
  expect(card.getByText('0원')).toBeTruthy()
  expect(card.getByText('4,000원')).toBeTruthy()
  expect(card.getByText(/400kg → 800kg/)).toBeTruthy()
  expect(card.getByText('12분 감소')).toBeTruthy()
  expect(card.getByText(/12:00 · 0분 여유/)).toBeTruthy()
  await userEvent.click(await button('혼적 수락'))
  expect(respond).not.toHaveBeenCalled()
  await userEvent.click(await button('수락 확정'))
  const contract = await screen.findByRole('link', { name: '추가 계약서 보기' })
  expect(contract.getAttribute('href')).toBe('/driver/assignments/asg-1101/contract')
  expect(respond).toHaveBeenCalledOnce()
  expect(screen.queryByRole('article')).toBeNull()
  expect(screen.queryByRole('combobox')).toBeNull()
})

it('재시도에는 같은 제출 번호, 빈 결과 뒤 새 검색에는 새 번호를 쓴다', async () => {
  const ids: string[] = []
  server.use(
    http.get(GET, () => HttpResponse.json(ids.length > 2 ? [offer] : [])),
    http.post(SEARCH, async ({ request }) => {
      const body = await request.json() as { submission_id: string }
      ids.push(body.submission_id)
      return ids.length === 1 ? HttpResponse.error() : HttpResponse.json({ trip_id: 'A', offer_count: ids.length === 2 ? 0 : 1 })
    }),
  )
  open()
  await userEvent.click(await button('함께 실을 화물 찾기'))
  expect(await screen.findByText('지금 함께 실을 수 있는 제안이 없습니다.')).toBeTruthy()
  await userEvent.click(await button('다시 찾기'))
  expect(await screen.findByText('39,000원')).toBeTruthy()
  expect(ids).toHaveLength(3)
  expect(ids[0]).toBeTruthy()
  expect(ids[1]).toBe(ids[0])
  expect(ids[2]).not.toBe(ids[0])
})

it('다른 운행과 일반 콜, 닫힌 제안을 빼고 선택한 운행에서만 거절한다', async () => {
  let rejected = false
  const queries: string[] = []
  server.use(
    http.get(GET, ({ request }) => {
      const trip = new URL(request.url).searchParams.get('trip_id')
      queries.push(trip!)
      return HttpResponse.json(rejected ? [] : [offer, { ...offer, add_on: undefined }, { ...offer, response: 'CANCELLED' }])
    }),
    http.post(RESPOND, async ({ request, params }) => {
      rejected = (await request.json() as { response: string }).response === 'REJECTED'
      return HttpResponse.json({ offer_id: params.id, response: 'REJECTED' })
    }),
  )
  open([assignment('1042', 'B'), assignment()])
  await button('함께 실을 화물 찾기')
  expect(screen.queryByRole('article')).toBeNull()
  await userEvent.selectOptions(screen.getByRole('combobox'), 'A')
  await userEvent.click(await button('거절'))
  await userEvent.click(await button('닫기'))
  expect(rejected).toBe(false)
  await userEvent.click(await button('거절'))
  await userEvent.click(await button('거절 확정'))
  expect(await screen.findByText('혼적 제안을 거절했습니다.')).toBeTruthy()
  expect(rejected).toBe(true)
  expect(queries).toEqual(['B', 'A', 'A'])
  expect(screen.queryByRole('article')).toBeNull()
})

it('Map.groupBy가 없어도 같은 운행은 한 번만 표시하고 일부 상차한 운행은 제외한다', async () => {
  const groupBy = Object.getOwnPropertyDescriptor(Map, 'groupBy')
  const queries: string[] = []
  server.use(http.get(GET, ({ request }) => {
    queries.push(new URL(request.url).search)
    return HttpResponse.json([])
  }))
  try {
    Reflect.deleteProperty(Map, 'groupBy')
    open([
      assignment('1041', 'B'), assignment('1042', 'C'), assignment('1043', 'A'),
      assignment('1044', 'B'), { ...assignment('1045', 'C'), loaded_at: pickup },
    ])
    await button('함께 실을 화물 찾기')
    const select = screen.getByRole('combobox', { name: '혼적할 운행' })
    expect(within(select).getAllByRole('option').map((o) => o.getAttribute('value'))).toEqual(['B', 'A'])
    await userEvent.selectOptions(select, 'A')
    await button('함께 실을 화물 찾기')
    expect(queries).toEqual(['?trip_id=B', '?trip_id=A'])
  } finally {
    if (groupBy) Object.defineProperty(Map, 'groupBy', groupBy)
  }
})

it('같은 운행 중 한 건이라도 혼적 비허용이면 검색하지 않는다', async () => {
  const second = assignment('1044')
  second.request.allow_consolidation = false
  const lookup = vi.fn(() => HttpResponse.json([]))
  server.use(http.get(GET, lookup))
  open([assignment(), second])
  expect(await screen.findByText(/혼적을 허용하지 않은/)).toBeTruthy()
  expect(lookup).not.toHaveBeenCalled()
  expect(screen.queryByRole('button', { name: '함께 실을 화물 찾기' })).toBeNull()
})

it('콜 받기를 끄면 기존 제안은 숨기고 다시 켜면 새로 읽는다', async () => {
  server.use(http.get(GET, () => HttpResponse.json([offer])))
  open()
  await button('혼적 수락')
  await userEvent.click(screen.getByRole('switch'))
  expect(await screen.findByText(/콜 받기를 켜면/)).toBeTruthy()
  expect(screen.queryByRole('article')).toBeNull()
  await userEvent.click(screen.getByRole('switch'))
  expect(await button('혼적 수락')).toBeTruthy()
})

it('응답 기한 직전까지 허용하고 기한과 그 이후에는 버튼을 표시하지 않는다', async () => {
  const end = Date.parse(offer.expires_at)
  expect([-1, 0, 1].map((ms) => canAnswer(offer, new Date(end + ms)))).toEqual([true, false, false])
  server.use(http.get(GET, () => HttpResponse.json([{ ...offer, expires_at: '2000-01-01T00:00:00Z' }])))
  open()
  expect(await screen.findByText(/혼적 제안이 마감되었습니다/)).toBeTruthy()
  expect(screen.queryByRole('button', { name: '혼적 수락' })).toBeNull()
})

it.each([[0, '추가로 남는 수익이 없습니다.'], [-500, '예상 손실이 발생합니다.']] as const)(
  '옛 총액 견적에서 순수익이 %i원이면 경고하고 세부 운행비는 지어내지 않는다',
  async (profit, warning) => {
    const row = extra({ additional_profit_krw: profit, additional_cost_krw: offer.fare_krw - profit, operating_costs: null })
    server.use(http.get(GET, () => HttpResponse.json([row])))
    open()
    expect(await screen.findByText(warning)).toBeTruthy()
    expect(screen.getByText(/시연용 고정 운행비/)).toBeTruthy()
    expect(screen.getByText('총액만 제공')).toBeTruthy()
    expect(screen.queryByText('추가 유류비')).toBeNull()
  },
)

it.each([
  ['운행비 합계 누락', { additional_cost_krw: null }],
  ['세부 비용 누락', { operating_costs: { fuel_krw: 9_000, other_krw: 4_000 } }],
  ['세부 비용 음수', { operating_costs: { fuel_krw: 9_000, toll_krw: -1, other_krw: 4_001 } }],
  ['세부 비용 소수점', { operating_costs: { fuel_krw: 9_000, toll_krw: 0.5, other_krw: 3_999.5 } }],
  ['합계 불일치', { operating_costs: { fuel_krw: 9_000, toll_krw: 1, other_krw: 4_000 } }],
  ['누락된 총액 대신 음수', { operating_costs: null, additional_cost_krw: -1, additional_profit_krw: 52_001 }],
  ['순수익 불일치', { additional_profit_krw: 38_999 }],
] as const)('%s 응답을 표시하거나 수락하지 않는다', async (_reason, change) => {
  server.use(http.get(GET, () => HttpResponse.json([{ ...offer, add_on: { ...offer.add_on, ...change } }])))
  open()
  expect(await screen.findByText(/추가 운행비를 확인할 수 없습니다/)).toBeTruthy()
  expect(screen.queryByRole('button', { name: '혼적 수락' })).toBeNull()
})

it('비용 출처와 산정 시각을 알 수 없으면 수락을 막고 재검색을 안내한다', async () => {
  server.use(http.get(GET, () => HttpResponse.json([extra({ cost_source: 'UNKNOWN', cost_calculated_at: 'invalid' })])))
  open()
  expect(await button('혼적 수락')).toHaveProperty('disabled', true)
  expect(screen.getByText(/비용 근거가 없어 다시 찾아야/)).toBeTruthy()
})

it('수락 응답의 운행이 다르면 다른 배차의 계약서로 연결하지 않는다', async () => {
  server.use(
    http.get(GET, () => HttpResponse.json([offer])),
    http.post(RESPOND, () => HttpResponse.json(assignment('1101', 'other'))),
  )
  open()
  await userEvent.click(await button('혼적 수락'))
  await userEvent.click(await button('수락 확정'))
  expect(await screen.findByText(/제안과 응답이 일치하지 않습니다/)).toBeTruthy()
  expect(screen.queryByRole('link', { name: '추가 계약서 보기' })).toBeNull()
})

it('수락한 뒤 목록 갱신에 실패해도 확정된 추가 계약서와 재조회 버튼을 함께 제공한다', async () => {
  let accepted = false
  server.use(
    http.get(GET, () => accepted ? HttpResponse.json({ code: 'BUSY', message: '조회 장애' }, { status: 500 }) : HttpResponse.json([offer])),
    http.post(RESPOND, () => { accepted = true; return HttpResponse.json(assignment('1101')) }),
  )
  open()
  await userEvent.click(await button('혼적 수락'))
  await userEvent.click(await button('수락 확정'))
  expect(await screen.findByRole('link', { name: '추가 계약서 보기' })).toBeTruthy()
  expect(await button('다시 불러오기')).toBeTruthy()
  expect(screen.queryByRole('article')).toBeNull()
})

it('수락 검사에서 조건이 바뀐 경우 서버 안내와 재검색 방법을 보여 준다', async () => {
  let changed = false
  server.use(
    http.get(GET, () => HttpResponse.json(changed ? [] : [offer])),
    http.post(RESPOND, () => {
      changed = true
      return HttpResponse.json({ code: 'INELIGIBLE', message: '조건이 바뀌어 수락할 수 없습니다.' }, { status: 409 })
    }),
  )
  open()
  await userEvent.click(await button('혼적 수락'))
  await userEvent.click(await button('수락 확정'))
  expect(await screen.findByText(/조건이 바뀌어 수락할 수 없습니다. 혼적 제안을 다시 찾아 주세요/)).toBeTruthy()
  await waitFor(() => expect(screen.queryByRole('article')).toBeNull())
  expect(screen.queryByRole('link', { name: '추가 계약서 보기' })).toBeNull()
})

it('함께 실은 화물은 예정 시각이 아니라 서버가 정한 순서대로 보여 주고, 순서가 아니면 고를 수 없다', async () => {
  const later = '2099-01-10T15:00:00+09:00'
  const signed = { contract_status: 'SIGNED', signed_roles: ['DRIVER', 'SHIPPER'] as Assignment['signed_roles'] }
  const next = assignment('1052')
  open([
    { ...assignment('1051'), ...signed, is_next: false },
    { ...next, ...signed, request: { ...next.request, pickup_at: later, selected_pickup_at: later } as Assignment['request'] },
  ])
  const waiting = await screen.findByRole('group', { name: '요청 1051' })
  expect(screen.queryByRole('group', { name: '요청 1052' })).toBeNull()
  expect(within(waiting).queryByRole('button')).toBeNull()
})

it('순서를 모르면 임의의 상차를 제안하지 않고 재조회 후 확인된 작업만 보여 준다', async () => {
  const rows = [assignment('1051'), assignment('1052')].map((row) => ({ ...row, is_next: false }))
  open(rows)
  expect(await screen.findByText('운송 순서를 확인할 수 없습니다')).toBeTruthy()
  expect(screen.queryByText('진행 중인 운송이 없습니다')).toBeNull()
  expect(screen.queryByRole('button', { name: /먼저 처리|상차 완료/ })).toBeNull()
  expect(screen.getByRole('group', { name: '요청 1052' })).toBeTruthy()
  rows[1]!.is_next = true
  await userEvent.click(await button('순서 다시 확인'))
  await waitFor(() => expect(screen.queryByText('운송 순서를 확인할 수 없습니다')).toBeNull())
  expect(screen.queryByRole('group', { name: '요청 1052' })).toBeNull()
  expect(screen.getByRole('group', { name: '요청 1051' })).toBeTruthy()
})

it('한 운행의 순서를 확인할 수 없어도 다른 운행의 다음 화물은 진행한다', async () => {
  open([{ ...assignment('1051'), is_next: false }, assignment('1041', 'B')])
  await screen.findByRole('group', { name: '요청 1051' })
  expect(screen.queryByRole('group', { name: '요청 1041' })).toBeNull()
  expect(screen.queryByRole('button', { name: /먼저 처리|순서 다시 확인/ })).toBeNull()
})
