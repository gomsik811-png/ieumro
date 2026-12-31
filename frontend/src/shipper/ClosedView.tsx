import { Link } from 'react-router'
import type { ShipperRequest } from '@/shared/api/types'
import type { ShipperView } from '@/shared/state/shipperView'
import { Button } from '@/shared/ui/base/button'
import { StatePanel } from '@/shared/ui/StatePanel'
import { RequestFrame } from './Frame'

/** SH10 취소한 요청 */
export function ClosedView({ request, view }: { request: ShipperRequest; view: ShipperView }) {
  return (
    <RequestFrame request={request} step={view.step} title="취소한 요청입니다">
      <StatePanel
        title="같은 조건으로 다시 등록할까요?"
        action={<Button asChild variant="outline" size="sm"><Link to="/shipper/requests/new" state={{ copy: request }}>같은 조건으로 등록</Link></Button>}
      >
        기존 화물 조건을 불러와 등록 화면을 엽니다.
      </StatePanel>
    </RequestFrame>
  )
}
