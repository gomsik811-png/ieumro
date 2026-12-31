import { act, cleanup, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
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

const ACCEPT = '*/api/calls/:id/accept/'
async function openDialog() {
  renderAs('d3', '/driver/calls/1041', <Routes><Route path="/driver/*" element={<DriverRoutes />} /></Routes>)
  await userEvent.click(await screen.findByRole('button', { name: '수락하기' }))
  return screen.findByRole('button', { name: '수락 확정' })
}

it('빠르게 두 번 눌러도 요청은 한 번만 보낸다', async () => {
  const seen = vi.fn()
  server.events.on('request:start', ({ request }) => void (request.url.includes('/accept/') && seen()))
  await userEvent.dblClick(await openDialog())
  expect(await screen.findByRole('heading', { name: '계약서 확인' })).toBeTruthy()
  expect(seen).toHaveBeenCalledTimes(1)
})

it('화면이 바뀌기 전에 다시 눌려도 요청은 한 번만 보낸다', async () => {
  const seen = vi.fn()
  server.events.on('request:start', ({ request }) => void (request.url.includes('/accept/') && seen()))
  const button = await openDialog()
  act(() => { button.click(); button.click() })
  expect(await screen.findByRole('heading', { name: '계약서 확인' })).toBeTruthy()
  expect(seen).toHaveBeenCalledTimes(1)
})

it('다른 기사가 먼저 수락했으면 콜 목록으로 돌아가 이유를 보여 준다', async () => {
  server.use(http.post(ACCEPT, () => HttpResponse.json({ code: 'TAKEN', message: '다른 기사에게 배차되었습니다.' }, { status: 409 })))
  await userEvent.click(await openDialog())
  expect(await screen.findByText('다른 기사에게 배차되었습니다.')).toBeTruthy()
  expect(await screen.findByRole('heading', { name: '콜 목록' })).toBeTruthy()
})

it('조건이 맞지 않으면 서버가 준 이유를 모두 보여 준다', async () => {
  const reasons = [{ code: 'OFF_DUTY', message: '콜 받기가 꺼져 있습니다.' }, { code: 'OVERLAP', message: '다른 운행과 시간이 겹칩니다.' }]
  server.use(http.post(ACCEPT, () => HttpResponse.json({ code: 'NOT_ELIGIBLE', message: '이 콜을 받을 수 없습니다.', reasons }, { status: 422 })))
  await userEvent.click(await openDialog())
  expect(await screen.findByText('콜 받기가 꺼져 있습니다. 다른 운행과 시간이 겹칩니다.')).toBeTruthy()
})

it('수락 직전 재검사에서 제외되면 적재 한도와 치수 사유를 서버 순서대로 안내한다', async () => {
  const reasons = [
    { code: 'CAPACITY', message: '적재 한도를 넘습니다.' },
    { code: 'CARGO_DIMENSIONS', message: '화물의 크기 또는 수량이 적재함에 맞지 않습니다.' },
  ]
  server.use(http.post(ACCEPT, () => HttpResponse.json({ code: 'NOT_ELIGIBLE', message: '이 콜을 받을 수 없습니다.', reasons }, { status: 422 })))
  await userEvent.click(await openDialog())
  expect(await screen.findByText('적재 한도를 넘습니다. 화물의 크기 또는 수량이 적재함에 맞지 않습니다.')).toBeTruthy()
  expect(await screen.findByRole('heading', { name: '콜 목록' })).toBeTruthy()
})

it('끝까지 응답이 없으면 실패로 단정하지 않고 내 운송에서 확인하게 한다', async () => {
  const tried = vi.fn(() => HttpResponse.error())
  server.use(http.post(ACCEPT, tried))
  await userEvent.click(await openDialog())
  expect(await screen.findByText('수락 결과를 확인하지 못했습니다. 내 운송에서 배차 여부를 확인해 주세요.')).toBeTruthy()
  expect(await screen.findByRole('heading', { name: '내 운송' })).toBeTruthy()
  expect(tried).toHaveBeenCalledTimes(4)
})

it('계약서가 바뀌었으면 자동으로 서명하지 않는다', async () => {
  const sign = vi.fn(() => HttpResponse.json({ code: 'STALE_CONTRACT', message: '계약서가 바뀌었습니다. 최신 내용을 확인한 뒤 서명해 주세요.' }, { status: 409 }))
  server.use(http.post('*/api/assignments/:id/contract/sign/', sign))
  await userEvent.click(await openDialog())
  await userEvent.click(await screen.findByRole('button', { name: '계약서에 서명하기' }))
  expect(await screen.findByText('계약서가 바뀌었습니다. 최신 내용을 확인한 뒤 서명해 주세요.')).toBeTruthy()
  await waitFor(() => expect(screen.getByRole('button', { name: '계약서에 서명하기' })).toHaveProperty('disabled', false))
  expect(sign).toHaveBeenCalledTimes(1)
})
