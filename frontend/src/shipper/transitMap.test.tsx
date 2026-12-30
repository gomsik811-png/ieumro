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

it.each([
  [0.3, '상차지 근처에서 상차를 완료했습니다.'],
  [52.4, /상차지에서 약 52\.4km 떨어진 곳에서/],
  [null, null],
])('상차 완료를 누른 곳이 %skm 떨어져 있을 때', async (loading_gap_km, text) => {
  server.use(http.get('*/api/assignments/:id/location/', () =>
    HttpResponse.json({ status: 'IN_TRANSIT', path: [], position: null, sharing: true, loading_gap_km })))
  const base = order('1041', 'YI-HS', new Date().toISOString(), { required_type: 'DRY', weight_kg: 2000, fare_krw: 110_000, dispatch_mode: 'DIRECT' })
  const request = { ...base, status: 'IN_TRANSIT', assignment: { assignment_id: 'as-1' } } as unknown as ShipperRequest
  renderAs('shipper', '/', <TransitMap request={request} />)
  expect(await screen.findByText('기사의 위치를 기다리고 있습니다.')).toBeTruthy()
  if (text) expect(screen.getByText(text)).toBeTruthy()
  else expect(screen.queryByText(/상차지/)).toBeNull()
})
