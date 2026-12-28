import type { components } from './schema'

type Schemas = components['schemas']

export type Me = Schemas['Me']
export type Signup = Schemas['Signup']
export type UsernameCheck = Schemas['UsernameCheck']
export type Role = Schemas['RoleEnum']
export type Hub = Schemas['Hub']
/** 화주의 요청, 기사의 콜, 배차가 함께 쓰는 화물 정보 */
export type Order = Schemas['Order']
export type ShipperRequest = Schemas['Request']
export type Call = Schemas['Call']
export type Assignment = Schemas['Assignment']
export type TripStatus = Schemas['StatusStatusEnum']
/** 기사의 운행 정보 한 건(근무 시간, 구간, 차량) */
export type Availability = Schemas['Availability']
export type Vehicle = Schemas['Vehicle']
export type CargoCategory = Schemas['CargoCategory']

export type RequestCreate = Schemas['RequestCreate']

type Party = { name: string | null; phone: string | null }
type Place = { name: string; address: string }

/** 계약서에 복사된 조건. SQL의 contract_terms()가 만들며 시각은 UTC로 온다. */
export type ContractTerms = {
  request_id: string
  shipper: Party
  driver: Party
  vehicle: { plate_no: string | null; vehicle_type: string; capacity_kg: number }
  cargo: { category: string; weight_kg: number }[]
  origin: Place
  destination: Place
  pickup_at: string
  expected_dropoff_at: string
  fare_krw: number
  allow_consolidation: boolean
}

export type Contract = Omit<Schemas['Contract'], 'terms'> & { terms: ContractTerms }
