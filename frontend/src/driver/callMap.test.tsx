import { cleanup, screen } from '@testing-library/react'
import { http, HttpResponse } from 'msw/http'
import { setupServer } from 'msw/node'
import { afterAll, afterEach, beforeAll, expect, it, vi } from 'vitest'
import { Route, Routes } from 'react-router'
import { handlers } from '@/mocks/handlers'
import { renderAs } from '@/mocks/testing'
import DriverRoutes from './routes'

const server = setupServer(...handlers)
beforeAll(() => server.listen())
afterEach(() => { cleanup(); server.resetHandlers() })
afterAll(() => server.close())

const PATH = '*/api/hubs/path/'
const NO_ROAD = '도로 경로를 보여 줄 수 없어 상차지와 하차지만 표시합니다.'
const open = () => renderAs('d3', '/driver/calls/1041', <Routes><Route path="/driver/*" element={<DriverRoutes />} /></Routes>)

it('수락하기 전에 이 콜의 구간을 지도로 보여 준다', async () => {
  const asked = vi.fn()
  server.use(http.get(PATH, ({ request }) => {
    asked(new URL(request.url).search)
    return HttpResponse.json({ path: [[37.19, 127.32], [37.15, 126.9]] })
  }))
  open()
  expect(await screen.findByRole('region', { name: '가는 길 지도' })).toBeTruthy()
  await vi.waitFor(() => expect(asked).toHaveBeenCalledExactlyOnceWith('?origin_hub_id=YI&destination_hub_id=HS'))
  expect(screen.queryByText(NO_ROAD)).toBeNull()
})

it('경로가 없는 구간이어도 지도와 수락 버튼은 그대로 쓴다', async () => {
  server.use(http.get(PATH, () => HttpResponse.json({ path: [] })))
  open()
  expect(await screen.findByText(NO_ROAD)).toBeTruthy()
  expect(screen.getByRole('region', { name: '가는 길 지도' })).toBeTruthy()
  expect(screen.getByRole('button', { name: '수락하기' })).toHaveProperty('disabled', false)
})
