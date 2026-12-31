import type { ShipperRequest } from '@/shared/api/types'

export type ShipperView = {
  screen: 'open' | 'hold' | 'contract' | 'transit' | 'closed'
  label: string
  /** 화주가 직접 해야 할 일이 있는가 */
  todo: boolean
  /** 진행 단계에서 지금 하는 일: 0 등록, 1 기사 찾기, 2 계약 서명, 3 운송, 4 정산, 5 끝 */
  step: number
}

/** 화주의 가운데 화면과 상태 문구. 기능 명세서 2장의 P6 표를 따른다. */
export function shipperView(request: ShipperRequest, now: Date): ShipperView {
  const { status, assignment } = request
  switch (status) {
    case 'CANCELLED':
      return { screen: 'closed', label: '요청 취소', todo: false, step: 1 }
    case 'ON_HOLD': {
      const others = request.hold?.available_slot_count ?? null
      // 맡겨 둔 동안에는 화주가 할 일이 없다. 상차 시각이 지나면 다시 할 일이 된다.
      if (request.waiting && !request.hold?.paused_until && new Date(request.pickup_at) > now)
        return { screen: 'hold', label: '기사 기다리는 중', todo: false, step: 1 }
      const label = others === null ? '확인 필요' : others > 0 ? '시간 선택 필요' : '배차 보류'
      return { screen: 'hold', label, todo: true, step: 1 }
    }
    case 'OPEN':
      if (new Date(request.pickup_at) <= now) return { screen: 'hold', label: '상차 시각 지남', todo: true, step: 1 }
      return request.dispatch_mode === 'DIRECT'
        ? { screen: 'open', label: '콜 목록에 올림', todo: false, step: 1 }
        : { screen: 'hold', label: '기사 찾기 전', todo: true, step: 1 }
    case 'OFFERING':
      return { screen: 'open', label: '기사 찾는 중', todo: false, step: 1 }
    case 'ASSIGNED':
      if (assignment?.contract_status === 'SIGNED') return { screen: 'transit', label: '상차 예정', todo: false, step: 3 }
      return assignment?.signed_roles.includes('SHIPPER')
        ? { screen: 'contract', label: '기사 서명 대기', todo: false, step: 2 }
        : { screen: 'contract', label: '서명 필요', todo: true, step: 2 }
    case 'LOADED':
      return { screen: 'transit', label: '상차 완료', todo: false, step: 3 }
    case 'IN_TRANSIT':
      if (assignment?.receipt?.exception?.status === 'PENDING') return { screen: 'transit', label: '하차 승인 필요', todo: true, step: 3 }
      return { screen: 'transit', label: assignment?.receipt?.arrived_at ? '인수 확인 중' : '운송 중', todo: false, step: 3 }
    case 'COMPLETED':
      return settlementView(request.settlement)
    default:
      throw new Error(`알 수 없는 요청 상태입니다: ${status}`)
  }
}

/** 하차 뒤의 정산(P6의 2번, 15~18번). 순서는 SettlementPanel의 제목과 같다. */
function settlementView(settlement: ShipperRequest['settlement']): ShipperView {
  const left = (label: string, todo: boolean): ShipperView => ({ screen: 'transit', label, todo, step: 4 })
  if (!settlement) return { ...left('운송 완료', false), step: 5 }
  if (settlement.status === 'COMPLETED') return { ...left('정산 완료', false), step: 5 }
  if (settlement.last_payment_status === 'REQUESTED') return left('결제 확인 중', false)
  if (settlement.pending_fare_item_count > 0) return left('승인 필요', true)
  return left(settlement.last_payment_status === 'DECLINED' ? '결제 실패' : '결제 필요', true)
}

export const canCancel = (request: ShipperRequest) => ['OPEN', 'OFFERING', 'ON_HOLD'].includes(request.status)

export type ShipperGroup = 'todo' | 'finding' | 'moving' | 'done' | 'cancelled'

/** 목록의 순서와 색. 화주가 할 일을 맨 위에, 끝난 요청을 아래에 둔다. */
export function shipperGroup({ screen, todo, step }: ShipperView): ShipperGroup {
  if (screen === 'closed') return 'cancelled'
  if (step === 5) return 'done'
  if (todo) return 'todo'
  return step <= 1 ? 'finding' : 'moving'
}
