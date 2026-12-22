import type { Assignment, TripStatus } from '@/shared/api/types'
import { clock } from './format'

export type TripView = {
  message: string
  /** 진행 단계에서 지금 하는 일: 0 서명, 1 상차, 2 운송 시작, 3 하차, 4 끝 */
  step: number
  action: { kind: 'sign' } | { kind: 'move'; to: TripStatus; label: string; locked?: string } | null
}

/** 기사의 내 운송 화면. 기능 명세서 2장의 P7 표를 따른다. */
export function tripView(assignment: Assignment): TripView {
  const load = { kind: 'move', to: 'LOADED', label: '상차 완료하기' } as const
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
    case 'LOADED':
      return { message: '짐을 모두 실었습니다', step: 2, action: { kind: 'move', to: 'IN_TRANSIT', label: '운송 시작하기' } }
    case 'IN_TRANSIT':
      return {
        message: `${assignment.request.destination.area} 하차지로 이동 중입니다`,
        step: 3,
        action: { kind: 'move', to: 'COMPLETED', label: '하차 완료하기' },
      }
    case 'COMPLETED':
      return { message: '운송을 마쳤습니다', step: 4, action: null }
    default:
      throw new Error(`알 수 없는 운송 상태입니다: ${assignment.status}`)
  }
}
