import type { Assignment, TripStatus } from '@/shared/api/types'
import { clock } from './format'

export type TripView = {
  message: string
  /** 진행 단계에서 지금 하는 일: 0 서명, 1 상차하고 출발, 2 하차, 3 끝 */
  step: number
  action: { kind: 'sign' } | { kind: 'unload'; arrived: boolean } | { kind: 'move'; to: TripStatus; label: string; locked?: string } | null
}

/** 기사의 내 운송 화면. 기능 명세서 2장의 P7 표를 따른다. */
export function tripView(assignment: Assignment): TripView {
  const load = { kind: 'move', to: 'LOADED', label: '상차 완료하고 출발' } as const
  switch (assignment.status) {
    case 'ASSIGNED':
      if (assignment.contract_status === 'SIGNED')
        return { message: `${clock(assignment.depart_at)}까지 출발하세요`, step: 1, action: load }
      if (assignment.signed_roles.includes('DRIVER'))
        return {
          message: '화주의 서명을 기다립니다',
          step: 0,
          action: { ...load, locked: '화주와 기사가 모두 서명해야 상차를 완료할 수 있습니다.' },
        }
      return { message: '계약서에 서명해 주세요', step: 0, action: { kind: 'sign' } }
    // 버튼 하나가 상차와 출발을 이어서 보낸다. 출발만 실패했거나 예전 화면에서 상차한 때에만 여기서 멈춘다.
    case 'LOADED':
      return { message: '상차를 완료했습니다. 출발해 주세요', step: 1, action: { kind: 'move', to: 'IN_TRANSIT', label: '출발하기' } }
    case 'IN_TRANSIT':
      return {
        message: assignment.receipt?.arrived_at
          ? '하차지에 도착했습니다. 받는 사람에게 인수 번호를 받아 입력해 주세요'
          : `${assignment.request.destination.area} 하차지로 이동 중입니다`,
        step: 2,
        // 기사 혼자서는 하차를 완료할 수 없다. 받는 사람의 번호나 화주의 승인이 필요하다(#72).
        action: { kind: 'unload', arrived: Boolean(assignment.receipt?.arrived_at) },
      }
    case 'COMPLETED':
      return { message: '운송을 마쳤습니다', step: 3, action: null }
    default:
      throw new Error(`알 수 없는 운송 상태입니다: ${assignment.status}`)
  }
}

/**
 * 이 화물 때문에 다음에 멈출 시각. 함께 실은 화물은 싣고 내리는 곳이 섞이므로 상차 순서만으로는 지금 할 일을 알 수 없다.
 * 혼적으로 더한 화물은 depart_at이, 처음 받은 화물은 pickup_at이 상차 시각이라 둘 중 늦은 쪽을 쓴다.
 */
export function nextStopAt({ status, receipt, request, depart_at, expected_unload_at }: Assignment) {
  if (status !== 'IN_TRANSIT') return Math.max(Date.parse(depart_at), Date.parse(request.pickup_at))
  // 도착한 화물은 번호를 확인할 때까지 가장 먼저 처리한다.
  return receipt.arrived_at ? 0 : Date.parse(expected_unload_at)
}

/** 목록에서 화물마다 보여 줄 짧은 상태 */
export function tripLabel({ status, contract_status, signed_roles, receipt, request, expected_unload_at }: Assignment) {
  if (status === 'IN_TRANSIT') return receipt.arrived_at ? '인수 번호 확인 필요' : `${clock(expected_unload_at)} ${request.destination.area} 하차`
  if (status === 'LOADED') return '출발 필요'
  if (contract_status !== 'SIGNED') return signed_roles.includes('DRIVER') ? '화주 서명 대기' : '서명 필요'
  return '상차 예정'
}
