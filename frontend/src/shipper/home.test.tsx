import { cleanup, screen, waitFor } from '@testing-library/react'
import { http } from 'msw/http'
import { setupServer } from 'msw/node'
import { afterAll, afterEach, beforeAll, expect, it, vi } from 'vitest'
import { Route, Routes } from 'react-router'
import { handlers } from '@/mocks/handlers'
import { renderAs } from '@/mocks/testing'
import ShipperRoutes from './routes'

vi.stubGlobal('matchMedia', () => ({ matches: true }))
const wait = (ms: number) => new Promise((done) => setTimeout(done, ms))
const server = setupServer(...handlers)
beforeAll(() => server.listen())
afterEach(() => { cleanup(); server.resetHandlers(); window.history.replaceState(null, '', '/') })
afterAll(() => server.close())

const openHome = () => renderAs('shipper', '/shipper', <Routes><Route path="/shipper/*" element={<ShipperRoutes />} /></Routes>, true)

it('넓은 화면의 첫 화면은 최근 요청을 연다', async () => {
  openHome()
  await waitFor(() => expect(window.location.pathname).toBe('/shipper/requests/1043'))
})

it('목록을 받는 사이 다른 화면을 눌렀으면 최근 요청으로 덮어쓰지 않는다', async () => {
  server.use(http.get('*/api/requests/', async () => { await wait(100) }))
  openHome()
  // 링크를 누르면 주소가 먼저 바뀌고 화면은 조금 뒤에 바뀐다. 그 사이의 상태를 만든다.
  window.history.pushState(null, '', '/shipper/requests/new')
  expect(await screen.findByText('요청 1043')).toBeTruthy()
  await wait(50)
  expect(window.location.pathname).toBe('/shipper/requests/new')
})
