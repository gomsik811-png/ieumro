import { cleanup, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw/http'
import { setupServer } from 'msw/node'
import { afterAll, afterEach, beforeAll, expect, it, vi } from 'vitest'
import { Route, Routes } from 'react-router'
import { readDb, writeDb, type Db } from '@/mocks/db'
import { handlers } from '@/mocks/handlers'
import { renderAs, signedTrip } from '@/mocks/testing'
import { clock, dayClock } from '@/shared/state/format'
import ShipperRoutes from './routes'

vi.stubGlobal('matchMedia', () => ({ matches: true }))
URL.createObjectURL = () => 'blob:photo'
URL.revokeObjectURL = () => undefined
const server = setupServer(...handlers)
beforeAll(() => server.listen())
afterEach(() => { cleanup(); server.resetHandlers() })
afterAll(() => server.close())

const now = () => new Date().toISOString()
function prepare(more: Partial<Db['receipts'][string]>) {
  signedTrip('IN_TRANSIT')
  const db = readDb()
  if (more.exception) db.assignments[0]!.proofs.push({ proof_id: 'p1', url: '', registered_at: now() })
  db.receipts['asg-1041'] = { arrived_at: now(), exception: null, confirmed_at: null, confirmed_by: null, sent: { code: '482913', sent_at: now(), remaining_attempts: 5 }, resends: 0, messages: [], ...more }
  writeDb(db)
}
function open(more: Partial<Db['receipts'][string]> = {}) {
  renderAs('shipper', '/shipper/requests/1041', <Routes><Route path="/shipper/*" element={<ShipperRoutes />} /></Routes>)
  prepare(more)
}
const PENDING = { status: 'PENDING', reason: '받는 사람이 없음. 경비실에 맡김', requested_at: now(), reject_reason: null } as const
const receipt = () => readDb().receipts['asg-1041']!

it('도착 전에는 언제 번호가 가는지 알려 준다', async () => {
  open({ arrived_at: null, sent: null })
  expect(await screen.findByText(/도착하면 받는 사람에게 인수 번호를 보냅니다/)).toBeTruthy()
  expect(screen.getByText('김인수, 010-0000-0000')).toBeTruthy()
  expect(screen.queryByRole('button', { name: '승인하고 하차 완료' })).toBeNull()
})

it('기사의 사진과 사유를 보고 승인해야 하차가 완료된다', async () => {
  open({ exception: PENDING })
  expect(await screen.findByText(/경비실에 맡김/)).toBeTruthy()
  expect(await screen.findByRole('img', { name: '기사가 올린 하차 사진' })).toBeTruthy()
  expect((await screen.findByRole('link', { name: /요청 1041/ })).textContent).toContain('하차 승인 필요')
  await userEvent.click(screen.getByRole('button', { name: '승인하고 하차 완료' }))
  expect(receipt().confirmed_at).toBeNull()
  await userEvent.click(screen.getByRole('button', { name: '하차 승인' }))
  expect(await screen.findByText(/화주의 승인으로 하차를 확인했습니다/)).toBeTruthy()
  expect(receipt().confirmed_by).toBe('SHIPPER')
})

it('반려하려면 사유가 필요하고, 하차는 끝나지 않는다', async () => {
  open({ exception: PENDING })
  await userEvent.click(await screen.findByRole('button', { name: '반려' }))
  await userEvent.click(screen.getByRole('button', { name: '반려하기' }))
  expect(receipt().exception?.status).toBe('PENDING')
  await userEvent.type(screen.getByLabelText('반려 사유'), '화물이 보이지 않습니다')
  await userEvent.click(screen.getByRole('button', { name: '반려하기' }))
  await waitFor(() => expect(receipt().exception).toMatchObject({ status: 'REJECTED', reject_reason: '화물이 보이지 않습니다' }))
  expect(receipt().confirmed_at).toBeNull()
})

it('도착한 뒤 연락처를 고치면 새 번호를 보낸다', async () => {
  open()
  await userEvent.click(await screen.findByRole('button', { name: '받는 사람 고치기' }))
  expect(screen.getByText(/이전에 보낸 번호는 쓸 수 없습니다/)).toBeTruthy()
  const phone = screen.getByLabelText('받는 사람 휴대폰')
  await userEvent.clear(phone)
  await userEvent.type(phone, '010-1111-2222')
  await userEvent.click(screen.getByRole('button', { name: '저장' }))
  expect(await screen.findByText('김인수, 010-1111-2222')).toBeTruthy()
  expect(receipt().messages).toHaveLength(1)
})

it('받는 사람 휴대폰은 시연 서버에서만 펼칠 수 있다', async () => {
  open({ messages: [{ body: '인수 번호 482 913을 알려 주세요.', sent_at: now() }] })
  await userEvent.click(await screen.findByRole('button', { name: '받는 사람 휴대폰 보기 (시연)' }))
  expect(await screen.findByText('482 913')).toBeTruthy()
  cleanup()
  server.use(http.get('*/receiver-messages/', () => HttpResponse.json({ code: 'NOT_FOUND', message: '없는 주소입니다.' }, { status: 404 })))
  open()
  expect(await screen.findByText(/하차지에 도착했습니다. 받는 사람이/)).toBeTruthy()
  expect(screen.queryByRole('button', { name: /받는 사람 휴대폰/ })).toBeNull()
})

it('번호가 잠기면 화주도 다시 보낼 수 있다', async () => {
  open({ sent: { code: '482913', sent_at: new Date(Date.now() - 120_000).toISOString(), remaining_attempts: 0 } })
  await userEvent.click(await screen.findByRole('button', { name: '번호 다시 보내기' }))
  expect(await screen.findByText(/받는 사람이 기사에게 인수 번호를 알려 주면/)).toBeTruthy()
  expect(receipt().messages).toHaveLength(1)
})

it('혼적으로 하차가 늦어지면 지금 예정과 계약서의 시각을 함께 보여 준다', async () => {
  open({ arrived_at: null, sent: null })
  const db = readDb()
  const agreed = db.assignments[0]!.terms.expected_dropoff_at
  db.assignments[0]!.expected_unload_at = new Date(Date.parse(agreed) + 45 * 60_000).toISOString()
  writeDb(db)
  expect(await screen.findByText(`계약서에는 ${dayClock(agreed)}`)).toBeTruthy()
  expect(screen.getByText(`${clock(db.assignments[0]!.expected_unload_at)} 예정`)).toBeTruthy()
})
