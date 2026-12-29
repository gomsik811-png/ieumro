import { useState } from 'react'
import { useOutletContext } from 'react-router'
import { DEMO_DRIVE, useTracking, type DriveTracker } from '@/features/location'
import { useLocationConsent } from '@/features/locationConsent'
import type { Assignment } from '@/shared/api/types'
import { Button } from '@/shared/ui/base/button'
import { TrackingPanel } from '@/shared/ui/TrackingPanel'
import { LocationConsentDialog } from './LocationConsentDialog'

export function TripMapCard({ assignment }: { assignment: Assignment }) {
  const { problem, demo, setDemo } = useOutletContext<DriveTracker>()
  const tracking = useTracking(assignment.assignment_id)
  const consent = useLocationConsent()
  const [asking, setAsking] = useState(false)
  const refused = !demo && consent.data?.agreed_at === null
  const moving = assignment.status === 'IN_TRANSIT'
  return (
    <TrackingPanel
      tracking={tracking}
      order={assignment.request}
      waiting={refused ? '위치 제공에 동의하면 운송 중에 현재 위치를 화주에게 보여 줍니다.' : moving ? '현재 위치를 찾고 있습니다.' : '운송을 시작하면 현재 위치를 화주에게 보여 줍니다.'}
    >
      {moving && problem && <p role="alert" className="text-[15px] font-semibold text-brake">{problem}</p>}
      {moving && refused && <Button size="sm" variant="outline" onClick={() => setAsking(true)}>위치 제공에 동의하기</Button>}
      {asking && <LocationConsentDialog onClose={() => setAsking(false)} />}
      {moving && !refused && <p className="text-sm text-sub">운송 중에만, 이 화면이 열려 있는 동안 화주에게 위치를 보냅니다.</p>}
      {moving && DEMO_DRIVE && (
        <Button variant="outline" size="sm" onClick={() => setDemo(!demo)}>{demo ? '실제 GPS로 바꾸기' : '시연 주행 시작'}</Button>
      )}
    </TrackingPanel>
  )
}
