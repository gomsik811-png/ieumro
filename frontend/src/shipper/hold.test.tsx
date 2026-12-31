import { cleanup, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw/http'
import { setupServer } from 'msw/node'
import { afterAll, afterEach, beforeAll, expect, it } from 'vitest'
import { Route, Routes } from 'react-router'
import { readDb } from '@/mocks/db'
import { handlers } from '@/mocks/handlers'
import { renderAs } from '@/mocks/testing'
import ShipperRoutes from './routes'

const server = setupServer(...handlers)
beforeAll(() => server.listen())
afterEach(() => { cleanup(); server.resetHandlers() })
afterAll(() => server.close())

/** 구간이 맞는 기사가 없어 보류된 1043. count는 지금 상차 시각에 맞는 기사 수다. */
function answer(count: number) {
  const request = readDb().requests.find((item) => item.request_id === '1043')!
  const hold = { checked_at: request.pickup_at, available_slot_count: 0, reason_codes: count ? [] : ['ROUTE'], paused_until: null }
  const slot = { pickup_at: request.pickup_at, expected_unload_at: request.pickup_at, eligible_count: count, reason_codes: hold.reason_codes }
  server.use(
    http.get('*/api/requests/1043/', () => HttpResponse.json({ ...request, assignment: null, status: 'ON_HOLD', hold })),
    http.get('*/api/requests/1043/slots/', () =>
      HttpResponse.json({ request_id: '1043', revision: 1, evaluated_at: request.pickup_at, selected_pickup_at: request.pickup_at, slots: [slot] })),
  )
}
function open(count: number) {
  answer(count)
  renderAs('shipper', '/shipper/requests/1043', <Routes><Route path="/shipper/*" element={<ShipperRoutes />} /></Routes>)
}

it('막힌 이유를 보여 주고, 콜 목록에 올려 기다릴 수 있다', async () => {
  open(0)
  expect(await screen.findByRole('heading', { name: '가능한 기사가 없어 배차를 보류했습니다' })).toBeTruthy()
  expect(screen.getByText('광주 북구 → 강릉 구간을 운행하는 기사가 없습니다.', { exact: false })).toBeTruthy()
  await userEvent.click(screen.getByRole('link', { name: '콜 목록에 올려 기다리기' }))
  // 등록 화면은 조건이 채워지고 직접 배차로 바뀌어 있다.
  expect((await screen.findByLabelText<HTMLSelectElement>('배차 방식')).value).toBe('DIRECT')
  expect(screen.getByLabelText<HTMLInputElement>('중량(kg)').value).toBe('700')
  await userEvent.click(screen.getByRole('button', { name: '콜 목록에 올리기' }))
  expect(await screen.findByRole('heading', { name: '기사가 수락하기를 기다리고 있습니다' })).toBeTruthy()
})

it('기다리는 동안 맞는 기사가 생기면 안내와 시간대 표가 함께 바뀐다', async () => {
  open(0)
  await screen.findByRole('heading', { name: '가능한 기사가 없어 배차를 보류했습니다' })
  answer(1)
  expect(await screen.findByRole('heading', { name: '지금 조건에 맞는 기사가 있습니다' }, { timeout: 8_000 })).toBeTruthy()
  expect(screen.getByText('적격 기사 1명')).toBeTruthy()
  const panel = screen.getByRole('region', { name: '다음에 할 수 있는 일' })
  expect(within(panel).queryByText(/주요 배차 보류 사유/)).toBeNull()
  expect(screen.getByRole('button', { name: '현재 시각으로 다시 찾기' })).toBeTruthy()
}, 12_000)

it('기사 기다리기를 켜고 끌 수 있다', async () => {
  const sent: unknown[] = []
  let waiting = false
  const request = readDb().requests.find((item) => item.request_id === '1043')!
  open(0)
  server.use(
    http.get('*/api/requests/1043/', () => HttpResponse.json({ ...request, assignment: null, status: 'ON_HOLD', waiting, hold: { checked_at: request.pickup_at, available_slot_count: 0, reason_codes: ['ROUTE'], paused_until: null } })),
    http.put('*/api/requests/1043/waiting/', async ({ request: sentRequest }) => {
      const body = (await sentRequest.json()) as { waiting: boolean }
      sent.push(body)
      waiting = body.waiting
      return HttpResponse.json({})
    }),
  )
  await userEvent.click(await screen.findByRole('button', { name: '기사 기다리기' }))
  expect(await screen.findByText('기사를 기다리고 있습니다.')).toBeTruthy()
  await userEvent.click(screen.getByRole('button', { name: '그만 기다리기' }))
  expect(await screen.findByRole('button', { name: '기사 기다리기' })).toBeTruthy()
  expect(sent).toEqual([{ waiting: true }, { waiting: false }])
})
