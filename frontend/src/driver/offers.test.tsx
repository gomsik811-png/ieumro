import { cleanup, screen, within } from '@testing-library/react'
import { http, HttpResponse } from 'msw/http'
import { setupServer } from 'msw/node'
import { afterAll, afterEach, beforeAll, expect, it } from 'vitest'
import { Route, Routes } from 'react-router'
import { handlers } from '@/mocks/handlers'
import { order } from '@/mocks/db'
import { renderAs } from '@/mocks/testing'
import DriverRoutes from './routes'

const server = setupServer(...handlers)
beforeAll(() => server.listen())
afterEach(() => { cleanup(); server.resetHandlers() })
afterAll(() => server.close())

it('현우 API 계약에 맞춰 운임·구간·하차 시각을 표시하고 열린 콜에서만 응답한다', async () => {
  const pickup = '2026-12-24T10:30:00+09:00'
  const cargo = order('1042', 'DJ-BS', pickup, { required_type: 'COLD', weight_kg: 800, fare_krw: 312000, dispatch_mode: 'AUTO' })
  const fit = { expected_unload_at: '2026-12-24T14:30:00+09:00', depart_at: pickup, work_ends_at: '2026-12-24T18:00:00+09:00', remaining_min: 210, deadhead_km: 4, capacity_kg: 1000 }
  server.use(http.get('*/api/offers/', () => HttpResponse.json(
    ['PENDING', 'EXPIRED', 'CANCELLED'].map(response => ({ ...cargo, offer_id: response, response, expires_at: pickup, cancel_reason: null, fit }))
  )))
  renderAs('d3', '/driver/offers', <Routes><Route path="/driver/*" element={<DriverRoutes />} /></Routes>)
  expect(await screen.findAllByText('312,000원')).toHaveLength(3)
  const articles = screen.getAllByRole('article')
  expect(articles).toHaveLength(3)
  expect(within(articles[0]!).getByText('대전')).toBeTruthy()
  expect(within(articles[0]!).getByText('부산')).toBeTruthy()
  // 수락하기 전에 상차지까지의 거리와 운송 거리를 볼 수 있어야 한다.
  expect(articles[0]!.textContent).toContain('상차지까지 4km')
  expect(articles[0]!.textContent).toContain('운송 260km')
  expect(within(articles[0]!).getByText(/예상 하차.*14:30/)).toBeTruthy()
  expect(within(articles[0]!).getByRole('button', { name: '수락' })).toBeTruthy()
  expect(within(articles[0]!).getByRole('button', { name: '거절' })).toBeTruthy()
  for (const card of articles.slice(1)) expect(within(card).queryByRole('button')).toBeNull()
  expect(screen.getByText('응답 기한 만료')).toBeTruthy()
  expect(screen.getByText('마감된 추천 콜')).toBeTruthy()
})
