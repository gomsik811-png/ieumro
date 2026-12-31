import { sentenceLines } from '@/shared/ui/sentenceLines'
import { useEffect, useState, type ReactNode } from 'react'
import type { UseQueryResult } from '@tanstack/react-query'
import { serverNow } from '@/shared/api/clock'
import type { Order, Tracking } from '@/shared/api/types'
import { freshness, remainingKm, type Point } from '@/shared/state/route'
import { Loading, LoadFailed } from './StatePanel'
import { TripMap } from './TripMap'

/** 지도와 그 아래 한 줄. 화주와 기사가 같은 모양으로 본다. */
export function TrackingPanel({ tracking, order, waiting, children }: {
  tracking: UseQueryResult<Tracking>
  order: Pick<Order, 'origin' | 'destination'>
  /** 아직 받은 위치가 없을 때의 문구 */
  waiting: string
  children?: ReactNode
}) {
  // 새 위치가 끊기면 조회 결과가 그대로라 화면이 다시 그려지지 않는다. 지난 시간은 따로 센다.
  const [now, setNow] = useState(serverNow)
  useEffect(() => {
    const timer = setInterval(() => setNow(serverNow()), 1_000)
    return () => clearInterval(timer)
  }, [])
  const { position } = tracking.data ?? {}
  const path = (tracking.data?.path ?? []) as Point[]
  const truck: Point | null = position ? [position.lat, position.lon] : null
  const left = truck && remainingKm(path, truck)
  const fresh = position && freshness(position.recorded_at, now)

  return (
    <section className="grid gap-3 rounded-xl bg-white p-4">
      <h2 className="text-lg font-bold">운송 지도</h2>
      {tracking.data ? (
        <TripMap origin={order.origin} destination={order.destination} path={path} truck={truck} live={fresh?.live} />
      ) : tracking.isError ? (
        <LoadFailed message={tracking.error.message} onRetry={() => void tracking.refetch()} />
      ) : (
        <Loading rows={1} />
      )}
      {tracking.data && !fresh && <p className="text-[15px] text-sub whitespace-pre-line">{sentenceLines(waiting)}</p>}
      {fresh && (
        <p className="flex flex-wrap justify-between gap-x-4 text-[15px]">
          <b>{left === null ? '남은 거리를 알 수 없습니다' : `하차지까지 약 ${left < 1 ? '1km 미만' : `${Math.round(left)}km`}`}</b>
          <span className={fresh.live ? 'text-sub' : 'font-semibold text-brake'}>
            {fresh.live ? `${fresh.text} 위치` : `${fresh.text} 이후 새 위치가 없습니다`}
          </span>
        </p>
      )}
      {position?.simulated && <p className="text-sm text-sub">시연 주행으로 만든 가상 위치입니다.</p>}
      {children}
    </section>
  )
}
