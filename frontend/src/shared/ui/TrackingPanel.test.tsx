import type { UseQueryResult } from '@tanstack/react-query'
import { cleanup, render, screen } from '@testing-library/react'
import { afterEach, expect, it } from 'vitest'
import { HUBS } from '@/mocks/db'
import type { Tracking } from '@/shared/api/types'
import { TrackingPanel } from './TrackingPanel'

afterEach(cleanup)

it('조회 결과가 그대로여도 1분이 지나면 위치가 끊겼다고 알린다', async () => {
  const recorded_at = new Date(Date.now() - 58_000).toISOString()
  const data: Tracking = { status: 'IN_TRANSIT', path: [], position: { lat: 37.17, lon: 127.1, recorded_at, simulated: false }, sharing: true, loading_gap_km: null }
  render(<TrackingPanel tracking={{ data } as UseQueryResult<Tracking>} order={{ origin: HUBS[0]!, destination: HUBS[1]! }} waiting="" />)
  expect(screen.getByText('58초 전 위치')).toBeTruthy()
  expect(await screen.findByText('1분 전 이후 새 위치가 없습니다', {}, { timeout: 4_000 })).toBeTruthy()
})
