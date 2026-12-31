import { cleanup, fireEvent, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { getResponse } from 'msw'
import { http, HttpResponse } from 'msw/http'
import { setupServer } from 'msw/node'
import { afterAll, afterEach, beforeAll, expect, it, vi } from 'vitest'
import { Route, Routes } from 'react-router'
import { readDb, writeDb, type Db } from '@/mocks/db'
import { handlers } from '@/mocks/handlers'
import { renderAs, signedTrip } from '@/mocks/testing'
import DriverRoutes from './routes'

const server = setupServer(...handlers)
beforeAll(() => server.listen())
afterEach(() => { cleanup(); server.resetHandlers() })
afterAll(() => server.close())

const AGO = (minutes: number) => new Date(Date.now() - minutes * 60_000).toISOString()
const PAGE = '/driver/assignments/asg-1041/receipt'
function open(path: string, prepare?: (db: Db) => void) {
  renderAs('d3', path, <Routes><Route path="/driver/*" element={<DriverRoutes />} /></Routes>)
  signedTrip('IN_TRANSIT')
  const db = readDb()
  prepare?.(db)
  writeDb(db)
}
const CODE = '482913'
const arrived = (more: Partial<Db['receipts'][string]> = {}) => (db: Db) => {
  const sent_at = new Date().toISOString()
  db.receipts['asg-1041'] = {
    arrived_at: sent_at, exception: null, confirmed_at: null, confirmed_by: null, resends: 0, messages: [],
    sent: { code: CODE, sent_at, remaining_attempts: 5 }, ...more,
  }
}
async function enter(code: string) {
  await userEvent.type(await screen.findByLabelText('인수 번호 6자리'), code)
  await userEvent.click(screen.getByRole('button', { name: '확인하고 하차 완료' }))
}
const status = () => readDb().requests.find((item) => item.request_id === '1041')!.status

it('도착을 알리면 번호가 받는 사람에게만 가고, 기사가 받는 응답에는 번호가 없다', async () => {
  const seen: string[] = []
  const watch = ({ response }: { response: Response }) => void response.clone().text().then((text) => seen.push(text))
  server.events.on('response:mocked', watch)
  open('/driver/trip')
  await userEvent.click(await screen.findByRole('button', { name: '하차지 도착' }))
  await userEvent.click(screen.getByRole('button', { name: '도착했습니다' }))
  expect(await screen.findByRole('heading', { name: '인수 번호 확인' })).toBeTruthy()
  expect(await screen.findByText(/1분 뒤에 다시 보낼 수 있습니다/)).toBeTruthy()
  expect(screen.getByRole('button', { name: '번호 다시 보내기' })).toHaveProperty('disabled', true)
  const { code } = readDb().receipts['asg-1041']!.sent!
  await waitFor(() => expect(seen.some((text) => text.includes('remaining_attempts'))).toBe(true))
  expect(seen.some((text) => text.includes(code) || text.includes(`${code.slice(0, 3)} ${code.slice(3)}`))).toBe(false)
  expect(status()).toBe('IN_TRANSIT')
  server.events.removeAllListeners()
})

it('맞는 번호를 넣으면 하차가 완료된다', async () => {
  open(PAGE, arrived())
  await enter(CODE)
  expect(await screen.findByText('하차를 완료했습니다')).toBeTruthy()
  expect(status()).toBe('COMPLETED')
})

it('5번 틀리면 잠기고, 다시 보내면 이전 번호는 쓸 수 없다', async () => {
  open(PAGE, arrived({ sent: { code: CODE, sent_at: AGO(2), remaining_attempts: 2 } }))
  await enter('000000')
  expect((await screen.findByText(/1번 더 입력할 수 있습니다/)).textContent).toContain('인수 번호가 맞지 않습니다.')
  await enter('000000')
  expect(await screen.findByText(/5회 잘못 입력해 잠겼습니다/)).toBeTruthy()
  expect(screen.queryByRole('button', { name: '확인하고 하차 완료' })).toBeNull()
  await userEvent.click(screen.getByRole('button', { name: '번호 다시 보내기' }))
  expect(await screen.findByRole('button', { name: '확인하고 하차 완료' })).toBeTruthy()
  const next = readDb().receipts['asg-1041']!.sent!.code
  await enter(CODE === next ? '111111' : CODE)
  expect(await screen.findByText(/4번 더 입력할 수 있습니다/)).toBeTruthy()
  expect(status()).toBe('IN_TRANSIT')
})

it('유효 시간이 지난 번호는 맞아도 받지 않는다', async () => {
  open(PAGE, arrived({ sent: { code: CODE, sent_at: AGO(31), remaining_attempts: 5 } }))
  expect(await screen.findByText(/유효 시간이 지났습니다/)).toBeTruthy()
  expect(screen.getByLabelText('인수 번호 6자리')).toHaveProperty('disabled', true)
})

it('답이 오지 않아도 같은 번호를 저절로 다시 보내지 않고 입력한 번호를 지킨다', async () => {
  let sent = 0
  open(PAGE, arrived())
  server.use(http.post('*/receipt-code/verify/', () => { sent += 1; return HttpResponse.error() }))
  await enter(CODE)
  expect(await screen.findByText(/서버에 연결하지 못했습니다/)).toBeTruthy()
  expect(sent).toBe(1)
  expect(screen.getByLabelText('인수 번호 6자리')).toHaveProperty('value', '482 913')
})

it('받는 사람이 없는 예전 요청은 화주에게 사진과 사유를 보낸다', async () => {
  open(PAGE, (db) => {
    arrived({ sent: null })(db)
    Object.assign(db.requests.find((item) => item.request_id === '1041')!, { receiver_name: null, receiver_phone: null })
  })
  expect(await screen.findByText(/받는 사람이 등록되지 않아/)).toBeTruthy()
  expect(screen.queryByLabelText('인수 번호 6자리')).toBeNull()
  expect(screen.getByLabelText('내린 화물 사진')).toHaveProperty('required', true)
  expect(screen.getByLabelText('설명')).toHaveProperty('value', '받는 사람이 등록되지 않은 요청')
  // 화주가 뒤늦게 등록하면 번호를 입력할 수 있고, 맞지 않게 된 사유는 남지 않는다.
  const db = readDb()
  Object.assign(db.requests.find((item) => item.request_id === '1041')!, { receiver_name: '김인수', receiver_phone: '010-0000-0000' })
  arrived()(db)
  writeDb(db)
  expect(await screen.findByLabelText('인수 번호 6자리', {}, { timeout: 8_000 })).toBeTruthy()
  await userEvent.click(screen.getByRole('button', { name: '인수 번호를 받지 못했나요?' }))
  expect(screen.getByLabelText('설명 (선택)')).toHaveProperty('value', '')
}, 15_000)

it('승인 요청만 실패하면 같은 사진 번호로 다시 보낸다', async () => {
  // jsdom의 FormData는 Node의 요청 본문으로 쓸 수 없어 글자로 바꿔 보낸다.
  vi.stubGlobal('FormData', class extends URLSearchParams {})
  const photos: string[] = []
  let asked = 0
  // jsdom은 시험에서 고른 파일을 필수 검사에 반영하지 않아 폼을 바로 보낸다.
  const send = () => fireEvent.submit(screen.getByLabelText('내린 화물 사진').closest('form')!)
  open(PAGE, arrived())
  server.use(
    http.post('*/proofs/', async ({ request }) => {
      photos.push(/submission_id=(\w+)/.exec(await request.text())?.[1] ?? '')
      return HttpResponse.json({ proof_id: 'p1', url: '', registered_at: AGO(0) }, { status: 201 })
    }),
    http.post('*/receipt-exception/', () => { asked += 1; return asked === 1 ? HttpResponse.error() : HttpResponse.json({ code: 'PROOF_REQUIRED', message: '사진이 필요합니다.' }, { status: 409 }) }),
  )
  await userEvent.click(await screen.findByRole('button', { name: '인수 번호를 받지 못했나요?' }))
  await userEvent.click(screen.getByRole('radio', { name: '받는 사람이 없음' }))
  await userEvent.upload(screen.getByLabelText('내린 화물 사진'), new File(['x'], 'a.jpg', { type: 'image/jpeg' }))
  send()
  expect(await screen.findByText(/서버에 연결하지 못했습니다/)).toBeTruthy()
  await waitFor(() => expect(screen.getByRole('button', { name: '화주에게 보내기' })).toHaveProperty('disabled', false), { timeout: 12_000 })
  send()
  expect(await screen.findByText('사진이 필요합니다.')).toBeTruthy()
  expect(photos).toHaveLength(2)
  expect(photos[0]).toMatch(/^[0-9a-f]{32}$/)
  expect(photos[1]).toBe(photos[0])
  vi.unstubAllGlobals()
}, 20_000)

it('반려되면 이유를 보여 주고 번호 입력과 다시 요청이 모두 열려 있다', async () => {
  open(PAGE, arrived({ exception: { status: 'REJECTED', reason: '받는 사람이 없음', requested_at: new Date().toISOString(), reject_reason: '화물이 보이지 않습니다' } }))
  expect((await screen.findByRole('alert')).textContent).toContain('화물이 보이지 않습니다')
  expect(screen.getByLabelText('인수 번호 6자리')).toBeTruthy()
  expect(screen.getByRole('button', { name: '인수 번호를 받지 못했나요?' })).toBeTruthy()
})

it('모의 서버: 늦게 도착한 요청이 그사이 바뀐 상태를 옛값으로 덮지 않는다', async () => {
  open('/driver/trip')
  const send = (path: string, body?: ReadableStream) =>
    getResponse(handlers, new Request(`${location.origin}/api/assignments/asg-1041/${path}/`, {
      method: 'POST', headers: { Authorization: 'Bearer d3' }, body, duplex: 'half',
    } as RequestInit))
  let finish = () => {}
  const slow = new ReadableStream({
    start(stream) {
      finish = () => { stream.enqueue(new TextEncoder().encode('{"content_sha256":"a"}')); stream.close() }
    },
  })
  const late = send('contract/sign', slow)
  await new Promise((resolve) => setTimeout(resolve, 50))
  await send('arrive')
  finish()
  expect((await late)?.status).toBe(200)
  expect(readDb().receipts['asg-1041']?.arrived_at).toBeTruthy()
})
