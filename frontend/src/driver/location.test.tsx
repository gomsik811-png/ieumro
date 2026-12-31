import { cleanup, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { HttpResponse, http } from 'msw/http'
import { setupServer } from 'msw/node'
import { afterAll, afterEach, beforeAll, beforeEach, expect, it, vi } from 'vitest'
import { Route, Routes } from 'react-router'
import { readDb, writeDb } from '@/mocks/db'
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
function open(status: string, agreed = true) {
  const db = readDb()
  const request = { ...db.requests.find((item) => item.request_id === '1041')!, status }
  const assignment = { assignment_id: 'as-1', request_id: '1041', is_next: true, status, request, contract_status: 'SIGNED', signed_roles: ['DRIVER', 'SHIPPER'], expected_unload_at: request.pickup_at, depart_at: request.pickup_at } as unknown as Assignment
  const tracking = (position: object | null) => ({ status, path: [[37.19, 127.32], [37.15, 126.9]], position, sharing: agreed, loading_gap_km: null })
  server.use(
    http.get('*/api/assignments/', () => HttpResponse.json([assignment])),
    http.get('*/api/assignments/:id/location/', () => HttpResponse.json(tracking(null))),
    http.post('*/api/assignments/:id/location/', async ({ request: sent }) =>
      HttpResponse.json(tracking({ ...((await sent.json()) as object), recorded_at: new Date().toISOString() }), { status: 201 })),
  )
  const moved = vi.fn()
  server.use(http.post('*/api/assignments/:id/status/', async ({ request: sent }) => {
    moved(await sent.json())
    return HttpResponse.json(assignment)
  }))
  renderAs('d3', '/driver/trip', <Routes><Route path="/driver/*" element={<DriverRoutes />} /></Routes>)
  if (agreed) {
    const saved = readDb()
    saved.consents.d3 = new Date().toISOString()
    writeDb(saved)
  }
  return moved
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
  expect(await screen.findByText('출발하면 현재 위치를 화주에게 보여 줍니다.')).toBeTruthy()
  expect(getCurrentPosition).not.toHaveBeenCalled()
  expect(seen).not.toHaveBeenCalled()
})

it('위치 권한을 거절하면 이유를 알려 준다', async () => {
  getCurrentPosition.mockImplementation((_: PositionCallback, fail: (error: object) => void) => fail({ code: 1 }))
  open('IN_TRANSIT')
  expect(await screen.findByText(/위치 권한이 꺼져 있습니다/)).toBeTruthy()
  expect(seen).not.toHaveBeenCalled()
})

it('처음 운송을 시작할 때 동의를 받고, 동의한 뒤에 운송을 시작한다', async () => {
  const moved = open('LOADED', false)
  await userEvent.click(await screen.findByRole('button', { name: '출발하기' }))
  const dialog = await screen.findByRole('alertdialog')
  expect(within(dialog).getByText('이 화물을 맡긴 화주')).toBeTruthy()
  expect(moved).not.toHaveBeenCalled()
  await userEvent.click(within(dialog).getByRole('button', { name: '동의하고 출발' }))
  await waitFor(() => expect(moved).toHaveBeenCalledTimes(1))
  expect(readDb().consents.d3).toBeTruthy()
})

it('동의하지 않아도 운송을 시작할 수 있다', async () => {
  const moved = open('LOADED', false)
  await userEvent.click(await screen.findByRole('button', { name: '출발하기' }))
  await userEvent.click(await screen.findByRole('button', { name: '동의하지 않고 출발' }))
  await waitFor(() => expect(moved).toHaveBeenCalledTimes(1))
  expect(readDb().consents.d3).toBeUndefined()
})

it('동의하지 않았으면 운송 중에도 위치를 묻지 않고, 나중에 동의할 수 있다', async () => {
  getCurrentPosition.mockImplementation((done: PositionCallback) => done({ coords: { latitude: 37.17, longitude: 127.11 } } as GeolocationPosition))
  open('IN_TRANSIT', false)
  await userEvent.click(await screen.findByRole('button', { name: '위치 제공에 동의하기' }))
  expect(getCurrentPosition).not.toHaveBeenCalled()
  await userEvent.click(await screen.findByRole('button', { name: '동의하기' }))
  await waitFor(() => expect(seen).toHaveBeenCalledWith({ lat: 37.17, lon: 127.11, simulated: false }))
})

it('내 정보에서 동의를 거둘 수 있다', async () => {
  renderAs('d3', '/driver/me', <Routes><Route path="/driver/*" element={<DriverRoutes />} /></Routes>)
  const db = readDb()
  db.consents.d3 = new Date().toISOString()
  writeDb(db)
  await userEvent.click(await screen.findByRole('button', { name: '동의 거두기' }))
  await userEvent.click(within(await screen.findByRole('alertdialog')).getByRole('button', { name: '동의 거두기' }))
  expect(await screen.findByRole('button', { name: '내용 보고 동의하기' })).toBeTruthy()
  expect(readDb().consents.d3).toBeUndefined()
})

const DEPART = '상차 완료하고 출발'

it('버튼 하나로 누른 곳과 함께 상차를 완료하고 이어서 출발한다', async () => {
  getCurrentPosition.mockImplementation((done: PositionCallback) => done({ coords: { latitude: 37.19, longitude: 127.32 } } as GeolocationPosition))
  const moved = open('ASSIGNED')
  await waitFor(async () => {
    await userEvent.click(await screen.findByRole('button', { name: DEPART }))
    expect(moved).toHaveBeenCalled()
  })
  await waitFor(() => expect(moved.mock.calls.flat()).toEqual([{ status: 'LOADED', lat: 37.19, lon: 127.32 }, { status: 'IN_TRANSIT' }]))
})

it('위치를 찾지 못하거나 동의하지 않아도 출발할 수 있다', async () => {
  getCurrentPosition.mockImplementation((_: PositionCallback, fail: (error: object) => void) => fail({ code: 1 }))
  const moved = open('ASSIGNED', false)
  await userEvent.click(await screen.findByRole('button', { name: DEPART }))
  await userEvent.click(await screen.findByRole('button', { name: '동의하지 않고 출발' }))
  await waitFor(() => expect(moved.mock.calls.flat()).toEqual([{ status: 'LOADED' }, { status: 'IN_TRANSIT' }]))
  expect(getCurrentPosition).not.toHaveBeenCalled()
  moved.mockClear()
  await userEvent.click(await screen.findByRole('button', { name: DEPART }))
  await userEvent.click(await screen.findByRole('button', { name: '동의하고 출발' }))
  await waitFor(() => expect(moved.mock.calls.flat()).toEqual([{ status: 'LOADED' }, { status: 'IN_TRANSIT' }]))
  expect(getCurrentPosition).toHaveBeenCalled()
})
