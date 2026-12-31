import { describe, expect, it } from 'vitest'
import { order } from '@/mocks/db'
import type { ShipperRequest } from '@/shared/api/types'
import { canCancel, shipperGroup, shipperView } from './shipperView'

const NOW = new Date('2026-12-24T08:00:00+09:00')
const PICKUP = '2026-12-24T09:00:00+09:00'
const base = order('1041', 'YI-HS', PICKUP, { required_type: 'DRY', weight_kg: 2000, fare_krw: 110_000, dispatch_mode: 'DIRECT' })
const signing = (contract_status: string, signed_roles: ('SHIPPER' | 'DRIVER')[]) => ({ assignment_id: 'asg', contract_status, signed_roles })
const hold = (available_slot_count: number | null) => ({ checked_at: PICKUP, available_slot_count, reason_codes: [], paused_until: null })
const arrived = (exception: string | null) => ({ ...signing('SIGNED', ['DRIVER', 'SHIPPER']), receipt: { arrived_at: PICKUP, exception: exception && { status: exception } } })
const settlement = (status: string, pending_fare_item_count: number, last_payment_status: string | null) => ({ status, pending_fare_item_count, last_payment_status })
const view = (more: Partial<ShipperRequest>, now = NOW) => shipperView({ ...base, assignment: null, ...more }, now)

describe('화주 화면 고르기 (명세서 P6)', () => {
  it.each([
    [{ status: 'CANCELLED' }, 'closed', '요청 취소', false],
    [{ status: 'ON_HOLD' }, 'hold', '확인 필요', true],
    [{ status: 'ON_HOLD', hold: hold(null) }, 'hold', '확인 필요', true],
    [{ status: 'ON_HOLD', hold: hold(2) }, 'hold', '시간 선택 필요', true],
    [{ status: 'ON_HOLD', hold: hold(0) }, 'hold', '배차 보류', true],
    [{ status: 'OPEN' }, 'open', '콜 목록에 올림', false],
    [{ status: 'OPEN', dispatch_mode: 'AUTO' }, 'hold', '기사 찾기 전', true],
    [{ status: 'OFFERING' }, 'open', '기사 찾는 중', false],
    [{ status: 'ASSIGNED', assignment: signing('PENDING_SIGN', []) }, 'contract', '서명 필요', true],
    [{ status: 'ASSIGNED', assignment: signing('PENDING_SIGN', ['DRIVER']) }, 'contract', '서명 필요', true],
    [{ status: 'ASSIGNED', assignment: signing('PENDING_SIGN', ['SHIPPER']) }, 'contract', '기사 서명 대기', false],
    [{ status: 'ASSIGNED', assignment: signing('SIGNED', ['DRIVER', 'SHIPPER']) }, 'transit', '상차 예정', false],
    [{ status: 'LOADED' }, 'transit', '상차 완료', false],
    [{ status: 'IN_TRANSIT' }, 'transit', '운송 중', false],
    [{ status: 'IN_TRANSIT', assignment: arrived(null) }, 'transit', '인수 확인 중', false],
    [{ status: 'IN_TRANSIT', assignment: arrived('PENDING') }, 'transit', '하차 승인 필요', true],
    [{ status: 'IN_TRANSIT', assignment: arrived('REJECTED') }, 'transit', '인수 확인 중', false],
    [{ status: 'COMPLETED' }, 'transit', '운송 완료', false],
    [{ status: 'COMPLETED', settlement: settlement('PENDING', 0, null) }, 'transit', '결제 필요', true],
    [{ status: 'COMPLETED', settlement: settlement('PENDING', 0, 'DECLINED') }, 'transit', '결제 실패', true],
    [{ status: 'COMPLETED', settlement: settlement('PENDING', 1, 'DECLINED') }, 'transit', '승인 필요', true],
    [{ status: 'COMPLETED', settlement: settlement('PENDING', 1, 'REQUESTED') }, 'transit', '결제 확인 중', false],
    [{ status: 'COMPLETED', settlement: settlement('COMPLETED', 0, 'APPROVED') }, 'transit', '정산 완료', false],
  ] as const)('%o', (more, screen, label, todo) => {
    expect(view(more as unknown as Partial<ShipperRequest>)).toMatchObject({ screen, label, todo })
  })

  it('상차 시각과 같아지면 더 이상 기사를 찾지 않는다', () => {
    expect(view({ status: 'OPEN' }, new Date(PICKUP)).label).toBe('상차 시각 지남')
  })
  it.each([
    [{ status: 'ON_HOLD', hold: hold(0) }, 'todo'], [{ status: 'COMPLETED', settlement: settlement('PENDING', 0, null) }, 'todo'],
    [{ status: 'OFFERING' }, 'finding'], [{ status: 'OPEN' }, 'finding'],
    [{ status: 'ASSIGNED', assignment: signing('PENDING_SIGN', ['SHIPPER']) }, 'moving'], [{ status: 'IN_TRANSIT' }, 'moving'],
    [{ status: 'COMPLETED', settlement: settlement('COMPLETED', 0, 'APPROVED') }, 'done'], [{ status: 'CANCELLED' }, 'cancelled'],
  ] as const)('목록 묶음 %o → %s', (more, group) => {
    expect(shipperGroup(view(more as unknown as Partial<ShipperRequest>))).toBe(group)
  })
  it('기사를 기다리는 동안은 할 일이 아니고, 상차 시각이 지나면 다시 할 일이 된다', () => {
    const waiting = { status: 'ON_HOLD', hold: hold(0), waiting: true }
    expect(view(waiting)).toMatchObject({ label: '기사 기다리는 중', todo: false })
    expect(view(waiting, new Date(PICKUP))).toMatchObject({ label: '배차 보류', todo: true })
  })
  it('모르는 상태는 조용히 넘기지 않는다', () => {
    expect(() => view({ status: 'UNKNOWN' })).toThrow('UNKNOWN')
  })
  it('배차가 확정되면 취소할 수 없다', () => {
    expect(canCancel({ ...base, assignment: null })).toBe(true)
    expect(canCancel({ ...base, assignment: null, status: 'ASSIGNED' })).toBe(false)
  })
})
