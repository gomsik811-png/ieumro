import { useTracking } from '@/features/location'
import type { ShipperRequest } from '@/shared/api/types'
import { TrackingPanel } from '@/shared/ui/TrackingPanel'

export function TransitMap({ request }: { request: ShipperRequest }) {
  const tracking = useTracking(request.assignment!.assignment_id)
  return (
    <TrackingPanel
      tracking={tracking}
      order={request}
      waiting={request.status === 'IN_TRANSIT' ? '기사의 위치를 기다리고 있습니다.' : '운송을 시작하면 기사의 현재 위치가 나옵니다.'}
    />
  )
}
