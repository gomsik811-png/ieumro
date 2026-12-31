import { useEffect } from 'react'
import { useQuery } from '@tanstack/react-query'
import type { ShipperRequest } from '@/shared/api/types'
import { fetchSlots } from './recommendation'

/**
 * 보류된 요청의 시각별 후보 수. SlotPanel과 같은 이름으로 조회해 결과를 함께 쓴다.
 * 요청 상세는 5초마다 보류 상태를 다시 받는다. 그 값이 달라졌을 때만 후보 수도 다시 조회해
 * 기사가 새로 생기면 안내와 시간대 표가 함께 바뀌게 한다.
 */
export function useWaitingSlots(request: ShipperRequest) {
  const enabled = request.dispatch_mode === 'AUTO'
  const query = useQuery({
    queryKey: ['requests', request.request_id, 'slots', request.revision],
    queryFn: () => fetchSlots(request.request_id),
    enabled,
  })
  const { refetch } = query
  const state = JSON.stringify([request.hold?.available_slot_count, request.hold?.reason_codes])
  useEffect(() => {
    if (enabled) void refetch({ cancelRefetch: false })
  }, [enabled, state, refetch])
  return query
}
