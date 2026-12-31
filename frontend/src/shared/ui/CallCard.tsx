import type { ReactNode } from 'react'
import type { Call } from '@/shared/api/types'
import { CargoFare } from './CargoFare'
import { DayBar } from './DayBar'
import { DistanceLine } from './DistanceLine'
import { RouteSign } from './RouteSign'

/** 콜 한 건을 크게 보여 준다. 어디로, 언제까지, 무엇을 얼마에 순서로 읽는다. */
export function CallCard({ call, children }: { call: Call; children?: ReactNode }) {
  return (
    <article aria-label={`요청 ${call.request_id}`} className="rounded-2xl bg-white px-2 pt-2 pb-3.5">
      <RouteSign order={call} />
      <div className="grid gap-3 px-2 pt-3.5">
        <DayBar call={call} />
        <DistanceLine call={call} className="text-[15px] text-sub" />
        <div className="border-t border-road-line pt-3">
          <CargoFare order={call} capacityKg={call.fit?.capacity_kg} />
        </div>
        {children}
      </div>
    </article>
  )
}
