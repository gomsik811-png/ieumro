import type { Assignment, Availability, CargoCategory, Contract, FareItem, Hub, Me, MyVehicle, Order, Payment, Region, ShipperRequest, Tracking, VehicleCodes } from '@/shared/api/types'
import type { StoredReceipt } from './receipt'

// 화면 개발용 가상 자료. 조건 검사 같은 업무 규칙은 다시 만들지 않고 정해 둔 결과를 돌려준다.
export type StoredAssignment = Omit<Assignment, 'request' | 'status' | 'receipt'> & { driver: string; terms: Contract['terms'] }
export type Db = {
  requests: Omit<ShipperRequest, 'assignment'>[]
  assignments: StoredAssignment[]
  submissions: Record<string, string>
  /** 배차별 마지막 위치 */
  positions: Record<string, Tracking['position']>
  /** 아이디별 위치 제공에 동의한 시각 */
  consents: Record<string, string>
  members: Record<string, Me>
  /** 배차별 추가 비용과 결제. 처음 쓸 때 만든다. */
  settlements?: Record<string, { items: FareItem[]; payments: Payment[] }>
  /** 아이디별 운행 정보 */
  availability: Record<string, Availability[]>
  /** 아이디별 내 차량 */
  vehicles: Record<string, MyVehicle[]>
  /** 기사별 선호 지역 코드. 예전에 저장된 모의 자료에는 없다. */
  regions?: Record<string, string[]>
  /** 배차별 하차 확인 */
  receipts: Record<string, StoredReceipt>
}

const KEY = 'ieumro.mock.v11'

const hub = (hub_id: string, area: string, name: string, lat: string, lon: string): Hub => ({ hub_id, area, name, address: `${area} 가상 주소`, lat, lon })
export const HUBS = [
  hub('YI', '용인', '용인시농협조합공동사업법인', '37.193509', '127.321407'),
  hub('HS', '화성', '화성시 농산물 산지유통센터(APC)', '37.155556', '126.900026'),
  hub('DJ', '대전', '오정농수산물도매시장', '36.357964', '127.408259'),
  hub('BS', '부산', '강동농협 APC', '35.211318', '128.933714'),
  hub('GJ', '광주 북구', '각화농산물도매시장', '35.184337', '126.934343'),
  hub('GN', '강릉', '강릉농협', '37.736603', '128.912485'),
]
// 서버의 화물 종류 코드표(0011 마이그레이션)와 같은 순서와 묶음
const category = (group_name: string, list: [string, string][]): CargoCategory[] =>
  list.map(([code, name]) => ({ code, name, group_name }))
export const CATEGORIES = [
  ...category('식품', [['AMBIENT_FOOD', '상온 식품'], ['PRODUCE', '상온 농산물'], ['CHILLED_FOOD', '냉장 식품'], ['FROZEN_FOOD', '냉동식품'], ['SEAFOOD', '수산물']]),
  ...category('공산품', [['GENERAL', '생활용품·잡화'], ['APPLIANCE', '가전·전자제품'], ['FURNITURE', '가구·대형 물품']]),
  ...category('산업·자재', [['MACHINERY', '기계·금속 부품'], ['BUILDING', '건축자재'], ['FEED_FERTILIZER', '비료·사료']]),
  ...category('주의 화물', [['CHEMICAL', '일반 화학제품'], ['HAZARDOUS', '위험물'], ['OTHER', '기타']]),
]

// 서버의 지역 목록(0019 마이그레이션)과 같은 순서
export const REGIONS: Region[] = [
  { code: '11000', name: '서울', full_name: '서울특별시' },
  { code: '41460', name: '용인', full_name: '경기도 용인시' },
  { code: '41590', name: '화성', full_name: '경기도 화성시' },
  { code: '51150', name: '강릉', full_name: '강원특별자치도 강릉시' },
  { code: '30000', name: '대전', full_name: '대전광역시' },
  { code: '44130', name: '천안', full_name: '충청남도 천안시' },
  { code: '12300', name: '광주 북구', full_name: '전남광주통합특별시 북구' },
  { code: '27000', name: '대구', full_name: '대구광역시' },
  { code: '26000', name: '부산', full_name: '부산광역시' },
]

// 서버의 적재함 형태와 톤급 목록(0015 마이그레이션)과 같은 순서
const codeList = (list: [string, string][]) => list.map(([code, name]) => ({ code, name }))
export const VEHICLE_CODES: VehicleCodes = {
  body_types: codeList([['CARGO', '카고'], ['TARP', '호루'], ['BOX', '탑차'], ['WING', '윙바디'], ['TRAILER', '트레일러']]),
  tonnage_classes: codeList([['T0_5', '0.5톤'], ['T1', '1톤'], ['T1_4', '1.4톤'], ['T2_5', '2.5톤'], ['T3_5', '3.5톤'], ['T5', '5톤'], ['T11', '11톤']]),
}

export const LANES: Record<string, { km: number; drive: number }> = {
  'YI-HS': { km: 55, drive: 80 },
  'DJ-BS': { km: 260, drive: 210 },
  'GJ-GN': { km: 420, drive: 300 },
}

export const addMinutes = (iso: string, minutes: number) => new Date(Date.parse(iso) + minutes * 60_000).toISOString()

export function order(id: string, lane: string, at: string, more: Pick<Order, 'required_type' | 'weight_kg' | 'fare_krw' | 'dispatch_mode'> & Partial<Omit<ShipperRequest, 'assignment'>>, way = LANES[lane]!): Omit<ShipperRequest, 'assignment'> {
  const [from, to] = lane.split('-')
  const { km, drive } = way
  const load = more.load_min ?? 15
  const unload = more.unload_min ?? 15
  return {
    request_id: id,
    revision: 1,
    status: 'OPEN',
    origin: HUBS.find((item) => item.hub_id === from)!,
    destination: HUBS.find((item) => item.hub_id === to)!,
    cargo_category: '식품',
    category_code: 'AMBIENT_FOOD',
    volume_m3: null,
    cargo_input: { length_cm: null, width_cm: null, height_cm: null, quantity: 1 },
    preferred_at: at,
    latest_at: at,
    pickup_at: at,
    delivery_deadline_at: null,
    load_min: load,
    drive_min: drive,
    unload_min: unload,
    total_min: load + drive + unload,
    route_km: km,
    fare_per_km: Math.round((more.fare_krw / km) * 10) / 10,
    allow_consolidation: false,
    offering: null,
    hold: null,
    waiting: false,
    settlement: null,
    payment_due_on: null,
    by_address: false,
    origin_address: null,
    destination_address: null,
    receiver_name: '김인수',
    receiver_phone: '010-0000-0000',
    ...more,
  }
}

function seed(): Db {
  const tomorrow = new Date(Date.now() + 33 * 3_600_000).toISOString().slice(0, 10)
  const at = (time: string) => new Date(`${tomorrow}T${time}:00+09:00`).toISOString()
  const driver = (name: string): Me => ({ username: name, role: 'DRIVER', display_name: `기사 ${name.toUpperCase()}`, contact_phone: null, approval_status: 'APPROVED', accepting_calls: true, driver_status: 'READY' })
  const v1: MyVehicle = { vehicle_id: 'V-D1', plate_no: '시연01가0001', vehicle_type: 'DRY', capacity_kg: 1000, capacity_volume_m3: '7.0000', body_type: 'CARGO', tonnage_class: 'T1' }
  const v3: MyVehicle = { vehicle_id: 'V-D3', plate_no: '시연02가0002', vehicle_type: 'DRY', capacity_kg: 3000, capacity_volume_m3: '20.0000', body_type: 'WING', tonnage_class: 'T3_5' }
  return {
    requests: [
      order('1043', 'GJ-GN', at('13:00'), { required_type: 'DRY', weight_kg: 700, fare_krw: 500_000, dispatch_mode: 'AUTO' }),
      order('1042', 'DJ-BS', at('10:00'), { required_type: 'COLD', weight_kg: 800, fare_krw: 312_000, dispatch_mode: 'AUTO' }),
      order('1041', 'YI-HS', at('09:00'), { required_type: 'DRY', weight_kg: 2000, fare_krw: 110_000, dispatch_mode: 'DIRECT', load_min: 20, unload_min: 20 }),
    ],
    assignments: [],
    submissions: {},
    positions: {},
    consents: {},
    receipts: {},
    // 서버 시연 자료(backend/dispatch/demo/drivers.csv)의 D1, D3와 같은 값
    availability: {
      d1: [shift('av-d1', at('08:00'), at('12:00'), v1, 3, 10)],
      d3: [shift('av-d3', at('08:00'), at('12:00'), v3, 6, 15)],
    },
    vehicles: { d1: [v1], d3: [v3] },
    regions: { d1: ['41590'], d3: ['41590'] },
    members: {
      shipper: { username: 'shipper', role: 'SHIPPER', display_name: '시연 화주' },
      d1: driver('d1'),
      d3: driver('d3'),
    },
  }
}

function shift(id: string, from: string, to: string, vehicle: Availability['vehicle'], km: number, minutes: number): Availability {
  return {
    availability_id: id,
    vehicle,
    origin_hub_id: 'YI',
    destination_hub_id: 'HS',
    available_from: from,
    available_to: to,
    deadhead_km: `${km}.000`,
    approach_min: minutes,
    prefers_destination: true,
  }
}

/** 한 브라우저의 화주 탭과 기사 탭이 같은 자료를 본다. */
export function readDb(): Db {
  const saved = localStorage.getItem(KEY)
  if (saved) return JSON.parse(saved) as Db
  const fresh = seed()
  writeDb(fresh)
  return fresh
}
export const writeDb = (db: Db) => localStorage.setItem(KEY, JSON.stringify(db))
export const resetDb = () => localStorage.removeItem(KEY)
