import { cleanup, fireEvent, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw/http'
import { setupServer } from 'msw/node'
import { afterAll, afterEach, beforeAll, expect, it, vi } from 'vitest'
import { Route, Routes } from 'react-router'
import { handlers } from '@/mocks/handlers'
import { renderAs } from '@/mocks/testing'
import type { RequestCreate } from '@/shared/api/types'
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
  expect((await screen.findByText('희망 시각보다 빠를 수 없습니다.')).parentElement?.textContent).toContain('늦어도 이때까지')
  expect(screen.getByLabelText('중량(kg)')).toHaveProperty('value', '500')
})

it('혼적을 허용하면 부피와 배송 마감을 입력해야 한다', async () => {
  await fill()
  expect(screen.queryByLabelText('부피(m³)')).toBeNull()
  await userEvent.click(screen.getByRole('checkbox'))
  expect(screen.getByLabelText('부피(m³)')).toHaveProperty('required', true)
  expect(screen.getByLabelText('배송 마감')).toHaveProperty('required', true)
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
