import { useTracking } from '@/features/location'
import type { ShipperRequest } from '@/shared/api/types'
import { km } from '@/shared/state/format'
import { TrackingPanel } from '@/shared/ui/TrackingPanel'

/** 거점의 대표 좌표와 GPS 오차를 고려해 이 거리까지는 상차지로 본다. */
const NEAR_KM = 1

export function TransitMap({ request }: { request: ShipperRequest }) {
  const tracking = useTracking(request.assignment!.assignment_id)
  const gap = tracking.data?.loading_gap_km ?? null
  const waiting =
    request.status !== 'IN_TRANSIT' ? '운송을 시작하면 기사의 현재 위치가 나옵니다.'
    : tracking.data?.sharing === false ? '이 운송은 현재 위치를 제공하지 않습니다.'
    : '기사의 위치를 기다리고 있습니다.'
  return (
    <TrackingPanel tracking={tracking} order={request} waiting={waiting}>
      {gap !== null && (gap <= NEAR_KM
        ? <p className="text-[15px] text-sub">상차지 근처에서 상차를 완료했습니다.</p>
        : <p className="text-[15px] font-semibold text-brake">상차지에서 약 {km(gap)} 떨어진 곳에서 상차 완료를 눌렀습니다.</p>)}
    </TrackingPanel>
  )
}
