import type { Call } from '@/shared/api/types'
import { duration, km } from '@/shared/state/format'

/** 수락하기 전에 볼 거리. 상차지까지의 거리를 모르면(이 구간의 일정이 없음) 운송 거리만 보여 준다. */
export function DistanceLine({ call, className }: { call: Pick<Call, 'fit' | 'pickup_at' | 'route_km'>; className?: string }) {
  const { fit, pickup_at, route_km } = call
  const approach = fit?.depart_at ? Math.round((Date.parse(pickup_at) - Date.parse(fit.depart_at)) / 60_000) : null
  return (
    <p className={className}>
      {fit?.deadhead_km != null && <>상차지까지 <b className="font-semibold text-ink">{km(Number(fit.deadhead_km))}</b>{approach !== null && `, 약 ${duration(approach)}`} · </>}
      운송 <b className="font-semibold text-ink">{km(route_km)}</b>
    </p>
  )
}
