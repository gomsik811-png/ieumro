import { Link } from 'react-router'
import type { ShipperRequest } from '@/shared/api/types'
import type { ShipperView } from '@/shared/state/shipperView'
import { Button } from '@/shared/ui/base/button'
import { StatePanel } from '@/shared/ui/StatePanel'
import { CancelRequest } from './CancelRequest'
import { RequestFrame } from './Frame'
import { SlotPanel } from './SlotPanel'

const TEXT: Record<string, { title: string; body: string }> = {
  '상차 시각 지남': { title: '상차 시각이 지나 더 이상 기사를 찾지 않습니다', body: '시각을 바꿔 새로 등록해 주세요.' },
  '기사 찾기 전': {
    title: '자동 추천으로 기사를 찾을 수 있습니다',
    body: '시간대별 후보를 확인한 뒤 기사 찾기를 시작해 주세요.',
  },
  '확인 필요': { title: '배차를 보류했습니다', body: '조건을 바꿔 새로 등록해 주세요.' },
}

/** SH05 지금은 기사를 찾지 않는 요청 */
export function HoldView({ request, view }: { request: ShipperRequest; view: ShipperView }) {
  const pausedUntil = request.hold?.paused_until
  const text = pausedUntil ? { title: "추천 콜을 일시 보류했습니다", body: "응답 가능한 기사가 없습니다. 기존 콜은 원래 기한까지 보존되며 기사가 다시 켜면 유효한 콜만 자동 복원됩니다." } : TEXT[view.label]!
  return (
    <RequestFrame request={request} step={view.step} title={text.title}>
      <StatePanel
        title="다음에 할 수 있는 일"
        action={
          <div className="flex flex-wrap gap-2">
            <Button asChild size="sm"><Link to="/shipper/requests/new" state={{ copy: request }}>조건을 바꿔 새로 등록</Link></Button>
            <CancelRequest request={request} />
          </div>
        }
      >
        {text.body} 이 요청은 취소하기 전까지 목록에 남습니다.
        {pausedUntil && <span className="block">복원 대기 기한: {new Intl.DateTimeFormat("ko-KR", {timeZone:"Asia/Seoul",month:"numeric",day:"numeric",hour:"2-digit",minute:"2-digit",hour12:false}).format(new Date(pausedUntil))}</span>}
      </StatePanel>
      {request.dispatch_mode === 'AUTO' && <SlotPanel request={request} />}
    </RequestFrame>
  )
}
