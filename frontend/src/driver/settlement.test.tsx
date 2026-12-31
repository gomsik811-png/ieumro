import { cleanup, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { getResponse } from 'msw'
import { http, HttpResponse } from 'msw/http'
import { setupServer } from 'msw/node'
import { afterAll, afterEach, beforeAll, expect, it } from 'vitest'
import { Route, Routes } from 'react-router'
import { readDb } from '@/mocks/db'
import { handlers } from '@/mocks/handlers'
import { renderAs, signedTrip } from '@/mocks/testing'
import DriverRoutes from './routes'

const server = setupServer(...handlers)
beforeAll(() => server.listen())
afterEach(() => { cleanup(); server.resetHandlers() })
afterAll(() => server.close())

const COSTS = '*/api/assignments/:id/fare-items/'
function open(path: string, status = 'COMPLETED') {
  renderAs('d3', path, <Routes><Route path="/driver/*" element={<DriverRoutes />} /></Routes>)
  signedTrip(status)
}
async function fill() {
  await userEvent.click(await screen.findByRole('radio', { name: '대기료' }))
  await userEvent.type(screen.getByLabelText('금액(원)'), '20000')
  await userEvent.type(screen.getByLabelText('사유'), '1시간 대기')
}
const send = () => userEvent.click(screen.getByRole('button', { name: '화주에게 보내기' }))

it('정산 메뉴에서 비용을 올리면 승인 대기로 보이고 정산액은 아직 그대로다', async () => {
  open('/driver/settlement')
  await userEvent.click(await screen.findByRole('link', { name: '요청 1041 정산' }))
  await userEvent.click(await screen.findByRole('link', { name: '추가 비용 올리기' }))
  await fill()
  await send()
  expect(await screen.findByText('승인 대기')).toBeTruthy()
  expect(await screen.findByText('대기료 20,000원을 화주에게 보냈습니다.')).toBeTruthy()
  expect(screen.getByText('화주 결제를 기다립니다')).toBeTruthy()
  expect(screen.getAllByText('110,000원')).toHaveLength(2)
  // 화주의 수수료와 결제액은 기사에게 오지 않는다.
  expect(screen.queryByText(/115,500|5,500원/)).toBeNull()
})

it('응답이 끊겨 다시 보내도 비용은 한 건만 올라간다', async () => {
  let lost = 0
  server.use(http.post(COSTS, async ({ request }) => {
    if (lost++ >= 3) return undefined
    // 서버는 저장했지만 답이 오지 않은 경우
    await getResponse(handlers, request.clone())
    return HttpResponse.error()
  }))
  open('/driver/settlement/asg-1041/cost')
  await fill()
  await send()
  expect(await screen.findByText(/서버에 연결하지 못했습니다/)).toBeTruthy()
  await waitFor(() => expect(screen.getByRole<HTMLButtonElement>('button', { name: '화주에게 보내기' }).disabled).toBe(false))
  await send()
  expect(await screen.findByText('승인 대기')).toBeTruthy()
  expect(readDb().settlements!['asg-1041']!.items).toHaveLength(1)
})

it('화주가 결제하는 중이면 서버 문구를 보여 주고 입력은 남긴다', async () => {
  const message = '화주가 결제하고 있어 비용을 바꿀 수 없습니다.'
  server.use(http.post(COSTS, () => HttpResponse.json({ code: 'PAYMENT_IN_PROGRESS', message }, { status: 409 })))
  open('/driver/settlement/asg-1041/cost')
  await fill()
  await send()
  expect((await screen.findByRole('alert')).textContent).toBe(message)
  expect(screen.getByLabelText<HTMLInputElement>('금액(원)').value).toBe('20000')
})

it('적던 내용이 있으면 나가기 전에 묻는다', async () => {
  open('/driver/settlement/asg-1041/cost')
  await fill()
  await userEvent.click(screen.getByRole('button', { name: '정산으로' }))
  await userEvent.click(await screen.findByRole('button', { name: '버리고 나가기' }))
  expect(await screen.findByRole('heading', { name: '정산' })).toBeTruthy()
})

it('완료된 운송을 누르면 정산이 열린다', async () => {
  open('/driver/trip')
  await userEvent.click(await screen.findByRole('link', { name: /110,000원/ }))
  expect(await screen.findByRole('heading', { name: '정산' })).toBeTruthy()
})
