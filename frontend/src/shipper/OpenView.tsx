import type { ShipperRequest } from '@/shared/api/types'
import type { ShipperView } from '@/shared/state/shipperView'
import { StatePanel } from '@/shared/ui/StatePanel'
import { CancelRequest } from './CancelRequest'
import { RequestFrame } from './Frame'
import { SlotPanel } from './SlotPanel'

/** SH04 직접 배차 화물이 콜 목록에 올라가 있는 동안 */
export function OpenView({ request, view }: { request: ShipperRequest; view: ShipperView }) {
  return (
    <RequestFrame request={request} step={view.step} title="기사가 수락하기를 기다리고 있습니다">
      <StatePanel title={request.dispatch_mode === 'AUTO' ? '추천 콜을 공개하고 있습니다' : '콜 목록에 올렸습니다'} action={<CancelRequest request={request} />}>
        기사가 수락하면 배차가 확정됩니다.{'\n'}진행 상태는 자동으로 갱신됩니다.
      </StatePanel>
      {request.dispatch_mode === 'AUTO' && <SlotPanel request={request} />}
    </RequestFrame>
  )
}
