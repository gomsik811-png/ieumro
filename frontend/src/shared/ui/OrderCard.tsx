import { sentenceLines } from '@/shared/ui/sentenceLines'
import { cn } from 'cn'
import { Link } from 'react-router'
import type { Call } from '@/shared/api/types'
import { clock, duration, kg, won } from '@/shared/state/format'
import { VehicleBadge } from './CargoFare'
import { DistanceLine } from './DistanceLine'
import { RouteSign } from './RouteSign'

/** 콜 목록의 작은 카드. 받을 수 없으면 서버가 준 이유를 보여 주고 누를 수 없다. */
export function OrderCard({ call, to }: { call: Call; to: string }) {
  const { fit } = call
  const body = (
    <>
      <RouteSign order={call} size="s" tone={call.can_accept ? 'plain' : 'muted'} />
      <span className="flex items-baseline justify-between gap-2 px-2 pt-2 text-[15px]">
        <span>
          <b className="font-bold">{clock(call.pickup_at)}</b> 상차
          {fit && <>, <b className="font-bold">{clock(fit.expected_unload_at)}</b> 하차</>}
        </span>
        <b className="text-xl font-bold tracking-tight whitespace-nowrap">{won(call.fare_krw)}</b>
      </span>
      <DistanceLine call={call} className="px-2 pt-1 text-sm text-sub" />
      <span className="flex items-center justify-between gap-2 px-2 pt-1 pb-1.5 text-sm text-sub">
        <span className="whitespace-nowrap"><VehicleBadge type={call.required_type} />{kg(call.weight_kg)}</span>
        {call.can_accept
          ? fit && <span className={cn(fit.remaining_min < 30 && 'font-semibold text-brake')}>근무 종료까지 {duration(fit.remaining_min)} 여유</span>
          : <span className="text-right font-semibold text-brake whitespace-pre-line">{sentenceLines(call.reasons.map((reason) => reason.message).join(' '))}</span>}
      </span>
    </>
  )
  const box = 'ui-order-card block w-full rounded-xl bg-white p-1.5'
  return call.can_accept
    ? <Link to={to} aria-label={`요청 ${call.request_id} 자세히 보기`} className={cn(box, 'hover:outline-2 hover:outline-sign')}>{body}</Link>
    : <article aria-label={`요청 ${call.request_id}, 받을 수 없음`} className={box}>{body}</article>
}
