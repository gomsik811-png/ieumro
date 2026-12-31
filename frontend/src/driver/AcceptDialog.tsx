import { sentenceLines } from '@/shared/ui/sentenceLines'
import { useRef } from 'react'
import { useAcceptCall } from '@/features/calls'
import { useConnection } from '@/features/connection'
import type { Call } from '@/shared/api/types'
import { clock, dayClock, kg, vehicleType, won } from '@/shared/state/format'
import { AlertDialog, AlertDialogContent, AlertDialogDescription, AlertDialogTitle } from '@/shared/ui/base/alert-dialog'
import { Button } from '@/shared/ui/base/button'
import { FactList } from '@/shared/ui/FactList'
import { RouteSign } from '@/shared/ui/RouteSign'

/** DR03 수락 확인 창. 조건은 서버가 다시 검사한다. */
export function AcceptDialog({ call, closed, onClose }: { call: Call; closed: boolean; onClose: () => void }) {
  const accept = useAcceptCall()
  const { online } = useConnection()
  // 버튼이 잠긴 모습으로 바뀌기 전에 다시 눌려도 한 번만 보낸다. 실패하면 이 창을 떠나므로 되돌리지 않는다.
  const sent = useRef(false)
  const confirm = () => {
    if (sent.current) return
    sent.current = true
    accept.mutate(call.request_id)
  }
  // 첫 요청의 답을 받지 못해 다시 보내는 중이면 실패로 보이지 않게 한다.
  const checking = accept.isPending && accept.failureCount > 0
  // 창을 연 사이 다른 기사가 수락했거나 화주가 취소했다.
  const gone = closed && accept.isIdle

  return (
    <AlertDialog open onOpenChange={(open) => !open && !accept.isPending && onClose()}>
      <AlertDialogContent>
        <AlertDialogTitle className="mb-3 text-[21px] font-bold tracking-tight">이 조건으로 운송할까요?</AlertDialogTitle>
        <RouteSign order={call} size="s" />
        <FactList
          className="mt-2.5 mb-3.5"
          facts={[
            ...(call.fit?.depart_at ? [{ label: '출발', value: `${clock(call.fit.depart_at)}까지 출발해야 합니다` }] : []),
            { label: '상차', value: dayClock(call.pickup_at) },
            { label: '화물', value: `${vehicleType(call.required_type)} ${call.cargo_category} ${kg(call.weight_kg)}` },
            { label: '운임', value: won(call.fare_krw), strong: true },
          ]}
        />
        <AlertDialogDescription className="mb-3 text-sm text-sub whitespace-pre-line" aria-live="polite">
          {sentenceLines(checking
            ? '수락 결과를 확인하고 있습니다. 잠시만 기다려 주세요.'
            : gone
              ? '이미 마감된 콜입니다. 콜 목록에서 다른 화물을 확인해 주세요.'
              : '수락하면 배차가 확정되고 계약서가 발급됩니다. 운행 시간이 겹치는 콜은 수락할 수 없습니다.')}
        </AlertDialogDescription>
        <div className="grid grid-cols-[96px_1fr] gap-2">
          <Button variant="outline" disabled={accept.isPending} onClick={onClose}>닫기</Button>
          <Button disabled={accept.isPending || gone || !online} onClick={confirm}>
            {checking ? '확인하는 중' : accept.isPending ? '수락하는 중' : '수락 확정'}
          </Button>
        </div>
      </AlertDialogContent>
    </AlertDialog>
  )
}
