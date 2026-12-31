import { act, cleanup, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw/http'
import { setupServer } from 'msw/node'
import { Route, Routes } from 'react-router'
import { afterAll, afterEach, beforeAll, beforeEach, expect, it, vi } from 'vitest'
import { HUBS } from '@/mocks/db'
import { handlers } from '@/mocks/handlers'
import { renderAs } from '@/mocks/testing'
import { geocode } from '@/shared/ui/kakaoMap'
import ShipperRoutes from './routes'

vi.mock('@/shared/ui/kakaoMap', async (original) => ({ ...(await original<object>()), geocode: vi.fn() }))
const spot = vi.mocked(geocode)
const server = setupServer(...handlers)
beforeAll(() => server.listen())
afterAll(() => server.close())

let sent: Record<string, string> = {}
const channel = new BroadcastChannel('ieumro-address')
beforeEach(() => {
  vi.stubEnv('VITE_JUSO_POPUP_KEY', 'juso-key')
  vi.stubEnv('VITE_KAKAO_MAP_KEY', 'map-key')
  vi.spyOn(window, 'open').mockReturnValue(window)
  vi.spyOn(HTMLFormElement.prototype, 'submit').mockImplementation(function (this: HTMLFormElement) {
    sent = Object.fromEntries([...this.querySelectorAll('input')].map(({ name, value }) => [name, value]))
  })
})
afterEach(() => { cleanup(); server.resetHandlers(); vi.unstubAllEnvs(); vi.restoreAllMocks() })
afterAll(() => channel.close())

const YONGIN = '경기도 용인시 처인구 원삼면 죽양대로 1700'
const HWASEONG = '경기도 화성시 팔탄면 푸른들판로 500'
const SPOTS: Record<string, { lat: string; lon: string }> = {
  [YONGIN]: { lat: '37.190000', lon: '127.320000' },
  [HWASEONG]: { lat: '37.150000', lon: '126.900000' },
  '제주특별자치도 제주시 문연로 6': { lat: '33.489000', lon: '126.498000' },
}
async function open() {
  spot.mockImplementation((address) => Promise.resolve(SPOTS[address] ?? null))
  renderAs('shipper', '/shipper/requests/new', <Routes><Route path="/shipper/*" element={<ShipperRoutes />} /></Routes>)
  await screen.findByLabelText('상차지')
}
/** 팝업에서 주소를 고르면 서버의 페이지가 보내는 메시지 */
async function pick(label: string, address: string, detail = '') {
  await userEvent.click(screen.getByRole('button', { name: `${label} 주소 찾기` }))
  const ticket = new URL(sent.returnUrl!).searchParams.get('ticket')
  await act(async () => { channel.postMessage({ ticket, address, detail }); await new Promise((done) => setTimeout(done, 30)) })
}

it('주소를 고르면 도로 거리를 보여 주고 주소와 좌표를 함께 등록한다', async () => {
  const bodies: Record<string, unknown>[] = []
  await open()
  server.use(http.post('*/api/requests/', async ({ request }) => {
    bodies.push(await request.json() as Record<string, unknown>)
    return HttpResponse.json({ code: 'INVALID_INPUT', message: '확인용' }, { status: 400 })
  }))
  await pick('상차지', YONGIN, '2층')
  expect(sent).toMatchObject({ confmKey: 'juso-key', resultType: '4' })
  expect(new URL(sent.returnUrl!).pathname).toBe('/api/address/chosen/')
  expect(await screen.findAllByText(`${YONGIN}, 2층`)).toHaveLength(1)
  await pick('하차지', HWASEONG)
  expect(await screen.findByText(/^도로 거리 .*km, 약 .*통행료 5,800원$/)).toBeTruthy()
  expect(screen.getByText(/가까운 거점\(용인 → 화성\)/)).toBeTruthy()
  // 기사에게 보이는 콜 카드에는 도로명 앞까지만 나온다.
  expect(screen.getByText('경기도 용인시 처인구 원삼면')).toBeTruthy()
  expect(screen.getByRole('checkbox')).toHaveProperty('disabled', true)

  await userEvent.type(screen.getByLabelText('중량(kg)'), '500')
  await userEvent.selectOptions(screen.getByLabelText('화물 종류'), 'AMBIENT_FOOD')
  await userEvent.type(screen.getByLabelText('운임(원)'), '90000')
  await userEvent.type(screen.getByLabelText('받는 사람'), '김인수')
  await userEvent.type(screen.getByLabelText('받는 사람 휴대폰'), '01012345678')
  await userEvent.click(screen.getByRole('button', { name: '콜 목록에 올리기' }))
  await waitFor(() => expect(bodies).toHaveLength(1))
  expect(bodies[0]).toMatchObject({
    origin_address: `${YONGIN}, 2층`, origin_lat: '37.190000', origin_lon: '127.320000', destination_address: HWASEONG,
  })
  expect(bodies[0]).not.toHaveProperty('origin_hub_id')
}, 15_000)

it('운행하는 기사가 없는 곳이면 이유를 알리고 등록을 막는다', async () => {
  await open()
  await pick('상차지', '제주특별자치도 제주시 문연로 6')
  await userEvent.selectOptions(screen.getByLabelText('하차지'), 'HS')
  expect(await screen.findByText(/상차지 근처에는 아직 운행하는 기사가 없습니다/)).toBeTruthy()
  expect(screen.getByRole('button', { name: '콜 목록에 올리기' })).toHaveProperty('disabled', true)
  await userEvent.click(screen.getByRole('button', { name: '거점에서 고르기' }))
  expect(screen.getByRole('button', { name: '콜 목록에 올리기' })).toHaveProperty('disabled', false)
})

it('다른 화면이 연 팝업의 답은 넣지 않고, 위치를 모르는 주소는 이유를 알린다', async () => {
  await open()
  await act(async () => { channel.postMessage({ ticket: 'other', address: YONGIN, detail: '' }); await new Promise((done) => setTimeout(done, 30)) })
  expect(screen.queryByText(YONGIN)).toBeNull()
  await pick('상차지', '없는 주소')
  expect(await screen.findByText(/위치를 찾지 못했습니다/)).toBeTruthy()
  expect(screen.getByLabelText('상차지')).toBeTruthy()
})

it('팝업이 막히면 알려 주고, 키가 없는 서버에서는 거점만 고른다', async () => {
  await open()
  vi.mocked(window.open).mockReturnValue(null)
  await userEvent.click(screen.getByRole('button', { name: '상차지 주소 찾기' }))
  expect(await screen.findByText(/팝업을 허용해 주세요/)).toBeTruthy()
  cleanup()
  vi.stubEnv('VITE_JUSO_POPUP_KEY', '')
  await open()
  expect(screen.queryByRole('button', { name: /주소 찾기/ })).toBeNull()
})

it('거점을 골라도 등록하기 전에 거리를 보여 준다', async () => {
  await open()
  await userEvent.selectOptions(screen.getByLabelText('상차지'), 'YI')
  await userEvent.selectOptions(screen.getByLabelText('하차지'), 'HS')
  expect(await screen.findByText(/도로 거리 55km/)).toBeTruthy()
  const card = within(screen.getByRole('heading', { name: '기사에게 이렇게 보입니다' }).parentElement!)
  expect(card.getByText('55km')).toBeTruthy()
  await userEvent.selectOptions(screen.getByLabelText('하차지'), 'BS')
  await waitFor(() => expect(card.queryByText('55km')).toBeNull())
  expect(await screen.findByText(/^도로 거리 \d/)).toBeTruthy()
  expect(card.queryByText('거리 미정')).toBeNull()
})

it('위치가 없는 거점은 고를 수 없다', async () => {
  server.use(http.get('*/api/hubs/', () => HttpResponse.json([
    ...HUBS, { hub_id: 'SE', area: '서울', name: '서울 가상 거점', address: '서울', lat: null, lon: null },
  ])))
  await open()
  expect(screen.queryByRole('option', { name: /서울/ })).toBeNull()
  expect(screen.getAllByRole('option', { name: /부산/ }).length).toBeGreaterThan(0)
})
