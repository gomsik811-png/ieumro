import { cleanup, fireEvent, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw/http'
import { setupServer } from 'msw/node'
import { afterAll, afterEach, beforeAll, expect, it, vi } from 'vitest'
import { Route, Routes } from 'react-router'
import { order } from '@/mocks/db'
import { handlers } from '@/mocks/handlers'
import { renderAs } from '@/mocks/testing'
import type { RequestCreate, ShipperRequest } from '@/shared/api/types'
import { toLocalInput } from '@/shared/state/format'
import ShipperRoutes from './routes'

vi.stubGlobal('matchMedia', () => ({ matches: true }))
// 상차 시각은 지금보다 늦어야 입력된다. 날짜를 고정하면 그날이 지나면서 시험이 깨진다.
const TOMORROW = toLocalInput(new Date(Date.now() + 24 * 3_600_000)).slice(0, 10)
const server = setupServer(...handlers)
beforeAll(() => server.listen())
afterEach(() => { cleanup(); server.resetHandlers() })
afterAll(() => server.close())

async function fill() {
  renderAs('shipper', '/shipper/requests/new', <Routes><Route path="/shipper/*" element={<ShipperRoutes />} /></Routes>)
  await userEvent.selectOptions(await screen.findByLabelText('상차지'), 'YI')
  await userEvent.selectOptions(screen.getByLabelText('하차지'), 'HS')
  fireEvent.change(screen.getByLabelText('희망 상차 시각'), { target: { value: `${TOMORROW}T09:00` } })
  await userEvent.type(screen.getByLabelText('중량(kg)'), '500')
  await userEvent.selectOptions(screen.getByLabelText('화물 종류'), 'AMBIENT_FOOD')
  await userEvent.type(screen.getByLabelText('품명 (선택)'), '식품')
  await userEvent.type(screen.getByLabelText('운임(원)'), '110000')
  await userEvent.type(screen.getByLabelText('받는 사람'), '김받음')
  await userEvent.type(screen.getByLabelText('받는 사람 휴대폰'), '010-0000-0000')
}
const submit = () => userEvent.click(screen.getByRole('button', { name: '콜 목록에 올리기' }))

it('응답이 없으면 같은 번호로, 내용을 고치면 새 번호로 보낸다', async () => {
  const sent: RequestCreate[] = []
  server.use(http.post('*/api/requests/', async ({ request }) => { sent.push((await request.json()) as RequestCreate); return HttpResponse.error() }))
  await fill()
  await submit()
  expect(await screen.findByText(/서버에 연결하지 못했습니다/)).toBeTruthy()
  // 자동으로 두 번 더 보낸 것도 모두 같은 번호다.
  expect(sent).toHaveLength(3)
  expect(new Set(sent.map((body) => body.submission_id)).size).toBe(1)
  expect(sent[0]).toMatchObject({ preferred_at: `${TOMORROW}T09:00:00+09:00`, weight_kg: 500, dispatch_mode: 'DIRECT', load_min: 15, category_code: 'AMBIENT_FOOD', cargo_category: '식품', receiver_name: '김받음', receiver_phone: '010-0000-0000' })
  expect(sent[0]).not.toHaveProperty('volume_m3')

  // 연결이 돌아오면 버튼이 열린다.
  await waitFor(() => expect(screen.getByRole('button', { name: '콜 목록에 올리기' })).toHaveProperty('disabled', false), { timeout: 12_000 })
  await userEvent.type(screen.getByLabelText('품명 (선택)'), ' 상자')
  await submit()
  // 마지막 재시도까지 끝낸 뒤 다음 테스트로 넘어간다.
  await waitFor(() => expect(sent.length).toBe(6), { timeout: 12_000 })
  expect(await screen.findByText(/서버에 연결하지 못했습니다/)).toBeTruthy()
  expect(sent.at(-1)!.submission_id).not.toBe(sent[0]!.submission_id)
}, 20_000)

it('서버의 입력 오류를 해당 칸 아래에 보여 주고 입력값을 유지한다', async () => {
  const fields = { latest_at: ['희망 시각보다 빠를 수 없습니다.'] }
  server.use(http.post('*/api/requests/', () => HttpResponse.json({ code: 'INVALID_INPUT', message: '입력값을 확인해 주세요.', fields }, { status: 400 })))
  await fill()
  await submit()
  expect((await screen.findByText('희망 시각보다 빠를 수 없습니다.')).parentElement?.textContent).toContain('최종 상차 허용 시각')
  expect(screen.getByLabelText('중량(kg)')).toHaveProperty('value', '500')
})

it('혼적 허용 시 개별 치수를 기본으로 보여 주고 부피만 입력하면 혼적 검색 한계를 알린다', async () => {
  await fill()
  expect(screen.queryByLabelText('부피(m³)')).toBeNull()
  await userEvent.click(screen.getByRole('checkbox'))
  expect(screen.getByLabelText('화물 크기 입력')).toHaveProperty('value', 'DIMENSIONS')
  expect(screen.getByLabelText('가로(cm)')).toHaveProperty('required', true)
  expect(screen.getByLabelText('배송 마감')).toHaveProperty('required', true)
  expect(screen.queryByRole('option', { name: '입력하지 않음' })).toBeNull()
  await userEvent.selectOptions(screen.getByLabelText('화물 크기 입력'), 'VOLUME')
  expect(screen.getByLabelText('부피(m³)')).toHaveProperty('required', true)
  expect(screen.getByText(/전체 부피만 입력하면 단일 배차는 가능하지만/)).toBeTruthy()
})

it('96개를 허용하고 97개 자동 추천 등록과 후보 비교를 막는다', async () => {
  await fill()
  await userEvent.selectOptions(screen.getByLabelText('배차 방식'), 'AUTO')
  const start = new Date(TOMORROW + 'T09:00:00+09:00')
  const last = (minutes: number) => toLocalInput(new Date(start.getTime() + minutes * 60_000))
  fireEvent.change(screen.getByLabelText('최종 상차 허용 시각'), { target: { value: last(2850) } })
  expect(screen.getByRole('button', { name: '자동 추천 요청 등록' })).toHaveProperty('disabled', false)
  expect(screen.getByRole('button', { name: '등록 전 후보 수 확인' })).toHaveProperty('disabled', false)
  fireEvent.change(screen.getByLabelText('최종 상차 허용 시각'), { target: { value: last(2880) } })
  expect(screen.getByText(/현재 97개 시각입니다/)).toBeTruthy()
  expect(screen.getByRole('button', { name: '자동 추천 요청 등록' })).toHaveProperty('disabled', true)
  expect(screen.getByRole('button', { name: '등록 전 후보 수 확인' })).toHaveProperty('disabled', true)
  await userEvent.selectOptions(screen.getByLabelText('배차 방식'), 'DIRECT')
  expect(screen.getByRole('button', { name: '콜 목록에 올리기' })).toHaveProperty('disabled', false)
})

const change = (label: string, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } })

async function copyRequest(cargo_input: ShipperRequest['cargo_input'] | undefined, volume_m3: string | null) {
  const original = order('1041', 'YI-HS', `${TOMORROW}T09:00:00+09:00`, {
    required_type: 'DRY', weight_kg: 500, fare_krw: 110000, dispatch_mode: 'DIRECT', status: 'CANCELLED', volume_m3,
  })
  const sent: RequestCreate[] = []
  server.use(
    http.get('*/api/requests/1041/', () => HttpResponse.json({ ...original, assignment: null, cargo_input })),
    http.post('*/api/requests/', async ({ request }) => {
      sent.push((await request.json()) as RequestCreate)
      return HttpResponse.json({ code: 'INVALID_INPUT', message: '요청 확인' }, { status: 400 })
    }),
  )
  renderAs('shipper', '/shipper/requests/1041', <Routes><Route path="/shipper/*" element={<ShipperRoutes />} /></Routes>)
  await userEvent.click(await screen.findByRole('link', { name: '같은 조건으로 등록' }))
  await screen.findByLabelText('화물 크기 입력')
  return sent
}

it('같은 조건으로 등록할 때 계산된 부피 대신 원래 단품 치수와 수량을 복원한다', async () => {
  const cargo = { length_cm: '120.5', width_cm: '80.0', height_cm: '50.0', quantity: 3 }
  const sent = await copyRequest(cargo, '1.4460')
  expect(screen.getByLabelText('화물 크기 입력')).toHaveProperty('value', 'DIMENSIONS')
  expect(screen.getByLabelText('가로(cm)')).toHaveProperty('value', '120.5')
  expect(screen.getByLabelText('수량(개)')).toHaveProperty('value', '3')
  expect(screen.queryByLabelText('부피(m³)')).toBeNull()
  await submit()
  await waitFor(() => expect(sent).toHaveLength(1))
  expect(sent[0]).toMatchObject(cargo)
  expect(sent[0]).not.toHaveProperty('volume_m3')
})

it.each(['1.2000', null])('원본에 단품 치수 없이 부피가 %s인 경우 수량을 복원하고 수정할 수 있다', async (volume) => {
  const sent = await copyRequest({ length_cm: null, width_cm: null, height_cm: null, quantity: 7 }, volume)
  expect(screen.getByLabelText('화물 크기 입력')).toHaveProperty('value', volume ? 'VOLUME' : 'NONE')
  expect(screen.getByLabelText('수량(개)')).toHaveProperty('value', '7')
  change('수량(개)', '8')
  await submit()
  await waitFor(() => expect(sent).toHaveLength(1))
  expect(sent[0]).toHaveProperty('quantity', 8)
  if (volume) expect(sent[0]).toHaveProperty('volume_m3', volume)
  else expect(sent[0]).not.toHaveProperty('volume_m3')
  for (const key of ['length_cm', 'width_cm', 'height_cm']) expect(sent[0]).not.toHaveProperty(key)
})

it.each([null, undefined, { length_cm: '50', width_cm: null, height_cm: null, quantity: 4 }])(
  '원래 입력 방식을 모르면 자동으로 부피만 복사하지 않고 다시 선택할 때까지 등록을 막는다 (%j)',
  async (cargo) => {
    const sent = await copyRequest(cargo, '0.5000')
    const mode = screen.getByLabelText<HTMLSelectElement>('화물 크기 입력')
    expect(mode.validity.valueMissing).toBe(true)
    expect(screen.getByText(/입력 방식을 직접 선택하고 수량을 확인/)).toBeTruthy()
    await submit()
    expect(sent).toHaveLength(0)
    change('화물 크기 입력', 'VOLUME')
    change('수량(개)', '5')
    await submit()
    await waitFor(() => expect(sent).toHaveLength(1))
    expect(sent[0]).toMatchObject({ quantity: 5, volume_m3: '0.5000' })
    expect(sent[0]).not.toHaveProperty('length_cm')
  },
)

it('직접 배차에서 전체 부피를 선택하면 이전 치수·수량을 보내지 않는다', async () => {
  const sent: RequestCreate[] = []
  server.use(http.post('*/api/requests/', async ({ request }) => {
    sent.push((await request.json()) as RequestCreate)
    return HttpResponse.json({ code: 'INVALID_INPUT', message: '다시 확인해 주세요.' }, { status: 400 })
  }))
  await fill()
  change('화물 크기 입력', 'DIMENSIONS')
  change('가로(cm)', '125')
  change('수량(개)', '2')
  change('화물 크기 입력', 'VOLUME')
  change('부피(m³)', '4.8001')
  await submit()
  await waitFor(() => expect(sent).toHaveLength(1))
  expect(sent[0]).toMatchObject({ dispatch_mode: 'DIRECT', volume_m3: '4.8001', quantity: 1 })
  for (const key of ['length_cm', 'width_cm', 'height_cm', 'delivery_deadline_at']) expect(sent[0]).not.toHaveProperty(key)
})

it('개별 치수와 수량은 후보 확인과 등록에 동일하게 보내고 첫 번째 제외 사유를 표시한다', async () => {
  const sent: RequestCreate[] = []
  server.use(
    http.post('*/api/requests/slots/preview/', async ({ request }) => {
      sent.push((await request.json()) as RequestCreate)
      const slots = [['CARGO_DIMENSIONS'], ['CAPACITY', 'CARGO_DIMENSIONS'], ['MISSING_DATA']].map((reason_codes, i) => ({
        pickup_at: `${TOMORROW}T1${i}:00:00+09:00`, expected_unload_at: `${TOMORROW}T15:00:00+09:00`,
        eligible_count: 0, reason_codes,
      }))
      return HttpResponse.json({ evaluated_at: new Date().toISOString(), selected_pickup_at: slots[0]!.pickup_at, slots })
    }),
    http.post('*/api/requests/', async ({ request }) => {
      sent.push((await request.json()) as RequestCreate)
      return HttpResponse.json({ code: 'INVALID_INPUT', message: '입력을 확인해 주세요.', fields: { quantity: ['수량을 확인해 주세요.'] } }, { status: 400 })
    }),
  )
  await fill()
  change('배차 방식', 'AUTO')
  change('화물 크기 입력', 'VOLUME')
  change('부피(m³)', '1')
  change('화물 크기 입력', 'DIMENSIONS')
  change('가로(cm)', '250.1')
  change('세로(cm)', '70')
  change('높이(cm)', '80')
  change('수량(개)', '2')
  await userEvent.click(screen.getByRole('button', { name: '등록 전 후보 수 확인' }))
  expect(await screen.findByText(/화물의 크기 또는 수량이 적재함에 맞지 않습니다/)).toBeTruthy()
  expect(screen.getByText(/중량 또는 부피가 적재 한도를 초과합니다/)).toBeTruthy()
  expect(screen.getByText(/운행 정보나 차량 정보가 부족합니다/)).toBeTruthy()
  expect(screen.queryByRole('button', { name: '이 시각으로 찾기' })).toBeNull()
  expect(sent[0]).toMatchObject({ length_cm: '250.1', width_cm: '70', height_cm: '80', quantity: 2, weight_kg: 500 })
  expect(sent[0]).not.toHaveProperty('volume_m3')
  await userEvent.click(screen.getByRole('button', { name: '자동 추천 요청 등록' }))
  expect(await screen.findByText('수량을 확인해 주세요.')).toBeTruthy()
  expect(sent[1]).toEqual({ ...sent[0], submission_id: expect.any(String) })
  change('수량(개)', '3')
  change('수량(개)', '2')
  expect(screen.queryByText(/화물의 크기 또는 수량이 적재함에 맞지 않습니다/)).toBeNull()
})

it('세 변의 누락·0·잘못된 정밀도와 허용 범위 밖의 수량은 조회와 등록 모두 막는다', async () => {
  let calls = 0
  server.use(http.post('*/api/requests/*', () => { calls++; return HttpResponse.error() }))
  await fill()
  change('배차 방식', 'AUTO')
  change('화물 크기 입력', 'DIMENSIONS')
  change('가로(cm)', '1')
  change('세로(cm)', '1')
  const height = screen.getByLabelText<HTMLInputElement>('높이(cm)')
  expect(height.validity.valueMissing).toBe(true)
  for (const value of ['0', '0.01', '100000']) {
    change('높이(cm)', value)
    expect(height.validity.valid).toBe(false)
  }
  change('높이(cm)', '0.1')
  expect(height.validity.valid).toBe(true)
  for (const value of ['', '0', '1.5', '10001']) {
    change('수량(개)', value)
    expect(screen.getByLabelText<HTMLInputElement>('수량(개)').validity.valid).toBe(false)
  }
  await userEvent.click(screen.getByRole('button', { name: '등록 전 후보 수 확인' }))
  await userEvent.click(screen.getByRole('button', { name: '자동 추천 요청 등록' }))
  expect(calls).toBe(0)
})

it('자동 추천의 등록 전 미리보기는 등록하지 않고 0명과 후보 수를 표시한다', async () => {
  const sent: RequestCreate[] = []
  server.use(
    http.post('*/api/requests/slots/preview/', async ({request}) => {
      sent.push((await request.json()) as RequestCreate)
      const slots = [0,1,2].map((eligible_count, i)=>({
        pickup_at: `${TOMORROW}T${i===2?'11:00':i===1?'10:30':'10:00'}:00+09:00`,
        expected_unload_at: `${TOMORROW}T15:00:00+09:00`, eligible_count,
        reason_codes: eligible_count ? [] : ['TOO_EARLY'],
      }))
      return HttpResponse.json({evaluated_at:new Date().toISOString(),selected_pickup_at:slots[0]!.pickup_at,slots})
    }),
    http.post('*/api/requests/', () => { throw new Error('preview must not register') }),
  )
  await fill()
  await userEvent.selectOptions(screen.getByLabelText('배차 방식'), 'AUTO')
  await userEvent.click(screen.getByRole('button', {name:'등록 전 후보 수 확인'}))
  expect(await screen.findByText('적격 기사 0명')).toBeTruthy()
  expect(screen.getByText('적격 기사 2명')).toBeTruthy()
  expect(screen.getByText('상차 시각까지 도착 불가')).toBeTruthy()
  expect(sent).toHaveLength(1)
  expect(sent[0]!.dispatch_mode).toBe('AUTO')
})

it('화물 종류를 묶음별 목록에서 고르고, 품명을 비우면 종류 이름을 품명으로 보낸다', async () => {
  const sent: RequestCreate[] = []
  server.use(http.post('*/api/requests/', async ({ request }) => {
    sent.push((await request.json()) as RequestCreate)
    return HttpResponse.json({ code: 'INVALID_INPUT', message: '입력값을 확인해 주세요.', fields: { category_code: ['목록에 없는 화물 종류입니다.'] } }, { status: 400 })
  }))
  await fill()
  const kind = screen.getByLabelText<HTMLSelectElement>('화물 종류')
  // 서버 목록의 묶음이 그대로 optgroup이 된다.
  expect([...kind.querySelectorAll('optgroup')].map((group) => group.label)).toEqual(['식품', '공산품', '산업·자재', '주의 화물'])
  await userEvent.selectOptions(kind, 'SEAFOOD')
  await userEvent.clear(screen.getByLabelText('품명 (선택)'))
  await submit()
  await waitFor(() => expect(sent).toHaveLength(1))
  expect(sent[0]).toMatchObject({ category_code: 'SEAFOOD', cargo_category: '수산물' })
  // 서버가 종류를 거부하면 화물 종류 칸 아래에 보여 준다.
  expect((await screen.findByText('목록에 없는 화물 종류입니다.')).parentElement?.textContent).toContain('화물 종류')
})

it('화물 종류를 고르지 않으면 보내지 않는다', async () => {
  let called = false
  server.use(http.post('*/api/requests/', () => { called = true; return HttpResponse.json({}, { status: 201 }) }))
  await fill()
  await userEvent.selectOptions(screen.getByLabelText('화물 종류'), '')
  await submit()
  expect(called).toBe(false)
  expect(screen.getByLabelText<HTMLSelectElement>('화물 종류').validity.valueMissing).toBe(true)
})

it('받는 사람의 휴대폰 번호가 아니면 보내지 않는다', async () => {
  let called = false
  server.use(http.post('*/api/requests/', () => { called = true; return HttpResponse.json({}, { status: 201 }) }))
  await fill()
  const phone = screen.getByLabelText<HTMLInputElement>('받는 사람 휴대폰')
  await userEvent.clear(phone)
  await userEvent.type(phone, '02-123-4567')
  await submit()
  expect(called).toBe(false)
  expect(phone.validity.patternMismatch).toBe(true)
})


it('냉장 식품과 일반 차종의 불일치를 안내하고 서버의 등록 차단 사유를 표시한다', async () => {
  await fill()
  const explanation = '냉장 식품은 냉장 차량을 선택해 주세요.'
  await userEvent.selectOptions(screen.getByLabelText('화물 종류'), 'CHILLED_FOOD')
  expect(screen.getByLabelText('차종').getAttribute('aria-describedby')).toBe('chilled-cargo-hint')
  expect(screen.getByText(explanation)).toBeTruthy()
  await submit()
  await waitFor(() => expect(screen.getAllByText(explanation).some((node) => node.getAttribute('role') === 'alert')).toBe(true))
  expect(screen.getAllByText(explanation).some((node) => node.getAttribute('role') === 'alert')).toBe(true)
  await userEvent.selectOptions(screen.getByLabelText('차종'), 'COLD')
  expect(screen.queryByText(explanation, { selector: '#chilled-cargo-hint' })).toBeNull()
})
