import { cleanup, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw/http'
import { setupServer } from 'msw/node'
import { afterAll, afterEach, beforeAll, expect, it, vi } from 'vitest'
import { Route, Routes } from 'react-router'
import { readDb, writeDb } from '@/mocks/db'
import { handlers } from '@/mocks/handlers'
import { renderAs, signedTrip } from '@/mocks/testing'
import type { FareItem, PaymentCreate } from '@/shared/api/types'
import ShipperRoutes from './routes'

const sent = vi.fn<(body: PaymentCreate) => void>()
const server = setupServer(...handlers)
beforeAll(() => {
  server.listen()
  server.events.on('request:start', ({ request }) => {
    if (request.url.includes('/payments/')) void request.clone().json().then(sent)
  })
})
afterEach(() => { cleanup(); server.resetHandlers(); sent.mockClear() })
afterAll(() => server.close())

const PAYMENTS = '*/api/assignments/:id/payments/'
const cost = (status = 'PENDING'): FareItem =>
  ({ fare_item_id: 'fare-1', item_type: '대기료', amount_krw: 20_000, reason: '1시간 대기', status, reject_reason: null })

/** 운임 110,000원인 1041의 화면 */
async function open(status: string, items: FareItem[] = []) {
  renderAs('shipper', '/shipper/requests/1041', <Routes><Route path="/shipper/*" element={<ShipperRoutes />} /></Routes>)
  signedTrip(status)
  const db = readDb()
  db.settlements = { 'asg-1041': { items, payments: [] } }
  writeDb(db)
  return screen.findByRole('region', { name: /정산|결제|추가 비용/ })
}

it('추가 비용을 승인하면 정산액에 더하고 결제할 수 있게 된다', async () => {
  const panel = await open('COMPLETED', [cost()])
  expect(within(panel).getByRole('heading', { name: '기사가 올린 추가 비용을 확인해 주세요' })).toBeTruthy()
  expect(screen.queryByRole('button', { name: /결제하기/ })).toBeNull()
  await userEvent.click(within(panel).getByRole('button', { name: '대기료 승인하기' }))
  // (110,000 + 20,000) × 1.05
  expect(await screen.findByRole('button', { name: '136,500원 결제하기' })).toBeTruthy()
  expect(within(panel).getByText('승인됨')).toBeTruthy()
})

it('반려는 사유를 적어야 하고 금액은 그대로다', async () => {
  const panel = await open('COMPLETED', [cost()])
  await userEvent.click(within(panel).getByRole('button', { name: '대기료 반려하기' }))
  const confirm = within(panel).getByRole<HTMLButtonElement>('button', { name: '반려 확정' })
  expect(confirm.disabled).toBe(true)
  await userEvent.type(within(panel).getByLabelText('반려 사유'), '대기 기록이 없습니다')
  await userEvent.click(confirm)
  expect(await within(panel).findByText('반려 사유: 대기 기록이 없습니다')).toBeTruthy()
  expect(await screen.findByRole('button', { name: '115,500원 결제하기' })).toBeTruthy()
})

it('하차 전에는 예정액만 보이고 결제할 수 없다', async () => {
  const panel = await open('IN_TRANSIT', [cost()])
  expect(within(panel).getByText('결제 예정액')).toBeTruthy()
  expect(within(panel).getByRole('button', { name: '대기료 승인하기' })).toBeTruthy()
  expect(screen.queryByRole('button', { name: /결제하기/ })).toBeNull()
})

it('거절된 뒤에는 새 번호로 다시 결제해 정산을 마친다', async () => {
  const panel = await open('COMPLETED')
  await userEvent.click(await within(panel).findByRole('radio', { name: '거절되는 카드' }))
  await userEvent.click(within(panel).getByRole('button', { name: '115,500원 결제하기' }))
  expect((await within(panel).findByRole('alert')).textContent).toContain('카드사에서 승인을 거절했습니다.')
  await userEvent.click(within(panel).getByRole('radio', { name: '승인되는 카드' }))
  await userEvent.click(within(panel).getByRole('button', { name: '115,500원 결제하기' }))
  expect(await within(panel).findByRole('heading', { name: '정산을 마쳤습니다' })).toBeTruthy()
  const keys = sent.mock.calls.map(([body]) => body.payment_key)
  expect(new Set(keys).size).toBe(2)
})

it('카드사의 답이 없으면 새로 결제하지 않고 같은 번호로 결과를 확인한다', async () => {
  const panel = await open('COMPLETED')
  await userEvent.click(await within(panel).findByRole('radio', { name: '응답이 없는 카드' }))
  await userEvent.click(within(panel).getByRole('button', { name: '115,500원 결제하기' }))
  await userEvent.click(await within(panel).findByRole('button', { name: '결제 결과 확인하기' }))
  expect(await within(panel).findByRole('heading', { name: '정산을 마쳤습니다' })).toBeTruthy()
  const keys = sent.mock.calls.map(([body]) => body.payment_key)
  expect(keys).toHaveLength(2)
  expect(new Set(keys).size).toBe(1)
})

it('서버와 연결이 끊겨 결과를 모르면 다시 눌러도 같은 결제 번호를 쓴다', async () => {
  server.use(http.post(PAYMENTS, () => HttpResponse.error()))
  const panel = await open('COMPLETED')
  await userEvent.click(await within(panel).findByRole('button', { name: '115,500원 결제하기' }))
  expect(await screen.findByText(/결제됐는지 확인하지 못했습니다/)).toBeTruthy()
  server.resetHandlers()
  await waitFor(() => expect(within(panel).getByRole<HTMLButtonElement>('button', { name: '115,500원 결제하기' }).disabled).toBe(false))
  await userEvent.click(within(panel).getByRole('button', { name: '115,500원 결제하기' }))
  expect(await within(panel).findByRole('heading', { name: '정산을 마쳤습니다' })).toBeTruthy()
  expect(new Set(sent.mock.calls.map(([body]) => body.payment_key)).size).toBe(1)
})

it('보던 사이 금액이 바뀌었으면 결제하지 않고 새 금액을 보여 준다', async () => {
  const panel = await open('COMPLETED')
  await within(panel).findByRole('button', { name: '115,500원 결제하기' })
  const db = readDb()
  db.settlements!['asg-1041']!.items.push(cost('APPROVED'))
  writeDb(db)
  await userEvent.click(within(panel).getByRole('button', { name: '115,500원 결제하기' }))
  expect(await screen.findByText('금액이 바뀌었습니다. 다시 확인해 주세요.')).toBeTruthy()
  expect(await within(panel).findByRole('button', { name: '136,500원 결제하기' })).toBeTruthy()
})

it('요청 목록은 결제가 끝날 때까지 할 일로 보이고, 정산을 마치면 끝남으로 옮긴다', async () => {
  const panel = await open('COMPLETED', [cost()])
  const list = screen.getByRole('navigation', { name: '요청 목록' })
  const filter = (name: string) => userEvent.click(within(list).getByRole('button', { name }))
  expect(await within(list).findByText('승인 필요')).toBeTruthy()
  await userEvent.click(within(panel).getByRole('button', { name: '대기료 승인하기' }))
  expect(await within(list).findByText('결제 필요')).toBeTruthy()
  await filter('할 일 있음')
  expect(within(list).getByText('결제 필요')).toBeTruthy()
  await filter('끝남')
  expect(within(list).queryByText('요청 1041')).toBeNull()
  await userEvent.click(await within(panel).findByRole('button', { name: '136,500원 결제하기' }))
  expect(await within(list).findByText('정산 완료')).toBeTruthy()
})
