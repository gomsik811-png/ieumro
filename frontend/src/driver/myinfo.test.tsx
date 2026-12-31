import { cleanup, fireEvent, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw/http'
import { setupServer } from 'msw/node'
import { afterAll, afterEach, beforeAll, expect, it } from 'vitest'
import { Route, Routes } from 'react-router'
import { nextDay, splitSchedules, type AvailabilityInput } from '@/features/availability'
import { readDb, writeDb } from '@/mocks/db'
import { handlers } from '@/mocks/handlers'
import { renderAs } from '@/mocks/testing'
import type { Availability } from '@/shared/api/types'
import { fromLocalInput, toLocalInput } from '@/shared/state/format'
import DriverRoutes from './routes'

const server = setupServer(...handlers)
beforeAll(() => server.listen())
afterEach(() => { cleanup(); server.resetHandlers() })
afterAll(() => server.close())

const AVAILABILITY = '*/api/driver/availability/'
const open = (username: string, path: string) =>
  renderAs(username, path, <Routes><Route path="/driver/*" element={<DriverRoutes />} /></Routes>)
const TOMORROW = toLocalInput(new Date(Date.now() + 24 * 3_600_000)).slice(0, 10)

/** 가입만 하고 차량과 운행 정보가 없는 기사. 화면의 첫 요청보다 먼저 모의 DB에 더한다. */
function addDriver(path: string) {
  open('new-driver', path)
  const db = readDb()
  db.members['new-driver'] = { username: 'new-driver', role: 'DRIVER', display_name: '새 기사', accepting_calls: true, driver_status: 'READY' }
  writeDb(db)
}
async function fillVehicle(plate = '99가9999') {
  await userEvent.type(await screen.findByLabelText('차량번호'), plate)
  await userEvent.click(screen.getByRole('radio', { name: '윙바디' }))
  await userEvent.click(screen.getByRole('radio', { name: '5톤' }))
}
async function fillNew() {
  fireEvent.change(await screen.findByLabelText('근무 시작'), { target: { value: `${TOMORROW}T09:00` } })
  fireEvent.change(screen.getByLabelText('근무 종료'), { target: { value: `${TOMORROW}T17:00` } })
  await userEvent.selectOptions(screen.getByLabelText('출발 거점'), 'YI')
  await userEvent.selectOptions(screen.getByLabelText('도착 거점'), 'HS')
  await userEvent.type(screen.getByLabelText('상차지까지 거리(km)'), '4')
  await userEvent.type(screen.getByLabelText('상차지까지 이동 시간(분)'), '10')
}
const save = () => userEvent.click(screen.getByRole('button', { name: '저장' }))

it('아래쪽 메뉴의 내 정보에서 이름, 차량, 운행 일정을 본다', async () => {
  open('d3', '/driver/calls')
  await userEvent.click(await screen.findByRole('link', { name: '내 정보' }))
  expect(await screen.findByRole('heading', { name: '내 정보' })).toBeTruthy()
  const vehicle = within(screen.getByRole('region', { name: '내 차량' }))
  expect(await vehicle.findByText('시연02가0002')).toBeTruthy()
  expect(vehicle.getByText('윙바디 · 3.5톤 · 일반 · 3,000kg · 20m³')).toBeTruthy()
  const schedules = within(screen.getByRole('region', { name: '운행 일정' }))
  expect(await schedules.findByText(/08:00~12:00$/)).toBeTruthy()
  expect(schedules.getByText('용인 → 화성 · 시연02가0002')).toBeTruthy()
})

it('운행 정보가 없으면 콜 목록에서 일정 등록으로 안내하고, 등록하면 안내가 사라진다', async () => {
  addDriver('/driver/calls')
  expect(await screen.findByRole('link', { name: '내 차량과 일정 확인' })).toHaveProperty('pathname', '/driver/me')
  expect(screen.getByText(/차량의 적재 부피와 적재함 내부 치수/)).toBeTruthy()
  await userEvent.click(await screen.findByRole('link', { name: '운행 일정 등록' }))
  await userEvent.click(await screen.findByRole('link', { name: '차량 등록' }))
  await fillVehicle()
  await save()
  expect(await screen.findByRole('heading', { name: '운행 일정 추가' })).toBeTruthy()
  await fillNew()
  await save()
  expect(await screen.findByText('운행 일정을 등록했습니다.')).toBeTruthy()
  expect(await within(await screen.findByRole('region', { name: '내 차량' })).findByText('99가9999')).toBeTruthy()
  await userEvent.click(screen.getByRole('link', { name: '콜 목록' }))
  expect(await screen.findByRole('heading', { name: '콜 목록' })).toBeTruthy()
  await waitFor(() => expect(screen.queryByText('운행 정보가 부족합니다')).toBeNull())
})

it('근무 종료가 시작보다 이르면 보내지 않는다', async () => {
  const sent: unknown[] = []
  server.use(http.post(AVAILABILITY, async ({ request }) => { sent.push(await request.json()); return HttpResponse.json({}, { status: 201 }) }))
  open('d3', '/driver/me/schedule/new')
  await fillNew()
  // 종료 칸의 최솟값 검사를 지나도록 같은 시각으로 맞춘다.
  fireEvent.change(screen.getByLabelText('근무 종료'), { target: { value: `${TOMORROW}T09:00` } })
  await save()
  expect(await screen.findByText('근무 종료 시각은 시작 시각보다 늦어야 합니다.')).toBeTruthy()
  expect(sent).toHaveLength(0)
})

it('차량이 없으면 차량부터 등록하고, 저장하면 일정 화면에서 그 차량을 고른다', async () => {
  addDriver('/driver/me/schedule/new')
  await userEvent.click(await screen.findByRole('link', { name: '차량 등록' }))
  await fillVehicle()
  await save()
  expect(await screen.findByRole('heading', { name: '운행 일정 추가' })).toBeTruthy()
  expect(screen.getByRole('option', { name: '99가9999 · 윙바디 · 5,000kg' })).toBeTruthy()
})

it('톤급을 고르면 적재 한도를 채우되, 직접 고친 값은 바꾸지 않는다', async () => {
  open('d3', '/driver/me/vehicles/new')
  await userEvent.click(await screen.findByRole('radio', { name: '1톤' }))
  const capacity = screen.getByLabelText<HTMLInputElement>('적재 한도(kg)')
  expect(capacity.value).toBe('1000')
  await userEvent.click(screen.getByRole('radio', { name: '5톤' }))
  expect(capacity.value).toBe('5000')
  await userEvent.clear(capacity)
  await userEvent.type(capacity, '4500')
  await userEvent.click(screen.getByRole('radio', { name: '3.5톤' }))
  expect(capacity.value).toBe('4500')
})

it('적재함 형태와 톤급을 고르지 않으면 차량을 등록하지 않는다', async () => {
  open('d3', '/driver/me/vehicles/new')
  await userEvent.type(await screen.findByLabelText('차량번호'), '99가9999')
  await userEvent.type(screen.getByLabelText('적재 한도(kg)'), '1000')
  await save()
  expect(screen.getByRole('heading', { name: '차량 등록' })).toBeTruthy()
  expect(readDb().vehicles.d3).toHaveLength(1)
})

it('이미 등록된 차량번호는 차량번호 칸 아래에 알리고 입력값을 유지한다', async () => {
  open('d1', '/driver/me/vehicles/new')
  await fillVehicle('시연02가0002')
  await save()
  expect(await screen.findByText('이미 등록된 차량번호입니다.')).toBeTruthy()
  expect(screen.getByLabelText<HTMLInputElement>('차량번호').value).toBe('시연02가0002')
  expect(screen.getByRole<HTMLInputElement>('radio', { name: '윙바디' }).checked).toBe(true)
})

it('차량을 수정하면 저장된 값으로 채워 열고, 지운 값은 비워서 저장한다', async () => {
  open('d3', '/driver/me')
  await userEvent.click(await screen.findByRole('link', { name: '시연02가0002 수정' }))
  expect(await screen.findByRole('heading', { name: '차량 수정' })).toBeTruthy()
  expect(screen.getByRole<HTMLInputElement>('radio', { name: '3.5톤' }).checked).toBe(true)
  expect(screen.getByLabelText<HTMLInputElement>('적재 부피(m³)').value).toBe('20')
  await userEvent.click(screen.getByRole('radio', { name: '카고' }))
  await userEvent.clear(screen.getByLabelText('적재 부피(m³)'))
  await save()
  const vehicle = within(await screen.findByRole('region', { name: '내 차량' }))
  expect(await vehicle.findByText('카고 · 3.5톤 · 일반 · 3,000kg · 적재 부피 미등록')).toBeTruthy()
})

it('확정된 배차에 쓰는 차량은 수정을 막고 이유와 입력값을 남긴다', async () => {
  server.use(http.patch('*/api/driver/vehicles/:id/', () =>
    HttpResponse.json({ code: 'VEHICLE_IN_USE', message: '확정된 배차에 쓰는 차량입니다.' }, { status: 409 })))
  open('d3', '/driver/me/vehicles/V-D3')
  await userEvent.click(await screen.findByRole('radio', { name: '카고' }))
  await save()
  expect((await screen.findByRole('alert')).textContent).toBe('확정된 배차에 쓰는 차량입니다.')
  expect(screen.getByRole<HTMLInputElement>('radio', { name: '카고' }).checked).toBe(true)
})

it('다른 기사도 쓰는 차량이면 차량번호 칸이 아니라 저장 버튼 위에 이유를 보인다', async () => {
  server.use(http.patch('*/api/driver/vehicles/:id/', () =>
    HttpResponse.json({ code: 'VEHICLE_MISMATCH', message: '다른 기사도 쓰는 차량이라 고칠 수 없습니다.' }, { status: 409 })))
  open('d3', '/driver/me/vehicles/V-D3')
  await userEvent.click(await screen.findByRole('radio', { name: '카고' }))
  await save()
  const alert = await screen.findByRole('alert')
  expect(alert.textContent).toBe('다른 기사도 쓰는 차량이라 고칠 수 없습니다.')
  expect(alert.closest('form')).toBeNull()
})

it('적재함 문은 너비와 높이를 함께 저장한다', async () => {
  open('d3', '/driver/me/vehicles/V-D3')
  await userEvent.type(await screen.findByLabelText('문 너비'), '1.8')
  expect(screen.getByLabelText<HTMLInputElement>('문 높이').required).toBe(true)
  await save()
  expect(readDb().vehicles.d3?.[0]?.door_width_m).toBeUndefined()
  await userEvent.type(screen.getByLabelText('문 높이'), '1.9')
  await save()
  await waitFor(() => expect(readDb().vehicles.d3?.[0]).toMatchObject({ door_width_m: '1.8', door_height_m: '1.9' }))
})

it('차량을 한 대 더 등록하고 새 차량으로 일정을 등록한다', async () => {
  open('d3', '/driver/me/vehicles/new')
  await fillVehicle()
  await save()
  await userEvent.click(await screen.findByRole('link', { name: '일정 추가' }))
  await userEvent.selectOptions(await screen.findByLabelText('차량'), '99가9999 · 윙바디 · 5,000kg')
  await fillNew()
  await save()
  expect(await (await schedule()).findByText('용인 → 화성 · 99가9999')).toBeTruthy()
  expect(readDb().vehicles.d3).toHaveLength(2)
})

it('차량 목록을 불러오지 못해도 일정은 수정할 수 있다', async () => {
  server.use(http.get('*/api/driver/vehicles/', () => HttpResponse.json({ code: 'SERVER_ERROR', message: '오류' }, { status: 500 })))
  open('d3', '/driver/me/schedule/av-d3')
  expect(await screen.findByLabelText('근무 종료')).toBeTruthy()
})

it('다음 날로 복사하면 같은 조건에 날짜만 옮긴 폼을 연다', async () => {
  const sent: AvailabilityInput[] = []
  server.use(http.post(AVAILABILITY, async ({ request }) => {
    const body = (await request.json()) as AvailabilityInput
    sent.push(body)
    return HttpResponse.json({ ...body, availability_id: 'av-copy' }, { status: 201 })
  }))
  open('d3', '/driver/me')
  await userEvent.click(await screen.findByRole('link', { name: '다음 날로 복사' }))
  expect(await screen.findByRole('heading', { name: '운행 일정 복사' })).toBeTruthy()
  expect(screen.getByLabelText<HTMLSelectElement>('차량').value).toBe('V-D3')
  expect(screen.getByLabelText<HTMLInputElement>('상차지까지 거리(km)').value).toBe('6')
  await save()
  await waitFor(() => expect(sent).toHaveLength(1))
  // 시연 일정은 내일 08:00~12:00이므로 복사본은 모레 같은 시각이다.
  const dayAfter = toLocalInput(new Date(Date.now() + 2 * 24 * 3_600_000)).slice(0, 10)
  expect(sent[0]).toMatchObject({
    available_from: `${dayAfter}T08:00:00+09:00`,
    available_to: `${dayAfter}T12:00:00+09:00`,
    vehicle_id: 'V-D3',
    origin_hub_id: 'YI',
    destination_hub_id: 'HS',
    approach_min: 15,
  })
})

const row = (id: string, from: string, to: string, plate = '12가3456'): Availability => ({
  availability_id: id,
  vehicle: { vehicle_id: `V-${plate}`, plate_no: plate, vehicle_type: 'DRY', capacity_kg: 1000 },
  origin_hub_id: 'YI',
  destination_hub_id: 'HS',
  available_from: from,
  available_to: to,
  deadhead_km: '3.000',
  approach_min: 10,
})

it('끝난 일정과 남은 일정을 나눈다', () => {
  const rows = [
    row('a', '2026-12-25T08:00:00+09:00', '2026-12-25T12:00:00+09:00'),
    row('b', '2026-12-23T08:00:00+09:00', '2026-12-23T12:00:00+09:00'),
    row('c', '2026-12-24T08:00:00+09:00', '2026-12-24T18:00:00+09:00', '34나5678'),
  ]
  const { upcoming, past } = splitSchedules(rows, new Date('2026-12-24T10:00:00+09:00'))
  expect(upcoming.map((item) => item.availability_id)).toEqual(['c', 'a'])
  expect(past.map((item) => item.availability_id)).toEqual(['b'])
})

it('지난 일정을 복사해도 지금보다 늦은 날로 옮긴다', () => {
  const now = new Date('2026-12-24T10:00:00+09:00')
  const old = nextDay(row('b', '2026-12-20T08:00:00+09:00', '2026-12-20T12:00:00+09:00'), now)
  expect(new Date(old.available_from).toISOString()).toBe('2026-12-24T23:00:00.000Z')
  const today = nextDay(row('c', '2026-12-24T08:00:00+09:00', '2026-12-24T18:00:00+09:00'), now)
  expect(new Date(today.available_to).toISOString()).toBe('2026-12-25T09:00:00.000Z')
  expect(old).not.toHaveProperty('availability_id')
})

const schedule = async () => within(await screen.findByRole('region', { name: '운행 일정' }))

it('일정을 수정하면 바꾼 값만 보내고 목록에 반영한다', async () => {
  const sent: unknown[] = []
  server.events.on('request:start', async ({ request }) => { if (request.method === 'PATCH') sent.push(await request.clone().json()) })
  open('d3', '/driver/me')
  await userEvent.click(await (await schedule()).findByRole('link', { name: /일정 수정$/ }))
  expect(await screen.findByRole('heading', { name: '운행 일정 수정' })).toBeTruthy()
  expect(screen.getByLabelText<HTMLSelectElement>('차량').disabled).toBe(true)
  const end = screen.getByLabelText<HTMLInputElement>('근무 종료')
  fireEvent.change(end, { target: { value: end.value.replace('12:00', '15:00') } })
  await save()
  expect(await screen.findByText('운행 일정을 수정했습니다.')).toBeTruthy()
  expect(await (await schedule()).findByText(/08:00~15:00$/)).toBeTruthy()
  expect(sent).toEqual([{ available_to: fromLocalInput(end.value) }])
  server.events.removeAllListeners()
})

it('바꾼 것이 없으면 보내지 않고 내 정보로 돌아간다', async () => {
  let sent = 0
  server.use(http.patch('*/api/driver/availability/:id/', () => { sent += 1; return HttpResponse.json({}) }))
  open('d3', '/driver/me/schedule/av-d3')
  await screen.findByLabelText('근무 종료')
  await save()
  expect(await screen.findByRole('heading', { name: '내 정보' })).toBeTruthy()
  expect(sent).toBe(0)
})

it('일정을 지우기 전에 한 번 더 묻고, 지우면 목록에서 뺀다', async () => {
  open('d3', '/driver/me')
  await userEvent.click(await (await schedule()).findByRole('button', { name: /일정 삭제$/ }))
  await userEvent.click(await screen.findByRole('button', { name: '닫기' }))
  expect(readDb().availability.d3).toHaveLength(1)
  await userEvent.click((await schedule()).getByRole('button', { name: /일정 삭제$/ }))
  await userEvent.click(await screen.findByRole('button', { name: '일정 삭제' }))
  expect(await screen.findByText('근무 시간을 등록해야 콜을 받을 수 있습니다.')).toBeTruthy()
  expect(readDb().availability.d3).toHaveLength(0)
})

it('확정된 배차가 있는 일정은 수정과 삭제를 막고 이유와 입력값을 남긴다', async () => {
  const busy = () => HttpResponse.json({ code: 'SCHEDULE_IN_USE', message: '확정된 배차가 있어 바꿀 수 없습니다.' }, { status: 409 })
  server.use(http.patch('*/api/driver/availability/:id/', busy), http.delete('*/api/driver/availability/:id/', busy))
  open('d3', '/driver/me/schedule/av-d3')
  const approach = await screen.findByLabelText<HTMLInputElement>('상차지까지 이동 시간(분)')
  await userEvent.clear(approach)
  await userEvent.type(approach, '20')
  await save()
  expect((await screen.findByRole('alert')).textContent).toBe('확정된 배차가 있어 바꿀 수 없습니다.')
  expect(approach.value).toBe('20')
  await userEvent.click(screen.getByRole('link', { name: '내 정보로' }))
  await userEvent.click(await (await schedule()).findByRole('button', { name: /일정 삭제$/ }))
  await userEvent.click(await screen.findByRole('button', { name: '일정 삭제' }))
  expect(await screen.findByText('확정된 배차가 있어 바꿀 수 없습니다.')).toBeTruthy()
  expect((await schedule()).getByText(/08:00~12:00$/)).toBeTruthy()
})

it('이미 지운 일정의 수정 주소를 열면 찾을 수 없다고 안내한다', async () => {
  open('d3', '/driver/me/schedule/gone')
  expect(await screen.findByText('운행 일정을 찾을 수 없습니다')).toBeTruthy()
})

it('이름과 연락처를 고치면 머리글에도 반영하고, 연락처를 비우면 지운다', async () => {
  open('d3', '/driver/me')
  const info = async () => within(await screen.findByRole('region', { name: '기본 정보' }))
  expect(await (await info()).findByText('미등록')).toBeTruthy()
  expect((await info()).getByText('승인됨')).toBeTruthy()
  await userEvent.click((await info()).getByRole('link', { name: '수정' }))
  await userEvent.clear(await screen.findByLabelText('이름'))
  await userEvent.type(screen.getByLabelText('이름'), '새이름')
  await userEvent.type(screen.getByLabelText('연락처 (선택)'), '010-0000-0000')
  await save()
  expect(await (await info()).findByText('010-0000-0000')).toBeTruthy()
  expect(within(screen.getByRole('banner')).getByText('새이름')).toBeTruthy()
  await userEvent.click((await info()).getByRole('link', { name: '수정' }))
  await userEvent.clear(await screen.findByLabelText('연락처 (선택)'))
  await save()
  expect(await (await info()).findByText('미등록')).toBeTruthy()
  expect(readDb().members.d3).toMatchObject({ display_name: '새이름', contact_phone: null })
})

it('승인을 기다리는 기사에게 콜을 받을 수 없다고 알린다', async () => {
  server.use(http.get('*/api/me/', () => HttpResponse.json({ username: 'd3', role: 'DRIVER', display_name: '기사 D3', approval_status: 'PENDING' })))
  open('d3', '/driver/me')
  expect(await screen.findByText('승인 대기')).toBeTruthy()
  expect(screen.getByText(/가입이 승인되면 콜을 받을 수 있습니다/)).toBeTruthy()
})

it('이름에 공백만 넣으면 보내지 않고 알린다', async () => {
  open('d3', '/driver/me/edit')
  await userEvent.clear(await screen.findByLabelText('이름'))
  await userEvent.type(screen.getByLabelText('이름'), '   ')
  await save()
  expect(await screen.findByText('이름을 입력해 주세요.')).toBeTruthy()
  expect(readDb().members.d3?.display_name).toBe('기사 D3')
})

it('선호 지역을 여러 곳 고르고, 모두 지울 수도 있다', async () => {
  open('d3', '/driver/me')
  const card = async () => within(await screen.findByRole('region', { name: '선호 지역' }))
  expect(await (await card()).findByText('화성')).toBeTruthy()
  await userEvent.click(screen.getByRole('link', { name: '선호 지역 수정' }))
  expect((await screen.findByRole<HTMLInputElement>('checkbox', { name: '화성' })).checked).toBe(true)
  await userEvent.click(screen.getByRole('checkbox', { name: '부산' }))
  await userEvent.click(screen.getByRole('checkbox', { name: '용인' }))
  await save()
  expect(await (await card()).findByText('용인, 화성, 부산')).toBeTruthy()

  await userEvent.click(screen.getByRole('link', { name: '선호 지역 수정' }))
  for (const name of ['용인', '화성', '부산']) await userEvent.click(await screen.findByRole('checkbox', { name }))
  await save()
  expect(await (await card()).findByText(/등록한 선호 지역이 없습니다/)).toBeTruthy()
})

it('선호 지역을 저장하지 못하면 이유를 알리고 고른 값을 남긴다', async () => {
  server.use(http.put('*/api/driver/preferred-regions/', () => HttpResponse.json({ code: 'SERVER_ERROR', message: '저장하지 못했습니다.' }, { status: 500 })))
  open('d3', '/driver/me/regions')
  await userEvent.click(await screen.findByRole('checkbox', { name: '부산' }))
  await save()
  expect((await screen.findByRole('alert')).textContent).toContain('저장하지 못했습니다.')
  expect(screen.getByRole<HTMLInputElement>('checkbox', { name: '부산' }).checked).toBe(true)
})
