import { cleanup, screen, waitFor } from '@testing-library/react'
import { HttpResponse, http } from 'msw/http'
import { setupServer } from 'msw/node'
import { afterAll, afterEach, beforeAll, beforeEach, expect, it, vi } from 'vitest'
import { Route, Routes } from 'react-router'
import { readDb } from '@/mocks/db'
import { handlers } from '@/mocks/handlers'
import { renderAs } from '@/mocks/testing'
import type { Assignment } from '@/shared/api/types'
import DriverRoutes from './routes'

const seen = vi.fn()
const server = setupServer(...handlers)
const getCurrentPosition = vi.fn()
beforeAll(() => {
  server.listen()
  server.events.on('request:start', ({ request }) => {
    if (request.method === 'POST' && request.url.includes('/location/')) void request.clone().json().then(seen)
  })
})
beforeEach(() => vi.stubGlobal('navigator', Object.assign(navigator, { geolocation: { getCurrentPosition } })))
afterEach(() => { cleanup(); server.resetHandlers(); seen.mockClear(); getCurrentPosition.mockReset() })
afterAll(() => server.close())

/** 1041을 운송 중으로 만든 내 운송 화면 */
function open(status: string) {
  const db = readDb()
  const request = { ...db.requests.find((item) => item.request_id === '1041')!, status }
  const assignment = { assignment_id: 'as-1', request_id: '1041', status, request, contract_status: 'SIGNED', signed_roles: ['DRIVER', 'SHIPPER'], expected_unload_at: request.pickup_at, depart_at: request.pickup_at } as unknown as Assignment
  const tracking = (position: object | null) => ({ status, path: [[37.19, 127.32], [37.15, 126.9]], position })
  server.use(
    http.get('*/api/assignments/', () => HttpResponse.json([assignment])),
    http.get('*/api/assignments/:id/location/', () => HttpResponse.json(tracking(null))),
    http.post('*/api/assignments/:id/location/', async ({ request: sent }) =>
      HttpResponse.json(tracking({ ...((await sent.json()) as object), recorded_at: new Date().toISOString() }), { status: 201 })),
  )
  renderAs('d3', '/driver/trip', <Routes><Route path="/driver/*" element={<DriverRoutes />} /></Routes>)
}

it('운송 중이면 현재 위치를 보내고 남은 거리를 보여 준다', async () => {
  getCurrentPosition.mockImplementation((done: PositionCallback) => done({ coords: { latitude: 37.17, longitude: 127.11 } } as GeolocationPosition))
  open('IN_TRANSIT')
  await waitFor(() => expect(seen).toHaveBeenCalledWith({ lat: 37.17, lon: 127.11, simulated: false }))
  expect(await screen.findByText('하차지까지 약 19km')).toBeTruthy()
  expect(screen.getByRole('region', { name: '운송 지도' })).toBeTruthy()
})

it('운송을 시작하기 전에는 위치를 묻지도 보내지도 않는다', async () => {
  open('LOADED')
  expect(await screen.findByText('운송을 시작하면 현재 위치를 화주에게 보여 줍니다.')).toBeTruthy()
  expect(getCurrentPosition).not.toHaveBeenCalled()
  expect(seen).not.toHaveBeenCalled()
})

it('위치 권한을 거절하면 이유를 알려 준다', async () => {
  getCurrentPosition.mockImplementation((_: PositionCallback, fail: (error: object) => void) => fail({ code: 1 }))
  open('IN_TRANSIT')
  expect(await screen.findByText(/위치 권한이 꺼져 있습니다/)).toBeTruthy()
  expect(seen).not.toHaveBeenCalled()
})
