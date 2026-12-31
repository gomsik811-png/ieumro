import type { components } from './schema'

type Schemas = components['schemas']

export type Me = Schemas['Me']
export type Signup = Schemas['Signup']
export type UsernameCheck = Schemas['UsernameCheck']
export type Role = Schemas['RoleEnum']
export type Hub = Schemas['Hub']
export type HubPath = Schemas['HubPath']
/** 상차지와 하차지. 곳마다 거점이나 주소 중 하나를 보낸다. */
export type PlacesInput = Schemas['Places']
export type RoutePreview = Schemas['RoutePreview']
/** 화주의 요청, 기사의 콜, 배차가 함께 쓰는 화물 정보 */
export type Order = Schemas['AssignedOrder']
export type ShipperRequest = Schemas['Request']
/** 배차마다 하나인 하차 확인. 인수 번호 자체는 기사와 화주 누구에게도 오지 않는다. */
export type Receipt = Schemas['Receipt']
export type Receiver = Schemas['Receiver']
/** 시연용 받는 사람 휴대폰의 메시지. 최신 메시지가 먼저 온다. */
export type ReceiverMessage = Pick<Schemas['DemoMessage'], 'body' | 'sent_at'>
export type Call = Schemas['Call']
export type Assignment = Schemas['Assignment']
/** 운송 지도: 도로 경로와 기사의 마지막 위치 */
export type Tracking = Schemas['Tracking']
export type LocationConsent = Schemas['LocationConsent']
export type LocationInput = Schemas['Location']
export type TripStatus = Schemas['StatusStatusEnum']
/** 기사의 운행 정보 한 건(근무 시간, 구간, 차량) */
export type Availability = Schemas['Availability']
export type AvailabilityCreate = Schemas['AvailabilityCreate']
export type Vehicle = Schemas['Vehicle']
/** 내 차량. 일정에서 바로 등록한 예전 차량은 형태와 톤급이 null이다. */
export type MyVehicle = Schemas['DriverVehicle']
export type VehicleInput = Omit<MyVehicle, 'vehicle_id'>
export type VehicleCodes = Schemas['VehicleCodes']
/** 선호 지역으로 고르는 시·군 또는 광역시 */
export type Region = Schemas['Region']
export type CargoCategory = Schemas['CargoCategory']

export type RequestCreate = Schemas['RequestCreate']

/** 계약서에 복사된 조건. 시각은 UTC로 온다. */
export type ContractTerms = Schemas['ContractTerms']
export type Contract = Schemas['Contract']

/** 계약 운임, 추가 비용, 정산 상태. 수수료와 결제 기록(shipper)은 화주에게만 온다. */
export type Settlement = Schemas['Settlement']
export type FareItem = Schemas['FareItem']
export type FareItemCreate = Schemas['FareItemCreate']
export type FareItemDecide = Schemas['FareItemDecide']
export type Payment = Schemas['Payment']
export type PaymentCreate = Schemas['PaymentCreate']
