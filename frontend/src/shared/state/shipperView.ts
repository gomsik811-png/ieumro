import type { ShipperRequest } from '@/shared/api/types'

export type ShipperView = {
  screen: 'open' | 'hold' | 'contract' | 'transit' | 'closed'
  label: string
  /** 화주가 직접 해야 할 일이 있는가 */
  todo: boolean
  /** 진행 단계에서 지금 하는 일: 0 등록, 1 기사 찾기, 2 계약 서명, 3 운송, 4 끝 */
  step: number
}

/** 화주의 가운데 화면과 상태 문구. 기능 명세서 2장의 P6 표를 따르며 정산과 시간대 비교는 API가 생기면 추가한다. */
export function shipperView(request: ShipperRequest, now: Date): ShipperView {
  const { status, assignment } = request
  switch (status) {
    case 'CANCELLED':
      return { screen: 'closed', label: '요청 취소', todo: false, step: 1 }
    case 'ON_HOLD': {
      const others = request.hold?.available_slot_count ?? null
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
      return { screen: 'transit', label: '운송 완료', todo: false, step: 4 }
    default:
      throw new Error(`알 수 없는 요청 상태입니다: ${status}`)
  }
}

export const canCancel = (request: ShipperRequest) => ['OPEN', 'OFFERING', 'ON_HOLD'].includes(request.status)
