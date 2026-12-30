import { useRef } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { fetchSlots, findMatching } from '@/features/recommendation'
import type { ShipperRequest } from '@/shared/api/types'
import type { components } from '@/shared/api/schema'
import { newId } from '@/shared/state/format'
import { Button } from '@/shared/ui/base/button'
import { refetch } from '@/features/keys'

const reason: Record<string,string> = {
  ROUTE: '같은 방향 기사 없음', TYPE: '차종이 맞지 않음',
  CAPACITY: '중량이나 부피가 적재 한도를 넘습니다. 짐을 나눌 수 있는지 확인해 주세요.',
  CARGO_DIMENSIONS: '화물 한 개가 적재함보다 큽니다. 포장 후 가로·세로·높이를 확인해 주세요.',
  MISSING_DATA: '기사의 운행 정보나 차량 정보가 부족합니다.',
  OFF_DUTY: '콜 받기가 꺼져 있음', DISTANCE_LIMIT: '상차지에서 너무 멂',
  TOO_EARLY: '상차 시각까지 도착 불가', TOO_LATE: '하차 완료 시각 조건 불충족', OVERLAP: '다른 운행과 일정 겹침',
}
const clock = (iso: string) => new Intl.DateTimeFormat('ko-KR', {
  timeZone: 'Asia/Seoul', month:'numeric', day:'numeric', hour: '2-digit', minute:'2-digit', hour12:false,
}).format(new Date(iso))
export function SlotRows({ slots, choose, pausedPickup }: { slots: components['schemas']['Slot'][]; choose?: (pickup: string) => void; pausedPickup?: string }) {
  return <ul className="grid gap-2">
    {slots.map(slot => <li key={slot.pickup_at} className="rounded-lg border border-road-line p-3">
      <p>상차 {clock(slot.pickup_at)} · 하차 {clock(slot.expected_unload_at)}</p>
      <p className="font-bold">적격 기사 {slot.eligible_count}명</p>
      {slot.eligible_count === 0 && <p className="text-sm text-sub">{slot.reason_codes[0] ? reason[slot.reason_codes[0]] ?? '조건 확인 필요' : '조회된 기사 없음'}</p>}
      {choose && slot.eligible_count > 0 && (!pausedPickup || Date.parse(pausedPickup) !== Date.parse(slot.pickup_at)) && <Button type="button" size="sm" onClick={() => choose(slot.pickup_at)}>이 시각으로 찾기</Button>}
    </li>)}
  </ul>
}
export function SlotPanel({request}: {request: ShipperRequest}) {
  const client = useQueryClient()
  const retry = useRef<{key: string; id: string} | null>(null)
  const query = useQuery({queryKey:['requests',request.request_id,'slots',request.revision],
    queryFn: () => fetchSlots(request.request_id),
  })
  const matching = useMutation({mutationFn: (pickup?: string) => {
    const key = JSON.stringify([request.revision,pickup])
    if (retry.current?.key !== key) retry.current = {key,id:newId()}
    return findMatching(request.request_id,{expected_revision:request.revision, ...(pickup && {pickup_at:pickup}), submission_id:retry.current.id})
  }, onSuccess: () => { retry.current = null; return refetch(client,'requests') }})
  const paused = Boolean(request.hold?.paused_until)
  const choose = (pickup: string) => {
    const same = Date.parse(pickup) === Date.parse(request.pickup_at)
    if (same && (request.status === 'OFFERING' || paused)) return
    if ((request.status === 'OFFERING' || paused) && !window.confirm('지금 보낸 추천 콜은 취소됩니다. 시각을 바꿀까요?')) return
    matching.mutate(same ? undefined : pickup)
  }
  return <section className="mt-4 grid gap-3 rounded-xl bg-white p-4">
    <h2 className="text-lg font-bold">시간대별 배차 가능 기사</h2>
    {query.isPending ? <p>후보를 확인하는 중</p> : query.isError ? <p role="alert">후보를 확인하지 못했습니다. 다시 시도해 주세요.</p> :
      <><p className="text-sm text-sub">확인 시각 {clock(query.data.evaluated_at)}</p><SlotRows slots={query.data.slots} choose={matching.isPending ? undefined : choose} pausedPickup={paused ? request.pickup_at : undefined}/></>}
    {matching.isError && <p role="alert">{matching.error.message}</p>}
    <div><Button variant="outline" size="sm" disabled={query.isFetching} onClick={() => void query.refetch()}>다시 확인하기</Button>
    {request.status !== 'OFFERING' && !paused && <Button size="sm" disabled={matching.isPending} onClick={() => matching.mutate(undefined)}>현재 시각으로 다시 찾기</Button>}</div>
  </section>
}
