import { sentenceLines } from '@/shared/ui/sentenceLines'
import { Link } from 'react-router'
import { useConnection } from '@/features/connection'
import { useWaitForDriver } from '@/features/requests'
import { useWaitingSlots } from '@/features/slots'
import { serverNow } from '@/shared/api/clock'
import type { ShipperRequest } from '@/shared/api/types'
import { dayClock } from '@/shared/state/format'
import { holdAdvice, holdCopy, type HoldAction } from '@/shared/state/holdAdvice'
import type { ShipperView } from '@/shared/state/shipperView'
import { Button } from '@/shared/ui/base/button'
import { CancelRequest } from './CancelRequest'
import { RequestFrame } from './Frame'
import { SlotPanel } from './SlotPanel'

const ACTIONS: Record<HoldAction, { label: string; effect: string }> = {
  board: { label: '콜 목록에 올려 기다리기', effect: '직접 배차로 다시 등록합니다. 상차 시각까지 콜 목록에 표시되며, 조건에 맞는 기사가 바로 수락할 수 있습니다.' },
  later: { label: '허용 시각을 늦춰 새로 등록', effect: '"최종 상차 허용 시각"을 2시간 늦춘 등록 화면을 엽니다. 등록하기 전에 고칠 수 있습니다.' },
  edit: { label: '조건을 바꿔 새로 등록', effect: '현재 화물 조건을 불러와 등록 화면을 엽니다.' },
}

/** SH03 시간대 비교와 SH05 배차 보류. 막힌 이유와 함께, 그 이유에 맞는 다음 할 일을 보여 준다. */
export function HoldView({ request, view }: { request: ShipperRequest; view: ShipperView }) {
  const slots = useWaitingSlots(request)
  const current = slots.data?.slots.find((slot) => Date.parse(slot.pickup_at) === Date.parse(request.pickup_at))
  const advice = holdAdvice(request, serverNow(), current?.eligible_count)
  const { hold } = request
  const waiting = request.status === 'ON_HOLD' && !hold?.paused_until && Date.parse(request.pickup_at) > serverNow().getTime()

  return (
    <RequestFrame request={request} step={view.step} title={advice.title}>
      <section className="rounded-xl bg-white p-5" aria-labelledby="hold-title">
        <h2 id="hold-title" className="text-lg font-bold">다음에 할 수 있는 일</h2>
        {advice.reason && (
          <p className="mt-2 rounded-[10px] bg-brake-tint px-3.5 py-3 text-[15px] font-medium text-[#7d1d0c]">
            <span className="font-bold">주요 배차 보류 사유:</span> {advice.reason}
          </p>
        )}
        <p className="mt-2 text-[15px] text-sub whitespace-pre-line">{sentenceLines(advice.body)}</p>
        {hold?.paused_until && <p className="text-[15px] text-sub">복원 대기 기한: {dayClock(hold.paused_until)}</p>}
        {waiting && request.dispatch_mode === 'AUTO' && <WaitForDriver request={request} />}
        <ul className="mt-3 grid gap-2.5">
          {advice.actions.map((action, index) => (
            <li key={action} className="grid gap-2 rounded-[10px] border border-road-line px-3.5 py-3 sm:grid-cols-[1fr_auto] sm:items-center">
              <p id={`hold-${action}`} className="text-[15px] text-sub whitespace-pre-line">{sentenceLines(ACTIONS[action].effect)}</p>
              <Button asChild size="sm" variant={index === 0 && !advice.findBelow ? 'default' : 'outline'}>
                <Link to="/shipper/requests/new" state={{ copy: holdCopy(request, action) }} aria-describedby={`hold-${action}`}>{ACTIONS[action].label}</Link>
              </Button>
            </li>
          ))}
        </ul>
        <div className="mt-3 flex flex-wrap items-center justify-between gap-2">
          <p className="min-w-0 flex-1 basis-60 text-sm text-sub whitespace-pre-line">
            {waiting && !request.waiting && '이 화면을 열어 두면 5초마다 다시 확인하고, 가능한 기사가 생기면 안내가 바뀝니다.\n'}
            새로 등록해도 이 요청은 취소하기 전까지 목록에 남습니다.
          </p>
          <CancelRequest request={request} />
        </div>
      </section>
      {request.dispatch_mode === 'AUTO' && <SlotPanel request={request} />}
    </RequestFrame>
  )
}

/** 배차가 보류된 동안 서버가 새 기사를 찾게 맡긴다. 상차 시각은 바꾸지 않는다. */
function WaitForDriver({ request }: { request: ShipperRequest }) {
  const change = useWaitForDriver(request.request_id)
  const { online } = useConnection()
  return (
    <div className="mt-3 grid gap-2 rounded-[10px] border-[1.5px] border-sign px-3.5 py-3 sm:grid-cols-[1fr_auto] sm:items-center">
      <p id="wait-help" className="text-[15px] text-sub whitespace-pre-line" aria-live="polite">
        {request.waiting
          ? <><b className="text-sign-deep">기사를 기다리고 있습니다.</b>{'\n'}{dayClock(request.pickup_at)} 상차에 맞는 기사가 생기면 자동으로 추천 콜을 보냅니다.{'\n'}화면을 닫아도 됩니다.</>
          : `지금 조건 그대로 기다립니다.\n${dayClock(request.pickup_at)} 상차에 맞는 기사가 생기면 자동으로 추천 콜을 보냅니다.`}
      </p>
      <Button size="sm" variant="outline" aria-describedby="wait-help" disabled={change.isPending || !online} onClick={() => change.mutate(!request.waiting)}>
        {request.waiting ? '그만 기다리기' : '기사 기다리기'}
      </Button>
    </div>
  )
}
