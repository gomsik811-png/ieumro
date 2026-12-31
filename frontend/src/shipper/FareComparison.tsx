import { sentenceLines } from '@/shared/ui/sentenceLines'
import { useState } from 'react'
import { useMutation } from '@tanstack/react-query'
import { compareFares } from '@/features/recommendation'
import type { components } from '@/shared/api/schema'
import { ApiError } from '@/shared/api/error'
import { dayClock, km, won } from '@/shared/state/format'
import { Button } from '@/shared/ui/base/button'
import { Input } from '@/shared/ui/base/input'
import { Field } from '@/shared/ui/Field'
import { noCandidateReason } from './SlotPanel'

type InputBody = components['schemas']['FareCompareInput']
type Result = components['schemas']['FareCompare']
type Scenario = components['schemas']['FareScenario']
type Slot = components['schemas']['Slot']
export type ComparisonForm = { request: Omit<InputBody['request'], 'submission_id'>; formKey: string }
type Actions = {
  disabled: boolean
  apply: (amount: number, custom: boolean) => void
}
type Props = ComparisonForm & Actions & { bodyType: string; tonnage: string; revision: number; onStart: () => void }

export const MAX_FARE = 1_000_000_000
const label: Record<Scenario['source'], string> = { CURRENT: '현재 운임', MODEL: '참고 운임', CUSTOM: '추가 비교액' }
const validFare = (value: number) => Number.isSafeInteger(value) && value >= 0 && value <= MAX_FARE

export function FareEvidence({ result }: { result: Result['fare_preview'] }) {
  return <>
    <p className="font-semibold">{result.vehicle_label} · {result.distance_source === 'DEMO' ? '시연 거리' : '운송 거리'} {km(result.route_km)}</p>
    <p className="text-sm text-sub">
      {result.price_month} 기준 · 해당 차량 검증 표본 {result.sample_count.toLocaleString('ko-KR')}건
      {result.mae_krw !== null && <span className="block">평균 절대 오차 {won(result.mae_krw)}</span>}
    </p>
    <p className="text-sm text-sub whitespace-pre-line">{sentenceLines(result.message)}</p>
  </>
}

export function FareComparison({ request, formKey, bodyType, tonnage, revision, ...actions }: Props) {
  const [custom, setCustom] = useState('')
  const invalid = custom !== '' && (!/^\d+$/.test(custom) || !validFare(Number(custom)))
  const input: InputBody = {
    request,
    body_type: bodyType,
    tonnage_class: tonnage,
    ...(custom && !invalid && { custom_fare_krw: Number(custom) }),
  }
  return (
    <section aria-label="운임별 추천 비교" className="grid min-w-0 gap-2 border-t border-road-line pt-3">
      <h3 className="text-lg font-bold">운임별 추천 비교</h3>
      <p className="text-sm text-sub whitespace-pre-line">현재 운임과 모델이 계산한 참고 운임을 비교합니다.{'\n'}다른 금액을 추가해 비교할 수도 있습니다.</p>
      <Field label="추가 비교액(원, 선택)" error={invalid ? '0원부터 10억 원까지 숫자만 입력해 주세요.' : undefined}>
        {/* 비교 전용 값이다. 오타가 있어도 화물 등록과 기존 후보 미리보기는 막지 않는다. */}
        <Input inputMode="numeric" value={custom} placeholder="예: 350000" aria-invalid={invalid}
          onChange={(event) => setCustom(event.target.value)}
          onKeyDown={(event) => { if (event.key === 'Enter') event.preventDefault() }} />
      </Field>
      {/* 이전 입력으로 되돌려도 과거 응답이나 적용 버튼이 다시 나타나지 않는다. */}
      <CompareRequest key={JSON.stringify([formKey, bodyType, tonnage, custom, revision])}
        {...actions} invalid={invalid} input={input} />
    </section>
  )
}

function comparisonError(error: Error) {
  if (error instanceof ApiError) {
    if ([401, 403].includes(error.status)) return '운임 비교 권한을 확인해 주세요. 화주 계정으로 로그인해야 합니다.'
    if (error.code === 'LANE_NOT_SUPPORTED') return '경로 확인 대기 중입니다. 거리와 주행 시간을 확인한 뒤 다시 비교해 주세요.'
  }
  return error.message
}

function CompareRequest({ input, invalid, disabled, onStart, apply }: Actions & {
  input: InputBody; invalid: boolean; onStart: () => void
}) {
  const comparison = useMutation({ mutationFn: compareFares })
  return <>
    <Button variant="outline" disabled={invalid || disabled || comparison.isPending} onClick={(event) => {
      if (!event.currentTarget.form?.reportValidity() || !validFare(input.request.fare_krw)) return
      onStart()
      comparison.mutate(input)
    }}>
      {comparison.isPending ? '같은 시각 기준으로 비교하는 중' : '운임별 추천 비교하기'}
    </Button>
    {comparison.isError && <p role="alert" className="text-sm text-brake whitespace-pre-line">{sentenceLines(comparisonError(comparison.error))}</p>}
    <div aria-live="polite" className="empty:hidden">
      {comparison.data && <ComparisonRows result={comparison.data} input={input} disabled={disabled} apply={apply} />}
    </div>
  </>
}

function ComparisonRows({ result, input, disabled, apply }: Actions & { result: Result; input: InputBody }) {
  const { scenarios, fare_preview: quote } = result
  const current = scenarios.find((row) => row.source === 'CURRENT')
  const estimate = quote.status === 'OK' ? quote.estimate_krw : null
  const custom = input.custom_fare_krw
  const prices = { CURRENT: input.request.fare_krw, MODEL: estimate, CUSTOM: custom }
  // 입력과 다른 금액이 돌아오면 잘못된 운임을 적용할 수 없도록 결과 전체를 보류한다.
  if (!current || scenarios.some((row) => !validFare(row.fare_krw) || row.fare_krw !== prices[row.source])) {
    return <p className="whitespace-pre-line" role="alert">비교할 운임이 일치하지 않습니다.{'\n'}다시 조회해 주세요.</p>
  }
  const duplicate = estimate === current.fare_krw || custom === current.fare_krw || custom === estimate
  return (
    <div className="grid gap-3 rounded-xl bg-white p-3">
      <div className="grid gap-1">
        <p className="text-sm text-sub">{dayClock(result.evaluated_at)} 기준</p>
        {scenarios.map(({ source, fare_krw }) => (
          <div key={source} className="flex flex-wrap items-center justify-between gap-1 border-b border-road-line py-2">
            <div><p className="text-sm text-sub">{label[source]}</p><strong>{won(fare_krw)}</strong></div>
            {source !== 'CURRENT' && <Button size="sm" variant="outline" disabled={disabled}
              onClick={() => apply(fare_krw, source === 'CUSTOM')}>{label[source]} 적용</Button>}
          </div>
        ))}
      </div>
      {estimate === null
        ? <p className="text-sm text-sub whitespace-pre-line">참고 운임을 확인할 수 없습니다.{'\n'}{sentenceLines(quote.message)}</p>
        : <FareEvidence result={quote} />}
      {duplicate && <p className="text-sm text-sub">같은 금액은 한 번만 표시합니다.</p>}
      {scenarios.length === 1 && <p className="text-sm font-semibold">다른 금액을 추가하면 현재 운임과 비교할 수 있습니다.</p>}
      {current.slots.length === 0 ? <p>비교할 시간대가 없습니다.</p> : <>
        <p className="text-sm text-sub whitespace-pre-line">
          운임별로 배차 조건을 충족하는 기사 수와 1순위 추천 지수를 표시합니다.{'\n'}추천 지수는 가상 기사 응답으로 학습한 모델의 점수입니다.{'\n'}증감은 같은 시각의 현재 운임을 기준으로 계산합니다.{'\n'}같은 등급의 기사에게는 동시에 콜을 공개하며, 지수는 실제 수락률이나 배차 성공률이 아닙니다.
          <span className="block">모델의 학습 범위 안에서는 모든 후보에 같은 운임이 반영돼 기사 순위는 대체로 유지되고 지수가 달라집니다.</span>
        </p>
        <ul className="grid gap-3">
          {current.slots.map((slot) => <TimeComparison key={slot.pickup_at} current={slot} scenarios={scenarios} />)}
        </ul>
      </>}
    </div>
  )
}

function modelRank(slot?: Slot) {
  const rank = slot?.ranking
  return slot && slot.eligible_count > 0 && rank?.source === 'MODEL' && rank.model_version &&
    rank.score !== null && Number.isFinite(rank.score) && rank.score >= 0 && rank.score <= 100
    // 증감도 독자가 보는 소수 둘째 자리 값에서 계산한다.
    ? { score: Math.round((rank.score + Number.EPSILON * rank.score) * 100) / 100, version: rank.model_version } : null
}

function TimeComparison({ current, scenarios }: { current: Slot; scenarios: Scenario[] }) {
  const baseline = modelRank(current)
  // 구간별 시간이 누락되거나 서버의 정렬이 달라져도 다른 시각의 점수를 비교하지 않는다.
  const cells = scenarios.map(({ source, slots }) => {
    const slot = slots.find((item) => Date.parse(item.pickup_at) === Date.parse(current.pickup_at))
    const rank = modelRank(slot)
    let reason = ''
    if (!slot) reason = '같은 상차 시각의 결과가 없습니다.'
    else if (!slot.eligible_count) reason = noCandidateReason(slot)
    else if (!rank) reason = slot.ranking?.fallback_reason || '추천 지수를 계산하지 못했습니다.'
    else if (baseline && baseline.version !== rank.version) reason = '모델 버전이 달라 점수 차이를 표시하지 않습니다.'
    const delta = baseline && rank && !reason && source !== 'CURRENT'
      ? Math.round((rank.score - baseline.score) * 100) / 100 : null
    return { source, slot, rank, reason, delta }
  })
  const reasons = [...new Set(cells.map((cell) => cell.reason).filter(Boolean))]
  return (
    <li className="grid gap-2 rounded-lg bg-road/60 p-2.5">
      <h4 className="text-sm font-bold">상차 {dayClock(current.pickup_at)}</h4>
      <dl className="grid gap-1 text-center text-sm" style={{ gridTemplateColumns: `repeat(${cells.length}, minmax(0, 1fr))` }}>
        {cells.map(({ source, slot, rank, delta }) => (
          <div key={source}>
            <dt className="text-sub">{label[source]}</dt>
            <dd>{slot ? `${slot.eligible_count}명` : '—'}</dd>
            <dd className="font-bold tabular-nums">{rank ? `${rank.score.toLocaleString('ko-KR', { maximumFractionDigits: 2 })}점` : '—'}</dd>
            {delta !== null && <dd className="text-sign-deep">{delta > 0 ? '+' : ''}{delta}점</dd>}
          </div>
        ))}
      </dl>
      {reasons.map((reason) => {
        const affected = cells.filter((cell) => cell.reason === reason)
        return <p key={reason} className="text-sm text-sub whitespace-pre-line">
          {affected.length !== cells.length && <strong>{affected.map((cell) => label[cell.source]).join('·')} </strong>}
          {sentenceLines(reason)}
        </p>
      })}
    </li>
  )
}
