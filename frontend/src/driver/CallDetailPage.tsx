import { sentenceLines } from '@/shared/ui/sentenceLines'
import { useState } from 'react'
import { Link, useParams } from 'react-router'
import { useCalls } from '@/features/calls'
import type { Call } from '@/shared/api/types'
import { Button } from '@/shared/ui/base/button'
import { CallCard } from '@/shared/ui/CallCard'
import { Loading, LoadFailed, StatePanel } from '@/shared/ui/StatePanel'
import { AcceptDialog } from './AcceptDialog'
import { CallRouteMap } from './CallRouteMap'
import { DriverPage } from './DriverLayout'

const back = <Link to="/driver/calls" className="inline-flex min-h-10 items-center font-semibold text-sign">콜 목록으로</Link>

/** DR02 콜 자세히 보기 */
export function CallDetailPage() {
  const { requestId } = useParams()
  const calls = useCalls()
  const [confirming, setConfirming] = useState<Call | null>(null)
  const call = calls.data?.find((item) => item.request_id === requestId)

  return (
    <DriverPage
      title="콜 자세히 보기"
      back={back}
      foot={call?.can_accept && <Button className="w-full" onClick={() => setConfirming(call)}>수락하기</Button>}
    >
      {calls.isPending && <Loading rows={1} />}
      {calls.isError && !calls.data && <LoadFailed message={calls.error.message} onRetry={() => void calls.refetch()} />}
      {calls.data && !call && (
        <StatePanel
          title="마감되었거나 찾을 수 없는 콜입니다"
          action={<Button asChild variant="outline" size="sm"><Link to="/driver/calls">콜 목록으로 돌아가기</Link></Button>}
        >
          다른 기사에게 배차되었거나 화주가 요청을 취소했을 수 있습니다.
        </StatePanel>
      )}
      {call && (
        <CallCard call={call}>
          {!call.can_accept && (
            <p className="rounded-lg bg-brake-tint px-3.5 py-3 text-[15px] text-[#7d1d0c] whitespace-pre-line">
              {sentenceLines(call.reasons.map((reason) => reason.message).join(' '))}
            </p>
          )}
        </CallCard>
      )}
      {call && <CallRouteMap call={call} />}
      {/* 목록에서 콜이 사라져도 보낸 요청의 결과를 받을 때까지 창을 유지한다. */}
      {confirming && <AcceptDialog call={confirming} closed={!call?.can_accept} onClose={() => setConfirming(null)} />}
    </DriverPage>
  )
}
