import { cleanup, screen } from '@testing-library/react'
import { http, HttpResponse } from 'msw/http'
import { setupServer } from 'msw/node'
import { afterAll, afterEach, beforeAll, expect, it } from 'vitest'
import { order } from '@/mocks/db'
import { renderAs } from '@/mocks/testing'
import type { ShipperRequest } from '@/shared/api/types'
import { TransitMap } from './TransitMap'

const server = setupServer()
beforeAll(() => server.listen())
afterEach(() => { cleanup(); server.resetHandlers() })
afterAll(() => server.close())

const request = {
  ...order('1041', 'YI-HS', new Date().toISOString(), { required_type: 'DRY', weight_kg: 2000, fare_krw: 110_000, dispatch_mode: 'DIRECT' }),
  status: 'IN_TRANSIT', assignment: { assignment_id: 'as-1' },
} as unknown as ShipperRequest
const show = (more: object) => {
  server.use(http.get('*/api/assignments/:id/location/', () =>
    HttpResponse.json({ status: 'IN_TRANSIT', path: [], position: null, sharing: true, loading_gap_km: null, ...more })))
  renderAs('shipper', '/', <TransitMap request={request} />)
}

it.each([
  [0.3, '상차지 근처에서 상차를 완료했습니다.'],
  [52.4, /상차지에서 약 52\.4km 떨어진 곳에서/],
  [null, '상차 위치를 확인하지 못했습니다.'],
])('상차 완료를 누른 곳이 %skm 떨어져 있을 때', async (loading_gap_km, text) => {
  show({ loading_gap_km })
  expect(await screen.findByText(text)).toBeTruthy()
  expect(screen.getAllByText(/상차/)).toHaveLength(1)
})

it.each([
  ['위치 제공에 동의하지 않았으면', { sharing: false }, '이 운송은 현재 위치를 제공하지 않습니다.'],
  ['시연 주행이면', { position: { lat: 37.1, lon: 127.1, recorded_at: new Date().toISOString(), simulated: true } }, /가상 위치/],
])('%s 상차 위치를 말하지 않는다', async (_, more, text) => {
  show(more)
  expect(await screen.findByText(text)).toBeTruthy()
  expect(screen.queryByText(/상차/)).toBeNull()
})
