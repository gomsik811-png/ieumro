import { describe, expect, it } from 'vitest'
import { order } from '@/mocks/db'
import type { Assignment, Receipt } from '@/shared/api/types'
import { dayBar } from './dayBar'
import { clock, day, duration, fromLocalInput, MOBILE, newId, phone, toLocalInput } from './format'
import { tripView } from './tripView'

const request = order('1041', 'YI-HS', '2026-12-24T09:00:00+09:00', { required_type: 'DRY', weight_kg: 2000, fare_krw: 110_000, dispatch_mode: 'DIRECT', load_min: 20, unload_min: 20 })
const trip = (more: Partial<Assignment>) =>
  tripView({ status: 'ASSIGNED', contract_status: 'PENDING_SIGN', signed_roles: [], depart_at: '2026-12-24T08:45:00+09:00', request, ...more } as Assignment)

describe('기사 운송 화면 고르기 (명세서 P7)', () => {
  it('기사가 서명하지 않았으면 서명부터 안내한다', () => {
    expect(trip({ signed_roles: ['SHIPPER'] })).toMatchObject({ message: '계약서에 서명해 주세요', action: { kind: 'sign' } })
  })
  it('화주 서명을 기다리는 동안 상차 버튼을 잠근다', () => {
    expect(trip({ signed_roles: ['DRIVER'] }).action).toMatchObject({ to: 'LOADED', locked: expect.stringContaining('모두 서명') })
  })
  it('둘 다 서명하면 출발 시각을 보여 주고 상차 버튼을 연다', () => {
    const view = trip({ contract_status: 'SIGNED', signed_roles: ['DRIVER', 'SHIPPER'] })
    expect(view.message).toBe('08:45까지 출발하세요')
    expect(view.action).not.toHaveProperty('locked')
  })
  it('LOADED 다음은 IN_TRANSIT', () => expect(trip({ status: 'LOADED' }).action).toMatchObject({ to: 'IN_TRANSIT' }))
  it('운송 중에는 하차 완료 대신 도착과 인수 번호를 거친다', () => {
    expect(trip({ status: 'IN_TRANSIT' })).toMatchObject({ message: '화성 하차지로 이동 중입니다', action: { kind: 'unload', arrived: false } })
    expect(trip({ status: 'IN_TRANSIT', receipt: { arrived_at: '2026-12-24T10:40:00+09:00' } as Receipt })).toMatchObject({
      message: expect.stringContaining('도착했습니다'), action: { kind: 'unload', arrived: true },
    })
  })
  it('운송을 마치면 버튼이 없다', () => expect(trip({ status: 'COMPLETED' }).action).toBeNull())
})

describe('하루 시간 띠', () => {
  const fit = { depart_at: '2026-12-24T08:45:00+09:00', expected_unload_at: '2026-12-24T11:00:00+09:00', work_ends_at: '2026-12-24T12:00:00+09:00', remaining_min: 60, deadhead_km: 6, capacity_kg: 3000 }
  it('칸의 너비가 시간 비율과 같다', () => {
    const bar = dayBar({ ...request, fit })!
    expect(bar.approach).toBeCloseTo((15 / 195) * 100)
    expect(bar.approach + bar.load + bar.drive + bar.unload).toBeCloseTo(bar.done)
    expect(bar.tight).toBe(false)
  })
  it('여유가 없거나 근무 시간을 넘겨도 띠 밖으로 나가지 않는다', () => {
    const late = dayBar({ ...request, fit: { ...fit, work_ends_at: '2026-12-24T10:30:00+09:00', remaining_min: -30 } })!
    expect(late.done).toBeCloseTo(100)
    expect(late.tight).toBe(true)
  })
  it('운행 정보가 없는 구간이면 그리지 않는다', () => expect(dayBar({ ...request, fit: null })).toBeNull())
})

describe('표시 형식', () => {
  it('계약서의 UTC 시각을 한국 시각으로 바꾼다', () => {
    expect(clock('2026-12-24T00:00:00+00:00')).toBe('09:00')
    expect(day('2026-12-23T15:30:00+00:00')).toBe('12월 24일')
    expect(clock('2026-12-23T15:00:00+00:00')).toBe('00:00')
  })
  it('입력한 시각은 한국 시각이다', () => {
    expect(new Date(fromLocalInput('2026-12-24T09:00')).toISOString()).toBe('2026-12-24T00:00:00.000Z')
    expect(toLocalInput(new Date('2026-12-24T00:00:00Z'))).toBe('2026-12-24T09:00')
  })
  it('휴대폰 번호만 받고 하이픈을 넣어 보여 준다', () => {
    const valid = (value: string) => new RegExp(`^(?:${MOBILE})$`, 'v').test(value)
    expect(['01012345678', '010-1234-5678', '010 1234 5678', '011-123-4567'].every(valid)).toBe(true)
    expect(['02-123-4567', '010-1234', '홍길동'].some(valid)).toBe(false)
    expect([phone('01012345678'), phone('0111234567'), phone('')]).toEqual(['010-1234-5678', '011-123-4567', ''])
  })
  it('시간과 번호', () => {
    expect([0, 45, 60, 90].map(duration)).toEqual(['0분', '45분', '1시간', '1시간 30분'])
    expect(newId()).toMatch(/^[0-9a-f]{32}$/)
    expect(newId()).not.toBe(newId())
  })
})
