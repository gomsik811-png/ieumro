import { Link } from 'react-router'
import type { ShipperRequest } from '@/shared/api/types'
import type { ShipperView } from '@/shared/state/shipperView'
import { Button } from '@/shared/ui/base/button'
import { StatePanel } from '@/shared/ui/StatePanel'
import { CancelRequest } from './CancelRequest'
import { RequestFrame } from './Frame'

const TEXT: Record<string, { title: string; body: string }> = {
  '상차 시각 지남': { title: '상차 시각이 지나 더 이상 기사를 찾지 않습니다', body: '시각을 바꿔 새로 등록해 주세요.' },
  '기사 찾기 전': {
    title: '자동 추천으로 기사를 찾는 기능을 준비하고 있습니다',
    body: '지금은 직접 배차로 등록하면 기사가 콜 목록에서 보고 수락할 수 있습니다.',
  },
  '확인 필요': { title: '배차를 보류했습니다', body: '조건을 바꿔 새로 등록해 주세요.' },
}

/** SH05 지금은 기사를 찾지 않는 요청 */
export function HoldView({ request, view }: { request: ShipperRequest; view: ShipperView }) {
  const text = TEXT[view.label]!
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
      </StatePanel>
    </RequestFrame>
  )
}
