import { http, HttpResponse } from 'msw/http'
import type { components } from '@/shared/api/schema'
import type { Assignment, Availability, Call, Contract, FareItem, FareItemCreate, FareItemDecide, LocationInput, Me, MyVehicle, Order, Payment, PlacesInput, PaymentCreate, RequestCreate, Role, Settlement, ShipperRequest, Signup, Tracking, VehicleInput } from '@/shared/api/types'
import { addMinutes, CATEGORIES, HUBS, LANES, order, readDb, REGIONS, VEHICLE_CODES, writeDb, type Db, type StoredAssignment } from './db'
import { routeOf, withPlaces } from './places'
import { orderOf, receiptHandlers, receiptOf } from './receipt'

type Reason = components['schemas']['Reason']

const reject = (status: number, code: string, message: string, more: object = {}) =>
  HttpResponse.json({ code, message, ...more }, { status })
const NOT_FOUND = () => reject(404, 'REQUEST_NOT_FOUND', '요청을 찾을 수 없습니다.')

const find = (db: Db, id: unknown) => db.requests.find((item) => item.request_id === id)

function withAssignment(db: Db, item: Omit<ShipperRequest, 'assignment'>): ShipperRequest {
  const found = db.assignments.find(({ request_id }) => request_id === item.request_id)
  return {
    ...item,
    assignment: found
      ? { assignment_id: found.assignment_id, contract_status: found.contract_status, signed_roles: found.signed_roles, expected_unload_at: found.expected_unload_at, receipt: receiptOf(db, found) }
      : null,
    settlement: found && item.status === 'COMPLETED' ? leftToSettle(db, found) : null,
  }
}

function leftToSettle(db: Db, item: StoredAssignment): ShipperRequest['settlement'] {
  const { items, payments } = billOf(db, item)
  return {
    status: payments.some(({ status }) => status === 'APPROVED') ? 'COMPLETED' : 'PENDING',
    pending_fare_item_count: items.filter(({ status }) => status === 'PENDING').length,
    last_payment_status: payments.at(-1)?.status ?? null,
  }
}

function assignmentOf(db: Db, stored: StoredAssignment): Assignment {
  const { driver: _driver, terms: _terms, ...item } = stored
  const request = orderOf(find(db, item.request_id)!)
  return { ...item, status: request.status, request, receipt: receiptOf(db, stored) }
}

/** 모의 자료의 경로는 두 거점을 이은 선이다. 실제 도로 경로는 서버에만 있다. */
function trackingOf(db: Db, item: StoredAssignment): Tracking {
  const { status, origin, destination } = find(db, item.request_id)!
  const path = [origin, destination].map(({ lat, lon }) => [Number(lat), Number(lon)])
  return { status, path, position: status === 'IN_TRANSIT' ? (db.positions[item.assignment_id] ?? null) : null, sharing: item.driver in db.consents, loading_gap_km: null }
}

const consentOf = (db: Db, me: Me) => HttpResponse.json({ version: 'LOC-v2', agreed_at: db.consents[me.username] ?? null })

function contractOf(item: StoredAssignment): Contract {
  return {
    contract_id: `${item.assignment_id}:c1`,
    version: 1,
    status: item.contract_status,
    contract_fare_krw: Number(item.terms.fare_krw),
    content_sha256: 'a'.repeat(64),
    payment_due_on: null,
    created_at: item.assigned_at,
    signed_roles: item.signed_roles,
    signatures: item.signed_roles.map((role) => ({ role, signed_at: item.assigned_at })),
    terms: item.terms,
  }
}

const billOf = (db: Db, item: StoredAssignment) => ((db.settlements ??= {})[item.assignment_id] ??= { items: [], payments: [] })
const FEE_RATE = 0.05

function settlementOf(db: Db, me: Me, item: StoredAssignment): Settlement {
  const { items, payments } = billOf(db, item)
  const paid = payments.find(({ status }) => status === 'APPROVED')
  const fare = Number(item.terms.fare_krw)
  const extra = items.filter(({ status }) => status === 'APPROVED').reduce((sum, { amount_krw }) => sum + amount_krw, 0)
  const fee_krw = Math.round((fare + extra) * FEE_RATE)
  const done = find(db, item.request_id)?.status === 'COMPLETED'
  return {
    status: done ? (paid ? 'COMPLETED' : 'PENDING') : null,
    contract_fare_krw: fare,
    approved_extra_krw: extra,
    settlement_krw: fare + extra,
    settled_at: paid?.responded_at ?? null,
    fare_items: items,
    shipper: me.role === 'SHIPPER' ? { fee_rate: FEE_RATE, fee_krw, total_krw: fare + extra + fee_krw, payments } : null,
  }
}

/** 정산을 마쳤거나 결제 결과를 기다리는 동안에는 비용을 바꿀 수 없다. */
function costLocked(db: Db, item: StoredAssignment) {
  const { payments } = billOf(db, item)
  if (payments.some(({ status }) => status === 'APPROVED')) return reject(409, 'SETTLED', '정산을 마친 배차입니다.')
  if (payments.some(({ status }) => status === 'REQUESTED'))
    return reject(409, 'PAYMENT_IN_PROGRESS', '화주가 결제하고 있어 비용을 바꿀 수 없습니다.')
  return null
}

/** 기사마다 정해 둔 결과: d1은 1톤 차라 적재 한도를 넘고, d3는 받을 수 있다. */
function callFor(me: Me, busy: boolean, item: Order, shifts = 1): Call {
  const reasons: Reason[] = [
    ...(me.accepting_calls ? [] : [{ code: 'OFF_DUTY', message: '콜 받기가 꺼져 있습니다.' }]),
    ...(item.category_code === 'CHILLED_FOOD' && item.required_type !== 'COLD'
      ? [{ code: 'TYPE', message: '차종이 맞지 않습니다.' }] : []),
    ...(shifts > 0 ? [] : [{ code: 'MISSING_DATA', message: '운행 정보가 부족합니다.' }]),
    ...(me.username === 'd1' ? [{ code: 'CAPACITY', message: '적재 한도를 넘습니다.' }] : []),
    ...(busy ? [{ code: 'OVERLAP', message: '다른 운행과 시간이 겹칩니다.' }] : []),
  ]
  const expected_unload_at = addMinutes(item.pickup_at, item.total_min)
  return {
    ...item,
    can_accept: reasons.length === 0,
    reasons,
    fit: {
      depart_at: addMinutes(item.pickup_at, -15),
      expected_unload_at,
      work_ends_at: addMinutes(expected_unload_at, 60),
      remaining_min: 60,
      deadhead_km: 6,
      capacity_kg: me.username === 'd1' ? 1000 : 3000,
    },
  }
}

/** 내 차량 등록과 수정의 입력 검사. 차량번호는 모든 기사를 통틀어 하나다. */
function rejectVehicle(db: Db, input: VehicleInput, id?: string) {
  const listed = (list: { code: string }[], code: string | null) => list.some((item) => item.code === code)
  const fields = {
    ...(!listed(VEHICLE_CODES.body_types, input.body_type) && { body_type: ['목록에 없는 적재함 형태입니다.'] }),
    ...(!listed(VEHICLE_CODES.tonnage_classes, input.tonnage_class) && { tonnage_class: ['목록에 없는 톤급입니다.'] }),
  }
  if (Object.keys(fields).length) return reject(400, 'INVALID_INPUT', '입력값을 확인해 주세요.', { fields })
  const taken = Object.values(db.vehicles).flat().some((item) => item.plate_no === input.plate_no && item.vehicle_id !== id)
  return taken ? reject(409, 'VEHICLE_MISMATCH', '이미 등록된 차량번호입니다.') : null
}

/** 로그인한 회원을 확인하고, 처리한 뒤 바뀐 자료를 저장한다. */
function as(role: Role | null, handle: (context: { db: Db; me: Me; id: string; body: unknown; query: URLSearchParams }) => Response) {
  return async ({ request, params }: { request: Request; params: Record<string, unknown> }) => {
    // 본문을 다 받은 뒤에 읽고 쓴다. 그 사이에 기다리면 다른 탭이 바꾼 자료를 옛값으로 덮는다.
    const text = await request.text()
    const db = readDb()
    const me = db.members[request.headers.get('Authorization')?.replace('Bearer ', '') ?? '']
    if (!me) return reject(401, 'TOKEN_NOT_VALID', '로그인이 만료되었습니다. 다시 로그인해 주세요.')
    if (role && me.role !== role) return reject(403, 'PERMISSION_DENIED', '사용할 수 없는 기능입니다.')
    const response = handle({ db, me, id: String(params.id ?? ''), body: text ? JSON.parse(text) : null, query: new URL(request.url).searchParams })
    if (request.method !== 'GET') writeDb(db)
    return response
  }
}

/** 서버처럼 끝나지 않은 배차와 시간이 겹치는 일정은 바꾸거나 지울 수 없다. */
const inUse = (db: Db, me: Me, row: Availability) =>
  db.assignments.some((item) =>
    item.driver === me.username &&
    item.plate_no === row.vehicle.plate_no &&
    find(db, item.request_id)?.status !== 'COMPLETED' &&
    Date.parse(item.depart_at) < Date.parse(row.available_to) &&
    Date.parse(item.expected_unload_at) > Date.parse(row.available_from))
const SCHEDULE_IN_USE = () =>
  reject(409, 'SCHEDULE_IN_USE', '확정된 배차가 있어 바꿀 수 없습니다. 운송을 마친 뒤 다시 시도해 주세요.')

const regionsOf = (db: Db, me: Me) => REGIONS.filter(({ code }) => db.regions?.[me.username]?.includes(code))

const mine = (db: Db, me: Me) => (me.role === 'DRIVER' ? db.assignments.filter((item) => item.driver === me.username) : db.assignments)
const NEXT: Record<string, string> = { ASSIGNED: 'LOADED', LOADED: 'IN_TRANSIT', IN_TRANSIT: 'COMPLETED' }

/** 1단계에서 화면이 부르는 API만 흉내 낸다. 주소, HTTP 상태, code는 서버와 같다. */
export const handlers = [
  http.post('*/api/auth/login/', async ({ request }) => {
    const { username } = (await request.json()) as { username: string }
    return readDb().members[username]
      ? HttpResponse.json({ access: username, refresh: username })
      : reject(401, 'NO_ACTIVE_ACCOUNT', '아이디나 비밀번호가 맞지 않습니다.')
  }),
  http.post('*/api/auth/signup/', async ({ request }) => {
    const input = (await request.json()) as Signup
    const db = readDb()
    if (db.members[input.username]) return reject(409, 'USERNAME_TAKEN', '이미 사용 중인 아이디입니다.')
    // 서버의 비밀번호 검사 중 길이와 숫자만 흉내 낸다.
    const password = [
      ...(input.password.length < 8 ? ['이 비밀번호는 너무 짧습니다. 최소 8자 이상이어야 합니다.'] : []),
      ...(/^\d+$/.test(input.password) ? ['비밀번호가 전부 숫자로 되어 있습니다.'] : []),
    ]
    if (password.length) return reject(400, 'INVALID_INPUT', '입력값을 확인해 주세요.', { fields: { password } })
    const { username, role, display_name } = input
    const me: Me = role === 'DRIVER'
      ? { username, role, display_name, contact_phone: input.phone ?? null, approval_status: 'APPROVED', accepting_calls: false, driver_status: 'OFF' }
      : { username, role, display_name }
    db.members[username] = me
    writeDb(db)
    return HttpResponse.json(me, { status: 201 })
  }),
  http.get('*/api/auth/username-check/', ({ request }) => {
    const username = new URL(request.url).searchParams.get('username') ?? ''
    if (!/^[\w.@+-]{1,150}$/.test(username))
      return reject(400, 'INVALID_INPUT', '입력값을 확인해 주세요.', { fields: { username: ['영문, 숫자, @ . + - _ 만 쓸 수 있습니다.'] } })
    return readDb().members[username]
      ? HttpResponse.json({ available: false, code: 'USERNAME_TAKEN', message: '이미 사용 중인 아이디입니다.' })
      : HttpResponse.json({ available: true })
  }),
  http.post('*/api/auth/refresh/', () => reject(401, 'TOKEN_NOT_VALID', '로그인이 만료되었습니다. 다시 로그인해 주세요.')),
  http.post('*/api/auth/logout/', () => new HttpResponse(null, { status: 204 })),
  http.get('*/api/me/', as(null, ({ me }) => HttpResponse.json(me))),
  http.patch('*/api/driver/me/', as('DRIVER', ({ me, body }) => HttpResponse.json(Object.assign(me, body)))),
  http.get('*/api/driver/availability/', as('DRIVER', ({ db, me }) => HttpResponse.json(db.availability[me.username] ?? []))),
  http.post('*/api/driver/availability/', as('DRIVER', ({ db, me, body }) => {
    const { vehicle_id, ...input } = body as Omit<Availability, 'availability_id' | 'vehicle'> & { vehicle_id: string }
    if (Date.parse(input.available_from) >= Date.parse(input.available_to))
      return reject(400, 'INVALID_INPUT', '입력값을 확인해 주세요.', { fields: { available_to: ['근무 시작보다 늦어야 합니다.'] } })
    const hubs = new Set([input.origin_hub_id, input.destination_hub_id])
    if (hubs.size < 2 || ![...hubs].every((id) => HUBS.some((hub) => hub.hub_id === id)))
      return reject(400, 'INVALID_HUB', '상차지와 하차지를 확인해 주세요.')
    const vehicle = db.vehicles[me.username]?.find((item) => item.vehicle_id === vehicle_id)
    if (!vehicle) return reject(400, 'INVALID_INPUT', '입력값을 확인해 주세요.', { fields: { vehicle_id: ['등록한 내 차량을 골라 주세요.'] } })
    const mine = (db.availability[me.username] ??= [])
    const created: Availability = { ...input, vehicle, availability_id: `av-${Date.now()}` }
    mine.push(created)
    return HttpResponse.json(created, { status: 201 })
  })),
  http.patch('*/api/driver/availability/:id/', as('DRIVER', ({ db, me, id, body }) => {
    const row = db.availability[me.username]?.find((item) => item.availability_id === id)
    if (!row) return reject(404, 'SCHEDULE_NOT_FOUND', '운행 일정을 찾을 수 없습니다.')
    if (inUse(db, me, row)) return SCHEDULE_IN_USE()
    const next = { ...row, ...(body as Partial<Availability>) }
    if (Date.parse(next.available_from) >= Date.parse(next.available_to))
      return reject(400, 'INVALID_INPUT', '입력값을 확인해 주세요.', { fields: { available_to: ['근무 시작보다 늦어야 합니다.'] } })
    if (next.origin_hub_id === next.destination_hub_id) return reject(400, 'INVALID_HUB', '상차지와 하차지를 확인해 주세요.')
    return HttpResponse.json(Object.assign(row, next))
  })),
  http.delete('*/api/driver/availability/:id/', as('DRIVER', ({ db, me, id }) => {
    const rows = db.availability[me.username] ?? []
    const row = rows.find((item) => item.availability_id === id)
    if (row && inUse(db, me, row)) return SCHEDULE_IN_USE()
    db.availability[me.username] = rows.filter((item) => item !== row)
    return new HttpResponse(null, { status: 204 })
  })),
  http.get('*/api/vehicle-codes/', as(null, () => HttpResponse.json(VEHICLE_CODES))),
  http.get('*/api/driver/vehicles/', as('DRIVER', ({ db, me }) => HttpResponse.json(db.vehicles[me.username] ?? []))),
  http.post('*/api/driver/vehicles/', as('DRIVER', ({ db, me, body }) => {
    const input = body as VehicleInput
    const rejected = rejectVehicle(db, input)
    if (rejected) return rejected
    const created = { ...input, vehicle_id: `V-${Date.now()}` }
    ;(db.vehicles[me.username] ??= []).push(created)
    return HttpResponse.json(created, { status: 201 })
  })),
  http.patch('*/api/driver/vehicles/:id/', as('DRIVER', ({ db, me, id, body }) => {
    const vehicle = db.vehicles[me.username]?.find((item) => item.vehicle_id === id)
    if (!vehicle) return reject(404, 'VEHICLE_NOT_FOUND', '차량을 찾을 수 없습니다.')
    if (db.assignments.some((item) => item.plate_no === vehicle.plate_no && find(db, item.request_id)?.status !== 'COMPLETED'))
      return reject(409, 'VEHICLE_IN_USE', '확정된 배차에 쓰는 차량이라 고칠 수 없습니다. 운송을 마친 뒤 다시 시도해 주세요.')
    const input = body as VehicleInput
    const rejected = rejectVehicle(db, input, id)
    if (rejected) return rejected
    Object.assign(vehicle, input)
    // 일정은 같은 차량을 가리키므로 함께 바뀐다.
    for (const row of db.availability[me.username] ?? []) if (row.vehicle.vehicle_id === id) row.vehicle = vehicle
    return HttpResponse.json(vehicle)
  })),
  http.get('*/api/regions/', as(null, () => HttpResponse.json(REGIONS))),
  http.get('*/api/driver/preferred-regions/', as('DRIVER', ({ db, me }) => HttpResponse.json(regionsOf(db, me)))),
  http.put('*/api/driver/preferred-regions/', as('DRIVER', ({ db, me, body }) => {
    const { region_codes } = body as { region_codes: string[] }
    if (region_codes.some((code) => !REGIONS.some((region) => region.code === code)))
      return reject(400, 'INVALID_INPUT', '입력값을 확인해 주세요.', { fields: { region_codes: ['목록에 없는 지역입니다.'] } })
    ;(db.regions ??= {})[me.username] = region_codes
    return HttpResponse.json(regionsOf(db, me))
  })),
  http.get('*/api/hubs/', as(null, () => HttpResponse.json(HUBS))),
  http.get('*/api/cargo-categories/', as(null, () => HttpResponse.json(CATEGORIES))),
  http.put('*/api/requests/:id/waiting/', as('SHIPPER', ({ db, id, body }) => {
    const request = find(db, id)
    if (!request) return NOT_FOUND()
    request.waiting = (body as { waiting: boolean }).waiting
    return HttpResponse.json(withAssignment(db, request))
  })),
  http.post('*/api/routes/preview/', as('SHIPPER', ({ body }) => HttpResponse.json(routeOf(body as PlacesInput)))),
  http.get('*/api/hubs/path/', as(null, ({ query }) => {
    const ends = ['origin_hub_id', 'destination_hub_id'].map((name) => HUBS.find((hub) => hub.hub_id === query.get(name)))
    return HttpResponse.json({ path: ends.every((hub) => hub) ? ends.map((hub) => [Number(hub!.lat), Number(hub!.lon)]) : [] })
  })),

  http.get('*/api/assignments/:id/settlement/', as(null, ({ db, me, id }) => {
    const item = mine(db, me).find(({ assignment_id }) => assignment_id === id)
    return item ? HttpResponse.json(settlementOf(db, me, item)) : reject(404, 'ASSIGNMENT_NOT_FOUND', '배차를 찾을 수 없습니다.')
  })),
  http.post('*/api/assignments/:id/fare-items/', as('DRIVER', ({ db, me, id, body }) => {
    const item = mine(db, me).find(({ assignment_id }) => assignment_id === id)
    if (!item) return reject(404, 'ASSIGNMENT_NOT_FOUND', '배차를 찾을 수 없습니다.')
    const { submission_id = String(Date.now()), ...input } = body as FareItemCreate
    const { items } = billOf(db, item)
    const fare_item_id = `fare-${submission_id}`
    const first = items.find((cost) => cost.fare_item_id === fare_item_id)
    if (first) return HttpResponse.json(first)
    if (item.contract_status !== 'SIGNED')
      return reject(409, 'CONTRACT_NOT_SIGNED', '화주와 기사가 모두 서명한 뒤 추가 비용을 올릴 수 있습니다.')
    const locked = costLocked(db, item)
    if (locked) return locked
    const created: FareItem = { ...input, fare_item_id, status: 'PENDING', reject_reason: null }
    items.push(created)
    return HttpResponse.json(created, { status: 201 })
  })),
  http.post('*/api/fare-items/:id/decide/', as('SHIPPER', ({ db, id, body }) => {
    const item = db.assignments.find((assignment) => billOf(db, assignment).items.some((cost) => cost.fare_item_id === id))
    const cost = item && billOf(db, item).items.find(({ fare_item_id }) => fare_item_id === id)
    if (!item || !cost) return reject(404, 'FARE_ITEM_NOT_FOUND', '추가 비용을 찾을 수 없습니다.')
    const { status, reject_reason = null } = body as FareItemDecide
    if (cost.status === status) return HttpResponse.json(cost)
    if (cost.status !== 'PENDING') return reject(409, 'ALREADY_DECIDED', '이미 처리한 비용입니다.')
    const locked = costLocked(db, item)
    if (locked) return locked
    return HttpResponse.json(Object.assign(cost, { status, reject_reason }))
  })),
  http.post('*/api/assignments/:id/payments/', as('SHIPPER', ({ db, me, id, body }) => {
    const item = mine(db, me).find(({ assignment_id }) => assignment_id === id)
    if (!item) return reject(404, 'ASSIGNMENT_NOT_FOUND', '배차를 찾을 수 없습니다.')
    const { payment_key, total_krw, card } = body as PaymentCreate
    const { status, fare_items, shipper } = settlementOf(db, me, item)
    if (status === null) return reject(409, 'NOT_COMPLETED', '하차를 완료한 뒤 결제할 수 있습니다.')
    const payments = billOf(db, item).payments
    const answer = (payment: Payment, approved: boolean) =>
      Object.assign(payment, {
        status: approved ? 'APPROVED' : 'DECLINED',
        mock_transaction_id: `MOCK-${payment.payment_id}`,
        failure_reason: approved ? null : '카드사에서 승인을 거절했습니다.',
        responded_at: new Date().toISOString(),
      })
    const first = payments.find((payment) => payment.payment_key === payment_key)
    if (first) return HttpResponse.json(first.status === 'REQUESTED' ? answer(first, true) : first)
    if (status === 'COMPLETED') return reject(409, 'SETTLED', '이미 결제와 정산을 마쳤습니다.')
    if (payments.some((payment) => payment.status === 'REQUESTED'))
      return reject(409, 'PAYMENT_IN_PROGRESS', '앞선 결제의 결과를 확인하고 있습니다.')
    if (fare_items.some((cost) => cost.status === 'PENDING'))
      return reject(409, 'FARE_ITEM_PENDING', '승인 대기 중인 추가 비용을 먼저 처리하세요.')
    if (shipper!.total_krw !== total_krw) return reject(409, 'AMOUNT_CHANGED', '금액이 바뀌었습니다. 다시 확인해 주세요.')
    const created: Payment = {
      payment_id: `pay-${payments.length + 1}`, payment_key, card, total_krw, status: 'REQUESTED',
      mock_transaction_id: null, failure_reason: null, requested_at: new Date().toISOString(), responded_at: null,
    }
    payments.push(created)
    if (card === 'NO_RESPONSE') return HttpResponse.json(created, { status: 202 })
    return HttpResponse.json(answer(created, card === 'APPROVE'), { status: 201 })
  })),

  http.get('*/api/requests/', as('SHIPPER', ({ db }) => HttpResponse.json(db.requests.map((item) => withAssignment(db, item))))),
  http.post('*/api/requests/', as('SHIPPER', ({ db, body }) => {
    const route = routeOf(body as RequestCreate)
    const input = { ...(body as RequestCreate), origin_hub_id: route.origin_hub?.hub_id, destination_hub_id: route.destination_hub?.hub_id }
    const { submission_id = '' } = input
    const first = find(db, db.submissions[submission_id])
    if (first) return HttpResponse.json(withAssignment(db, first))
    const lane = `${input.origin_hub_id}-${input.destination_hub_id}`
    if (route.problem) return reject(400, 'PLACE_NOT_SERVED', route.problem)
    if (!LANES[lane]) return reject(400, 'LANE_NOT_SUPPORTED', '아직 거리와 주행 시간이 등록되지 않은 구간입니다.')
    const id = String(2001 + db.requests.length - 3)
    if (input.category_code && !CATEGORIES.some((category) => category.code === input.category_code))
      return reject(400, 'INVALID_INPUT', '입력값을 확인해 주세요.', { fields: { category_code: ['목록에 없는 화물 종류입니다.'] } })
    if (input.category_code === 'CHILLED_FOOD' && input.required_type !== 'COLD')
      return reject(400, 'INVALID_INPUT', '입력값을 확인해 주세요.', { fields: { required_type: ['냉장 식품은 냉장 차량을 선택해 주세요.'] } })
    const { required_type, weight_kg, fare_krw, dispatch_mode, cargo_category, load_min, unload_min, allow_consolidation, latest_at } = input
    const category_code = input.category_code ?? null
    const created = order(id, lane, input.preferred_at, { required_type, weight_kg, fare_krw, dispatch_mode, cargo_category, category_code, load_min, unload_min, allow_consolidation, latest_at, receiver_name: input.receiver_name ?? null, receiver_phone: input.receiver_phone ?? null })
    withPlaces(created, input, route)
    db.requests.unshift(created)
    db.submissions[submission_id] = id
    return HttpResponse.json(withAssignment(db, created), { status: 201 })
  })),
  http.get('*/api/requests/:id/', as('SHIPPER', ({ db, id }) => {
    const item = find(db, id)
    return item ? HttpResponse.json(withAssignment(db, item)) : NOT_FOUND()
  })),
  http.post('*/api/requests/:id/cancel/', as('SHIPPER', ({ db, id }) => {
    const item = find(db, id)
    if (!item) return NOT_FOUND()
    if (!['OPEN', 'OFFERING', 'ON_HOLD', 'CANCELLED'].includes(item.status))
      return reject(409, 'REQUEST_LOCKED', '배차가 확정된 요청은 취소할 수 없습니다.')
    item.status = 'CANCELLED'
    return HttpResponse.json(withAssignment(db, item))
  })),

  http.get('*/api/calls/', as('DRIVER', ({ db, me }) => {
    const open = db.requests.filter((item) => item.status === 'OPEN' && item.dispatch_mode === 'DIRECT')
    const shifts = db.availability[me.username]?.length ?? 0
    return HttpResponse.json(open.map((item) => callFor(me, mine(db, me).length > 0, orderOf(item), shifts)))
  })),
  http.post('*/api/calls/:id/accept/', as('DRIVER', ({ db, me, id }) => {
    const item = find(db, id)
    if (!item) return NOT_FOUND()
    const taken = db.assignments.find((assignment) => assignment.request_id === id)
    if (taken?.driver === me.username) return HttpResponse.json(assignmentOf(db, taken))
    if (taken) return reject(409, 'TAKEN', '다른 기사에게 배차되었습니다.')
    if (item.status !== 'OPEN') return reject(409, 'STALE_REQUEST', '지금은 수락할 수 없는 요청입니다.')
    const call = callFor(me, mine(db, me).length > 0, item, db.availability[me.username]?.length ?? 0)
    if (!call.can_accept)
      return reject(422, 'NOT_ELIGIBLE', '조건이 맞지 않아 이 콜을 받을 수 없습니다.', { reasons: call.reasons })
    item.status = 'ASSIGNED'
    const plate_no = '시연02가0002'
    const created: StoredAssignment = {
      assignment_id: `asg-${id}`,
      trip_id: `trip-${id}`,
      request_id: id,
      contract_status: 'PENDING_SIGN',
      signed_roles: [],
      driver: me.username,
      driver_name: me.display_name,
      plate_no,
      assigned_at: new Date().toISOString(),
      completed_at: null,
      loaded_at: null,
      in_transit_at: null,
      proofs: [],
      is_next: true,
      depart_at: call.fit!.depart_at!,
      expected_unload_at: call.fit!.expected_unload_at,
      terms: {
        request_id: id,
        request_revision: item.revision,
        shipper: { name: '시연 화주', phone: null, contact_name: null },
        loading_requester: { name: '시연 화주', phone: null },
        driver: { name: me.display_name, phone: null },
        vehicle: { plate_no, vehicle_type: item.required_type as MyVehicle['vehicle_type'], body_type: '윙바디', tonnage_class: '3.5톤', capacity_kg: 3000 },
        cargo: [{
          category: item.cargo_category, category_name: CATEGORIES.find(({ code }) => code === item.category_code)?.name ?? null,
          quantity: null, weight_kg: item.weight_kg, volume_m3: null, length_m: null, width_m: null, height_m: null,
        }],
        origin: item.origin,
        destination: item.destination,
        pickup_at: item.pickup_at,
        pickup_latest_at: item.latest_at,
        expected_dropoff_at: call.fit!.expected_unload_at,
        delivery_deadline_at: item.delivery_deadline_at,
        allow_consolidation: item.allow_consolidation,
        fare_krw: item.fare_krw,
        extra_cost_rule: '화주가 승인한 추가 비용만 정산액에 더한다.',
      },
    }
    db.assignments.push(created)
    return HttpResponse.json(assignmentOf(db, created), { status: 201 })
  })),

  http.get('*/api/assignments/', as(null, ({ db, me }) => HttpResponse.json(mine(db, me).map((item) => assignmentOf(db, item))))),
  ...(['', 'contract/'] as const).map((path) =>
    http.get(`*/api/assignments/:id/${path}`, as(null, ({ db, me, id }) => {
      const item = mine(db, me).find(({ assignment_id }) => assignment_id === id)
      if (!item) return reject(404, 'ASSIGNMENT_NOT_FOUND', '배차를 찾을 수 없습니다.')
      return HttpResponse.json(path ? contractOf(item) : assignmentOf(db, item))
    })),
  ),
  http.get('*/api/driver/location-consent/', as('DRIVER', ({ db, me }) => consentOf(db, me))),
  http.post('*/api/driver/location-consent/', as('DRIVER', ({ db, me }) => {
    db.consents[me.username] ??= new Date().toISOString()
    return consentOf(db, me)
  })),
  http.delete('*/api/driver/location-consent/', as('DRIVER', ({ db, me }) => {
    delete db.consents[me.username]
    for (const item of mine(db, me)) if (!db.positions[item.assignment_id]?.simulated) delete db.positions[item.assignment_id]
    return consentOf(db, me)
  })),
  http.get('*/api/assignments/:id/location/', as(null, ({ db, me, id }) => {
    const item = mine(db, me).find(({ assignment_id }) => assignment_id === id)
    return item ? HttpResponse.json(trackingOf(db, item)) : reject(404, 'ASSIGNMENT_NOT_FOUND', '배차를 찾을 수 없습니다.')
  })),
  http.post('*/api/assignments/:id/location/', as('DRIVER', ({ db, me, id, body }) => {
    const item = mine(db, me).find(({ assignment_id }) => assignment_id === id)
    if (!item) return reject(404, 'ASSIGNMENT_NOT_FOUND', '배차를 찾을 수 없습니다.')
    if (find(db, item.request_id)?.status !== 'IN_TRANSIT') return reject(409, 'NOT_IN_TRANSIT', '운송 중일 때만 위치를 보낼 수 있습니다.')
    const { lat, lon, simulated = false } = body as LocationInput
    if (!simulated && !(me.username in db.consents)) return reject(409, 'LOCATION_CONSENT_REQUIRED', '위치 제공에 동의해야 위치를 보낼 수 있습니다.')
    db.positions[item.assignment_id] = { lat, lon, simulated, recorded_at: new Date().toISOString() }
    return HttpResponse.json(trackingOf(db, item), { status: 201 })
  })),
  http.post('*/api/assignments/:id/contract/sign/', as(null, ({ db, me, id }) => {
    const item = mine(db, me).find(({ assignment_id }) => assignment_id === id)
    if (!item) return reject(404, 'ASSIGNMENT_NOT_FOUND', '배차를 찾을 수 없습니다.')
    if (!item.signed_roles.includes(me.role)) item.signed_roles = [...item.signed_roles, me.role].toSorted()
    if (item.signed_roles.length === 2) item.contract_status = 'SIGNED'
    return HttpResponse.json(contractOf(item))
  })),
  http.post('*/api/assignments/:id/status/', as('DRIVER', ({ db, me, id, body }) => {
    const item = mine(db, me).find(({ assignment_id }) => assignment_id === id)
    const request = item && find(db, item.request_id)
    if (!item || !request) return reject(404, 'ASSIGNMENT_NOT_FOUND', '배차를 찾을 수 없습니다.')
    const { status } = body as { status: string }
    if (request.status !== status) {
      if (NEXT[request.status] !== status) return reject(409, 'INVALID_STATUS', `${request.status} 상태에서 ${status}(으)로 바꿀 수 없습니다.`)
      if (status === 'COMPLETED') return reject(409, 'RECEIPT_REQUIRED', '받는 사람의 인수 번호나 화주의 승인이 있어야 하차를 완료할 수 있습니다.')
      if (item.contract_status !== 'SIGNED') return reject(409, 'CONTRACT_NOT_SIGNED', '화주와 기사가 모두 서명해야 상차를 완료할 수 있습니다.')
      request.status = status
      const now = new Date().toISOString()
      if (status === 'LOADED') item.loaded_at = now
      if (status === 'IN_TRANSIT') item.in_transit_at = now
    }
    return HttpResponse.json(assignmentOf(db, item))
  })),
  ...receiptHandlers({ as, mine, reject, assignmentOf }),
]
