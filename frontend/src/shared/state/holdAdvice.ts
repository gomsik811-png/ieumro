import type { ShipperRequest } from '@/shared/api/types'
import { clock, vehicleType } from './format'

/**
 * 화주가 이어서 할 수 있는 일.
 * board: 직접 배차로 콜 목록에 올리기, later: 허용 시각을 늦춰 새로 등록, edit: 조건을 고쳐 새로 등록
 */
export type HoldAction = 'board' | 'later' | 'edit'
export type HoldAdvice = {
  title: string
  reason?: string
  body: string
  actions: HoldAction[]
  /** 지금 할 일이 아래 시간대 표(기사 찾기)에 있다. 노란 버튼을 두 곳에 두지 않는다. */
  findBelow?: boolean
}

/** 서버가 준 대표 원인마다 풀 수 있는 방법이 다르다. 먼저 해 볼 일을 앞에 둔다. */
const BY_REASON: Record<string, (request: ShipperRequest) => Pick<HoldAdvice, 'reason' | 'body' | 'actions'>> = {
  ROUTE: ({ origin, destination }) => ({
    reason: `${origin.area} → ${destination.area} 구간을 운행하는 기사가 없습니다.`,
    body: '상차 시각만 바꿔서는 배차가 어렵습니다. 콜 목록에 등록하고 해당 구간의 기사를 기다려 보세요.',
    actions: ['board', 'edit'],
  }),
  TYPE: ({ required_type }) => ({
    reason: `${vehicleType(required_type)} 차량을 가진 기사가 없습니다.`,
    body: '다른 차종에 실어도 되는 화물인지 확인해 주세요.',
    actions: ['edit', 'board'],
  }),
  CARGO_DIMENSIONS: () => ({
    reason: '화물의 크기 또는 수량이 적재함에 맞지 않습니다.',
    body: '포장 후 가로·세로·높이와 수량을 확인해 주세요. 단품이 맞으면 화물을 나눌 수 있습니다.',
    actions: ['edit', 'board'],
  }),
  CARGO_PLACEMENT_REVIEW: () => ({
    reason: '여러 포장의 적층·배치 가능 여부를 확인해야 합니다.',
    body: '적층을 자동으로 가정하지 않습니다. 포장 규격과 수량을 확인해 화물을 나눠 등록해 보세요.',
    actions: ['edit', 'board'],
  }),
  CAPACITY: () => ({
    reason: '이 화물을 모두 실을 수 있는 차량이 없습니다.',
    body: '화물을 나눠 여러 건으로 등록하면 받을 수 있는 차량이 늘어납니다.',
    actions: ['edit', 'board'],
  }),
  TOO_EARLY: () => ({
    reason: '상차 시각까지 도착할 수 있는 기사가 없습니다.',
    body: '상차를 늦출 수 있으면 허용 시각을 넓혀 다시 찾아보세요.',
    actions: ['later', 'board'],
  }),
  TOO_LATE: () => ({
    reason: '근무 시간이나 배송 마감 안에 하차를 마칠 수 있는 기사가 없습니다.',
    body: '상차 시각을 앞당기거나 배송 마감을 늦춰 보세요.',
    actions: ['edit', 'board'],
  }),
  OVERLAP: () => ({
    reason: '기사의 다른 운행 일정과 시간이 겹칩니다.',
    body: '운행이 끝난 뒤에 실을 수 있도록 허용 시각을 넓혀 보세요.',
    actions: ['later', 'board'],
  }),
  OFF_DUTY: () => ({
    reason: '콜 받기를 끈 기사가 많습니다.',
    body: '기사가 콜 받기를 다시 켜면 이 화면에 나타납니다.',
    actions: ['board', 'edit'],
  }),
  DISTANCE_LIMIT: () => ({
    reason: '기사들이 상차지에서 너무 멀리 있습니다.',
    body: '콜 목록에 올려 두고 가까운 기사를 기다려 보세요.',
    actions: ['board', 'edit'],
  }),
  MISSING_DATA: ({ volume_m3 }) => ({
    reason: '기사의 차량이나 운행 정보가 부족해 확인할 수 없습니다.',
    body: volume_m3 ? '부피를 입력한 화물은 적재 부피를 등록한 차량만 받을 수 있습니다.' : '기사가 정보를 채우면 이 화면에 나타납니다.',
    actions: ['board', 'edit'],
  }),
}

/** 배차가 보류된 이유와 다음에 할 일(SH03, SH05). currentCount는 지금 상차 시각에 맞는 기사 수, 모르면 undefined다. */
export function holdAdvice(request: ShipperRequest, now: Date, currentCount?: number): HoldAdvice {
  const { hold } = request
  if (hold?.paused_until)
    return {
      title: '추천 콜을 일시 보류했습니다',
      body: '응답 가능한 기사가 없습니다. 기존 콜은 원래 기한까지 보존되며 기사가 다시 켜면 유효한 콜만 자동 복원됩니다.',
      actions: ['edit'],
    }
  if (new Date(request.latest_at) <= now || (request.status === 'OPEN' && new Date(request.pickup_at) <= now))
    return { title: '상차 시각이 지나 더 이상 기사를 찾지 않습니다', body: '시각을 바꿔 새로 등록해 주세요.', actions: ['edit'] }
  if (request.status === 'OPEN')
    return { title: '자동 추천으로 기사를 찾을 수 있습니다', body: '시간대별 후보를 확인한 뒤 기사 찾기를 시작해 주세요.', actions: ['edit'], findBelow: true }
  // 다른 시각에 기사가 있는데 지금 시각에 막힌 이유가 없으면, 지금 시각에도 맞는 기사가 있다.
  const others = hold?.available_slot_count ?? null
  if (currentCount || (others && !hold?.reason_codes.length))
    return {
      title: '지금 조건에 맞는 기사가 있습니다',
      body: '아래의 "현재 시각으로 다시 찾기"를 누르면 추천 콜을 보냅니다. 앞서 응답하지 않은 기사가 포함될 수 있습니다.',
      actions: ['board', 'edit'],
      findBelow: true,
    }
  if (!hold || others === null)
    return { title: '가능한 기사가 있는지 확인하지 못했습니다', body: '잠시 뒤 아래에서 다시 확인해 주세요.', actions: ['edit'], findBelow: true }

  const found = BY_REASON[hold.reason_codes[0] ?? '']?.(request)
  if (others > 0)
    return {
      title: `${clock(request.pickup_at)}에는 가능한 기사가 없습니다`,
      reason: found?.reason,
      body: `다른 시간대에는 배차 가능한 기사가 있습니다. 아래에서 원하는 시각을 선택해 주세요. 선택 전까지 상차 시각은 ${clock(request.pickup_at)}입니다.`,
      actions: ['edit'],
      findBelow: true,
    }
  return {
    title: '가능한 기사가 없어 배차를 보류했습니다',
    // 원인이 없으면 조회된 기사 자체가 없는 것이다. 추측하지 않는다.
    ...(found ?? { body: '지금은 조건을 확인할 기사가 없습니다. 콜 목록에 올려 두고 기다려 보세요.', actions: ['board', 'edit'] }),
  }
}

/** 새 등록 화면에 채워 보낼 값 */
export function holdCopy(request: ShipperRequest, action: HoldAction): ShipperRequest {
  if (action === 'board') return { ...request, dispatch_mode: 'DIRECT' }
  if (action === 'later') return { ...request, latest_at: new Date(Date.parse(request.latest_at) + 2 * 3_600_000).toISOString() }
  return request
}
