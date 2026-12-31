import { describe, expect, it } from 'vitest'
import { order } from '@/mocks/db'
import type { ShipperRequest } from '@/shared/api/types'
import { holdAdvice, holdCopy } from './holdAdvice'

const NOW = new Date('2026-12-24T07:00:00+09:00')
const PICKUP = '2026-12-24T13:00:00+09:00'
const base = order('1043', 'GJ-GN', PICKUP, { required_type: 'DRY', weight_kg: 700, fare_krw: 500_000, dispatch_mode: 'AUTO' })
const held = (reason_codes: string[], available_slot_count: number | null = 0, more: Partial<ShipperRequest> = {}): ShipperRequest =>
  ({ ...base, assignment: null, status: 'ON_HOLD', hold: { checked_at: PICKUP, available_slot_count, reason_codes, paused_until: null }, ...more })

describe('배차 보류 안내', () => {
  it.each([
    ['ROUTE', 'board'], ['DISTANCE_LIMIT', 'board'], ['OFF_DUTY', 'board'], ['MISSING_DATA', 'board'],
    ['TOO_EARLY', 'later'], ['OVERLAP', 'later'],
    ['TOO_LATE', 'edit'], ['TYPE', 'edit'], ['CAPACITY', 'edit'], ['CARGO_DIMENSIONS', 'edit'], ['CARGO_PLACEMENT_REVIEW', 'edit'],
  ])('%s이면 %s부터 권한다', (code, first) => {
    const advice = holdAdvice(held([code]), NOW)
    expect(advice.actions[0]).toBe(first)
    expect(advice.actions).toContain('board')
    expect(advice.reason).toBeTruthy()
  })

  it('원인을 모르면 추측하지 않되 할 일은 남긴다', () => {
    for (const codes of [[], ['NEW_CODE']]) {
      const advice = holdAdvice(held(codes), NOW)
      expect(advice.reason).toBeUndefined()
      expect(advice.actions[0]).toBe('board')
    }
  })
  it('다른 시각에 기사가 있으면 시각을 고르게 한다', () => {
    const advice = holdAdvice(held(['TOO_EARLY'], 2), NOW)
    expect(advice.title).toBe('13:00에는 가능한 기사가 없습니다')
    expect(advice.body).toContain('아래에서 원하는 시각을 선택해 주세요')
  })
  it('확인하지 못한 것을 기사가 없다고 하지 않는다', () => {
    expect(holdAdvice(held([], null), NOW).title).toBe('가능한 기사가 있는지 확인하지 못했습니다')
  })
  it('지금 시각에 맞는 기사가 생기면 다시 찾게 한다', () => {
    const title = '지금 조건에 맞는 기사가 있습니다'
    expect(holdAdvice(held([]), NOW, 1).title).toBe(title)
    // 시각별 조회가 아직 옛값이어도 보류 정보가 먼저 알려 준다.
    expect(holdAdvice(held([], 2), NOW, 0).title).toBe(title)
  })
  it('허용 시각까지 지나면 새로 등록하는 것만 남는다', () => {
    const advice = holdAdvice(held(['ROUTE']), new Date(PICKUP), 1)
    expect(advice.title).toContain('상차 시각이 지나')
    expect(advice.actions).toEqual(['edit'])
  })
})

it('고른 방법에 맞게 등록값을 채운다', () => {
  const request = held([])
  expect(holdCopy(request, 'board').dispatch_mode).toBe('DIRECT')
  expect(Date.parse(holdCopy(request, 'later').latest_at) - Date.parse(PICKUP)).toBe(2 * 3_600_000)
  expect(holdCopy(request, 'edit')).toBe(request)
})
