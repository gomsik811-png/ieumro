import { cn } from 'cn'
import type { Order } from '@/shared/api/types'
import { km } from '@/shared/state/format'

type Props = {
  order: Pick<Order, 'origin' | 'destination' | 'route_km'>
  size?: 's' | 'm' | 'l'
  /** plain은 목록에서 고르지 않은 것, muted는 받을 수 없는 것 */
  tone?: 'solid' | 'plain' | 'muted'
  /** 거리를 아직 모를 때 대신 보여 줄 말 */
  waiting?: string
}

const TONE = {
  solid: { box: 'bg-sign text-white', line: 'border-white', label: 'bg-sign', arrow: 'border-l-white' },
  plain: { box: 'bg-white text-sign-deep', line: 'border-sign', label: 'bg-white', arrow: 'border-l-sign' },
  muted: { box: 'bg-asphalt text-white', line: 'border-white', label: 'bg-asphalt', arrow: 'border-l-white' },
}
const SIZE = {
  s: { box: 'rounded-lg p-[3px]', inner: 'rounded-md border px-2.5 py-[7px]', name: 'text-lg', way: 'text-sm' },
  m: { box: 'rounded-xl p-[5px]', inner: 'rounded-lg border-2 px-3.5 py-3', name: 'text-[25px]', way: 'text-sm' },
  l: { box: 'rounded-xl p-[5px]', inner: 'rounded-lg border-2 px-4 py-4 lg:px-5.5', name: 'text-[26px] lg:text-[34px]', way: 'text-[17px]' },
}

/** 고속도로 표지판 모양의 노선. 어디에서 어디로 가는지 가장 먼저 읽게 한다. */
export function RouteSign({ order, size = 'm', tone = 'solid', waiting }: Props) {
  const t = TONE[tone]
  const s = SIZE[size]
  const name = cn('leading-tight font-bold tracking-tight', s.name)
  return (
    <div className={cn('ui-route', `ui-route-${tone}`, t.box, s.box, tone === 'plain' && 'p-0')}>
      <div className={cn('grid grid-cols-[auto_1fr_auto] items-center gap-x-3', t.line, s.inner)}>
        <b className={name}>{order.origin.area}</b>
        <span className="relative flex h-7 items-center justify-center" aria-hidden>
          <span className={cn('absolute inset-x-0 right-[7px] top-1/2 border-t-[3px]', t.line)} />
          <span className={cn('absolute top-1/2 right-0 -translate-y-[35%] border-y-[7px] border-l-[11px] border-y-transparent', t.arrow)} />
          <span className={cn('relative px-1.5 font-semibold whitespace-nowrap', t.label, s.way)}>{order.route_km === null && waiting ? waiting : km(order.route_km)}</span>
        </span>
        <span className="sr-only">에서</span>
        <b className={cn(name, 'text-right')}>{order.destination.area}</b>
        {size !== 's' && (
          <span className="col-span-3 mt-0.5 flex justify-between gap-3 text-[13px] leading-snug text-[#e2f1ea] lg:text-sm">
            <span>{order.origin.name}</span>
            <span className="text-right">{order.destination.name}</span>
          </span>
        )}
      </div>
    </div>
  )
}
