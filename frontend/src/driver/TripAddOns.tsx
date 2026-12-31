import { sentenceLines } from '@/shared/ui/sentenceLines'
import { useEffect, useState } from 'react'
import { Link } from 'react-router'
import { canAnswer, hasConsistentCost, useAddOns, type AddOnOffer, type Answer } from '@/features/addOns'
import { useConnection } from '@/features/connection'
import { useMe } from '@/features/session'
import { serverNow } from '@/shared/api/clock'
import { ApiError, isNoReply } from '@/shared/api/error'
import type { Assignment } from '@/shared/api/types'
import { dayClock, duration, kg, newId, won } from '@/shared/state/format'
import { Button } from '@/shared/ui/base/button'
import { NativeSelect } from '@/shared/ui/base/input'
import { ConfirmDialog } from '@/shared/ui/ConfirmDialog'
import { FactList } from '@/shared/ui/FactList'
import { RouteSign } from '@/shared/ui/RouteSign'
import { LoadFailed } from '@/shared/ui/StatePanel'

const tripLabel = ({ request }: Assignment) =>
  `${dayClock(request.pickup_at)} · ${request.origin.area} → ${request.destination.area} · ${request.request_id}`

/** 운행별로 모두 모은 뒤 상차 여부를 검사한다. 먼저 상차한 계약만 빼면 같은 운행이 다시 노출된다. */
function pendingTrips(assignments: Assignment[]) {
  const groups = new Map<string, Assignment[]>()
  for (const assignment of assignments) {
    const id = assignment.trip_id
    if (!id) continue
    const rows = groups.get(id)
    if (rows) rows.push(assignment)
    else groups.set(id, [assignment])
  }
  return [...groups.values()].filter((rows) => rows.every((a) => a.status === 'ASSIGNED' && !a.loaded_at))
}

/** 같은 운행에 계약이 여러 건이어도 제안은 운행당 한 번만 조회한다. */
export function TripAddOns({ assignments }: { assignments: Assignment[] }) {
  const me = useMe()
  const [selected, setSelected] = useState('')
  const trips = pendingTrips(assignments)
  const current = trips.find((rows) => rows[0]?.trip_id === selected) ?? trips[0]
  const first = current?.[0]
  if (!first || !me.data) return null
  const blocked = current.some((a) => !a.request.allow_consolidation)
    ? '혼적을 허용하지 않은 화물이 있어 이 운행에는 추가로 실을 수 없습니다.'
    : me.data.approval_status !== 'APPROVED' ? '승인된 기사만 혼적 제안을 받을 수 있습니다.'
    : !me.data.accepting_calls ? '콜 받기를 켜면 혼적 제안을 확인할 수 있습니다.' : null

  return (
    <section aria-label="혼적 제안" className="grid min-w-0 gap-2.5 rounded-xl bg-white p-4 text-[15px]">
      <h2 className="text-lg font-bold">혼적 제안</h2>
      {trips.length > 1 ? (
        <NativeSelect aria-label="혼적할 운행" value={first.trip_id} onChange={(e) => setSelected(e.target.value)}>
          {trips.map(([a]) => a && <option key={a.trip_id} value={a.trip_id}>{tripLabel(a)}</option>)}
        </NativeSelect>
      ) : <p className="text-sub">{tripLabel(first)}</p>}
      {blocked ? <p className="text-sub">{blocked}</p> : <Offers key={first.trip_id} tripId={first.trip_id} />}
    </section>
  )
}

function Offers({ tripId }: { tripId: string }) {
  const { offers, search, answer } = useAddOns(tripId)
  const { online } = useConnection()
  const rows = (offers.data ?? []).filter((offer) => !answer.isSuccess || answer.variables.offer.offer_id !== offer.offer_id)
  const busy = !online || search.isPending || answer.isPending
  const result = answer.data
  const searched = search.isSuccess || rows.length > 0 || !answer.isIdle

  if (offers.isPending) return <p role="status">기존 제안을 확인하고 있습니다.</p>

  return (
    <>
      {offers.isError && <LoadFailed message={offers.error.message} onRetry={() => void offers.refetch()} />}
      {!offers.isError && rows.length > 0 && <p className="text-sub">예상 추가 순수익이 큰 순서입니다.<br />다시 찾으면 앞서 받은 제안이 마감됩니다.</p>}
      <Button variant="outline" disabled={busy || offers.isError} onClick={() => { answer.reset(); search.mutate(newId()) }}>
        {search.isPending ? '찾는 중' : searched ? '다시 찾기' : '함께 실을 화물 찾기'}
      </Button>
      {search.isError && <p role="alert" className="text-brake whitespace-pre-line">{sentenceLines(search.error.message)}</p>}
      {answer.isPending && <p role="status">응답을 보내고 있습니다.</p>}
      {answer.isError && (
        <p role="alert" className="text-brake whitespace-pre-line">
          {sentenceLines(isNoReply(answer.error) ? '응답 결과를 확인하지 못했습니다. 내 운송에서 배차 여부를 확인해 주세요.' : answer.error.message)}
          {answer.error instanceof ApiError && answer.error.code === 'INELIGIBLE' && '\n혼적 제안을 다시 찾아 주세요.'}
        </p>
      )}
      {result && ('assignment_id' in result ? (
        <div role="status" className="grid gap-2 rounded-xl bg-sign-tint p-3 text-sign-deep">
          <strong className="whitespace-pre-line">혼적이 확정되었습니다.{'\n'}추가 계약서를 확인해 주세요.</strong>
          <Button asChild variant="outline" size="sm">
            <Link to={`/driver/assignments/${result.assignment_id}/contract`}>추가 계약서 보기</Link>
          </Button>
        </div>
      ) : <p role="status">혼적 제안을 거절했습니다.</p>)}
      {!offers.isError && search.isSuccess && !rows.length && answer.isIdle && (
        <p role="status">{search.data.offer_count === 0 ? '지금 함께 실을 수 있는 제안이 없습니다.' : '혼적 제안이 마감되었습니다.'}</p>
      )}
      {!offers.isError && !search.isPending && rows.map((offer) => (
        <AddOnCard key={offer.offer_id} offer={offer} disabled={busy}
          onAnswer={(response) => answer.mutate({ offer, response })} />
      ))}
    </>
  )
}

function emptyTime(minutes: number | null) {
  if (minutes == null) return '비교 자료 없음'
  if (minutes === 0) return '변동 없음'
  return `${duration(Math.abs(minutes))} ${minutes < 0 ? '감소' : '증가'}`
}

function AddOnCard({ offer, disabled, onAnswer }: { offer: AddOnOffer; disabled: boolean; onAnswer: (response: Answer) => void }) {
  const [now, setNow] = useState(serverNow)
  useEffect(() => {
    const timer = setInterval(() => setNow(serverNow()), 1_000)
    return () => clearInterval(timer)
  }, [])
  if (!canAnswer(offer, now)) return <p className="whitespace-pre-line" role="status">혼적 제안이 마감되었습니다.{'\n'}다시 찾아 주세요.</p>

  const { add_on: extra, fit } = offer
  const { additional_cost_krw: cost, additional_profit_krw: profit, operating_costs: parts } = extra
  if (!hasConsistentCost(offer)) return <p className="whitespace-pre-line" role="alert">운임 또는 추가 운행비를 확인할 수 없습니다.{'\n'}혼적 제안을 다시 찾아 주세요.</p>
  const warning = profit < 0 ? '예상 손실이 발생합니다.' : profit === 0 ? '추가로 남는 수익이 없습니다.' : ''
  const costTime = extra.cost_calculated_at && Number.isFinite(Date.parse(extra.cost_calculated_at)) ? dayClock(extra.cost_calculated_at) : null
  const unknown = !extra.cost_source?.trim() || extra.cost_source === 'UNKNOWN' || !costTime

  return (
    <article className="grid gap-2.5 border-t border-road-line pt-3">
      <RouteSign order={offer} size="s" />
      <p className="flex flex-wrap justify-between gap-x-2">
        <b>{offer.cargo_category} · {kg(offer.weight_kg)}</b>
        <span className="text-sub">요청 {offer.request_id}</span>
      </p>
      <div className="rounded-xl bg-sign-tint px-3 py-2 text-sign-deep">
        <div className="flex flex-wrap items-baseline justify-between gap-x-2 font-bold">
          <span>예상 추가 순수익</span>
          <b className={warning ? 'text-2xl text-brake' : 'text-2xl'}>{won(profit)}</b>
        </div>
        <p className="mt-1 text-sm">추가 운임 {won(offer.fare_krw)} − 추가 운행비 {won(cost)}</p>
        {warning && <p className="font-bold text-brake">{warning}</p>}
      </div>
      <p className="text-sm text-sub whitespace-pre-line">{unknown ? '비용 근거가 없어 다시 찾아야 수락할 수 있습니다.' :
        extra.cost_source === 'DEMO' ? '시연용 고정 운행비를 적용했습니다.' : '예상 운행비를 적용했습니다.'}{'\n'}실제 정산액과 다를 수 있습니다.</p>
      <div>
        <p>상차 {dayClock(extra.load_at)} · 하차 {dayClock(fit.expected_unload_at)}</p>
        <p>운행 종료 {dayClock(extra.trip_ends_at)} · {duration(extra.detour_min)} 추가</p>
        <p>기존 화물 마감 여유 최소 {duration(extra.delivery_slack_min)}</p>
      </div>
      <details className="rounded-lg border border-road-line px-3 text-sm">
        <summary className="cursor-pointer py-3 font-semibold">비용 근거와 구간별 적재량</summary>
        <FactList facts={[
          ...(parts ? [
            { label: '추가 유류비', value: won(parts.fuel_krw) },
            { label: '추가 통행료', value: won(parts.toll_krw) },
            { label: '기타 운행비', value: won(parts.other_krw) },
          ] : [{ label: '운행비', value: '총액만 제공' }]),
          { label: '산정 시각', value: costTime ?? '확인 필요' },
          { label: '공차 주행', value: emptyTime(extra.empty_delta_min) },
          { label: '근무 종료', value: `${dayClock(fit.work_ends_at)} · ${duration(fit.remaining_min)} 여유` },
        ]} />
        <p className="my-2 text-sub">화주 승인 추가비와 중개 수수료는 계산에 포함하지 않습니다.</p>
        <b>적재 전 → 후 · 한도 {kg(fit.capacity_kg)}</b>
        <ol className="mb-3">
          {extra.segments.map((segment, i) => <li key={i} className="mt-1.5">
            {segment.from_hub} → {segment.to_hub}<br />
            {kg(segment.before_weight_kg)} → {kg(segment.after_weight_kg)}
          </li>)}
        </ol>
      </details>
      <p className="text-sm font-medium">응답 기한 {dayClock(offer.expires_at)}</p>
      <div className="grid grid-cols-[1fr_2fr] gap-2">
        <ConfirmDialog title="혼적 제안을 거절할까요?" confirm="거절 확정"
          description={`요청 ${offer.request_id}의 제안을 거절합니다. 기존 운송은 유지됩니다.`}
          onConfirm={() => !disabled && onAnswer('REJECTED')}
          trigger={(open) => <Button variant="outline" disabled={disabled} onClick={open}>거절</Button>} />
        <ConfirmDialog title="이 조건으로 함께 실을까요?" confirm="수락 확정"
          description={`요청 ${offer.request_id} · 예상 추가 순수익 ${won(profit)} · 운행 종료 ${dayClock(extra.trip_ends_at)}.\n${warning ? `${warning}\n` : ''}수락하면 기존 운행에 화물이 추가되고 새 계약서가 발급됩니다.`}
          onConfirm={() => !disabled && !unknown && onAnswer('ACCEPTED')}
          trigger={(open) => <Button disabled={disabled || unknown} onClick={open}>혼적 수락</Button>} />
      </div>
    </article>
  )
}
