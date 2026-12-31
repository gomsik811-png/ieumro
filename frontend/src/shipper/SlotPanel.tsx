import { sentenceLines } from '@/shared/ui/sentenceLines'
import { useRef } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { fetchSlots, findMatching } from '@/features/recommendation'
import { ApiError } from '@/shared/api/error'
import type { ShipperRequest } from '@/shared/api/types'
import type { components } from '@/shared/api/schema'
import { newId } from '@/shared/state/format'
import { Button } from '@/shared/ui/base/button'
import { refetch } from '@/features/keys'

const reason: Record<string,string> = {
  ROUTE: '같은 방향 기사 없음', TYPE: '차종이 맞지 않음',
  CAPACITY: '중량 또는 부피가 적재 한도를 초과합니다. 화물을 나눌 수 있는지 확인해 주세요.',
  CARGO_DIMENSIONS: '화물의 크기 또는 수량이 적재함에 맞지 않습니다. 포장 후 치수와 수량을 확인해 주세요.',
  CARGO_PLACEMENT_REVIEW: '적층이나 복합 배치를 확인해야 합니다. 포장 치수와 수량을 확인해 주세요.',
  MISSING_DATA: '기사의 운행 정보나 차량 정보가 부족합니다.',
  OFF_DUTY: '콜 받기가 꺼져 있음', DISTANCE_LIMIT: '상차지에서 너무 멂',
  TOO_EARLY: '상차 시각까지 도착 불가', TOO_LATE: '근무 종료 또는 배송 마감 초과', OVERLAP: '다른 운행과 일정 겹침',
}
const clock = (iso: string) => new Intl.DateTimeFormat('ko-KR', {
  timeZone: 'Asia/Seoul', month:'numeric', day:'numeric', hour: '2-digit', minute:'2-digit', hour12:false,
}).format(new Date(iso))
type Slot = components['schemas']['Slot']
export function noCandidateReason(slot: Slot) {
  return slot.reason_codes[0] ? reason[slot.reason_codes[0]] ?? '조건 확인 필요' : '조회된 기사 없음'
}
type DriverRanking = components['schemas']['DriverRanking']
const rankingMethod: Record<DriverRanking['source'], string> = { MODEL: '추천 모델', SCORE: '기본 점수식', DISTANCE: '거리순' }

function Ranking({ ranking }: { ranking: DriverRanking }) {
  const { source, score, reasons, fallback_reason } = ranking
  const method = rankingMethod[source]
  if (!method) return null
  return (
    <div className="grid gap-1 rounded-lg bg-road/60 px-3 py-2 text-sm sm:col-span-2">
      <p className="flex flex-wrap items-baseline gap-x-3 font-semibold text-sign-deep">
        <span>1순위 기준 · {method}</span>
        {score !== null && Number.isFinite(score) && <span>
          {source === 'MODEL' ? '추천 지수' : '점수'} {score.toLocaleString('ko-KR', { maximumFractionDigits: 2 })}점
        </span>}
      </p>
      {fallback_reason && <p className="whitespace-pre-line">{sentenceLines(fallback_reason)}</p>}
      {reasons.length > 0 && <p className="text-sub">{reasons.join(' · ')}</p>}
    </div>
  )
}

export function SlotRows({ slots, choose, pausedPickup }: { slots: Slot[]; choose?: (pickup: string) => void; pausedPickup?: string }) {
  const modelUsed = slots.some((slot) => slot.eligible_count > 0 && slot.ranking?.source === 'MODEL')
  return (
    <>
      {modelUsed && <p className="text-sm text-sub whitespace-pre-line">
        추천 지수는 가상 기사 응답으로 학습한 모델의 점수입니다.{'\n'}배차 조건을 통과한 기사를 같은 공개 등급 안에서 비교합니다.{'\n'}같은 등급의 기사에게는 동시에 콜을 공개하며, 지수는 실제 수락률이나 배차 성공률이 아닙니다.
      </p>}
      <ul className="grid gap-2">
        {slots.map((slot) => (
          <li key={slot.pickup_at} className="grid gap-2 rounded-xl border border-road-line p-3 sm:grid-cols-[1fr_auto]">
            <p>상차 {clock(slot.pickup_at)} · 하차 {clock(slot.expected_unload_at)}</p>
            <p className="font-bold sm:col-start-1">적격 기사 {slot.eligible_count}명</p>
            {choose && slot.eligible_count > 0 && (!pausedPickup || Date.parse(pausedPickup) !== Date.parse(slot.pickup_at)) &&
              <Button type="button" size="sm" className="self-center sm:col-start-2 sm:row-span-2 sm:row-start-1"
                onClick={() => choose(slot.pickup_at)}>이 시각으로 찾기</Button>}
            {slot.eligible_count === 0 && <p className="text-sm text-sub whitespace-pre-line sm:col-span-2">
              {sentenceLines(noCandidateReason(slot))}
            </p>}
            {slot.eligible_count > 0 && slot.ranking && <Ranking ranking={slot.ranking} />}
          </li>
        ))}
      </ul>
    </>
  )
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
    if ((request.status === 'OFFERING' || paused) && !window.confirm('지금 보낸 추천 콜은 취소됩니다.\n시각을 바꿀까요?')) return
    matching.mutate(same ? undefined : pickup)
  }
  return <section className="mt-4 grid gap-3 rounded-xl bg-white p-4">
    <h2 className="text-lg font-bold">시간대별 배차 가능 기사</h2>
    {query.isPending ? <p>후보를 확인하는 중</p> : query.isError ? <p className="whitespace-pre-line" role="alert">{sentenceLines(query.error instanceof ApiError && query.error.code === 'TOO_MANY_SLOTS' ? '허용 시간이 너무 깁니다. 30분 간격으로 최대 96개 시각을 비교할 수 있도록 요청 조건을 수정해 주세요.' : '후보를 확인하지 못했습니다. 다시 시도해 주세요.')}</p> :
      <><p className="text-sm text-sub">확인 시각 {clock(query.data.evaluated_at)}</p><SlotRows slots={query.data.slots} choose={matching.isPending ? undefined : choose} pausedPickup={paused ? request.pickup_at : undefined}/></>}
    {matching.isError && <p className="whitespace-pre-line" role="alert">{sentenceLines(matching.error.message)}</p>}
    <div><Button variant="outline" size="sm" disabled={query.isFetching} onClick={() => void query.refetch()}>다시 확인하기</Button>
    {request.status !== 'OFFERING' && !paused && <Button size="sm" disabled={matching.isPending} onClick={() => matching.mutate(undefined)}>현재 시각으로 다시 찾기</Button>}</div>
  </section>
}
