import { expect, it } from 'vitest'
import { distance, freshness, length, locate, pointAt, remainingKm, type Point } from './route'

const PATH: Point[] = [[37, 127], [37, 127.1], [37.1, 127.1]]

it('경로를 따라 간 거리와 지점이 서로 맞는다', () => {
  const total = length(PATH)
  expect(total).toBeCloseTo(8.88 + 11.12, 1)
  for (const km of [0, 5, 8.88, 15, total]) expect(locate(PATH, pointAt(PATH, km)).done).toBeCloseTo(km, 2)
  expect(pointAt(PATH, total + 100)).toEqual(PATH[2])
  expect(pointAt(PATH, -1)).toEqual(PATH[0])
})

it('남은 거리는 하차지에 가까울수록 줄고, 경로에서 멀면 알 수 없다', () => {
  expect(remainingKm(PATH, PATH[0]!)).toBeCloseTo(length(PATH), 5)
  expect(remainingKm(PATH, [37.05, 127.101])).toBeCloseTo(distance([37.05, 127.1], PATH[2]!), 1)
  expect(remainingKm(PATH, PATH[2]!)).toBeCloseTo(0, 5)
  expect(remainingKm(PATH, [35.1, 129])).toBeNull()
  expect(remainingKm([], PATH[0]!)).toBeNull()
})

it('1분 넘게 새 위치가 없으면 끊긴 것으로 본다', () => {
  const at = (seconds: number) => freshness('2026-12-30T09:00:00+09:00', new Date(Date.parse('2026-12-30T09:00:00+09:00') + seconds * 1_000))
  expect(at(-3)).toEqual({ live: true, text: '방금' })
  expect(at(30)).toEqual({ live: true, text: '30초 전' })
  expect(at(60)).toEqual({ live: false, text: '1분 전' })
  expect(at(7_300)).toEqual({ live: false, text: '2시간 전' })
})
