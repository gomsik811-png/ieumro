import { useHubPath } from '@/features/calls'
import type { Call } from '@/shared/api/types'
import type { Point } from '@/shared/state/route'
import { TripMap } from '@/shared/ui/TripMap'

/** 수락하기 전에 보는 상차지, 하차지, 도로 경로. 경로를 받지 못해도 두 곳은 표시한다. */
export function CallRouteMap({ call }: { call: Call }) {
  const { origin, destination } = call
  const route = useHubPath(origin.hub_id, destination.hub_id, !call.by_address)
  const path = (route.data?.path ?? []) as Point[]
  return (
    <section className="grid gap-3 rounded-xl bg-white p-4">
      <h2 className="text-lg font-bold">가는 길</h2>
      <TripMap
        origin={origin}
        destination={destination}
        path={path}
        truck={null}
        name="가는 길 지도"
        failure="지도를 불러오지 못했습니다. 콜 수락 가능 여부는 배차 조건에 따라 결정됩니다."
      />
      {call.by_address && <p className="text-[15px] text-sub whitespace-pre-line">배차 전에는 대략적인 위치만 표시합니다.{'\n'}배차가 확정되면 정확한 주소와 도로 경로를 확인할 수 있습니다.</p>}
      {!route.isPending && path.length === 0 && (
        <p className="text-[15px] text-sub">도로 경로를 확인할 수 없어 상차지와 하차지만 표시합니다.</p>
      )}
    </section>
  )
}
