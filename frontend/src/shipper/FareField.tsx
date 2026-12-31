import { sentenceLines } from '@/shared/ui/sentenceLines'
import { useState } from 'react'
import { useMutation } from '@tanstack/react-query'
import { previewFare } from '@/features/recommendation'
import { useVehicleCodes } from '@/features/vehicles'
import type { components } from '@/shared/api/schema'
import { won } from '@/shared/state/format'
import { Button } from '@/shared/ui/base/button'
import { Input, NativeSelect } from '@/shared/ui/base/input'
import { Field } from '@/shared/ui/Field'
import { FareComparison, FareEvidence, MAX_FARE, type ComparisonForm } from './FareComparison'

type FareInput = components['schemas']['FarePreviewInput']
type Vehicle = Pick<FareInput, 'body_type' | 'tonnage_class'>
type Conditions = Omit<FareInput, keyof Vehicle>
type FareProps = {
  conditions: Conditions
  value: string
  comparison?: ComparisonForm
  onChange: (fare: string) => void
  error?: string
  disabled: boolean
}

// 비교용 차량은 등록할 화물의 조건과 별도로 고른다. 화물 무게로 차량 톤급을 추정하지 않는다.
export function FareField({ conditions, value, onChange, error, comparison, disabled }: FareProps) {
  const [open, setOpen] = useState(false)
  const [vehicle, setVehicle] = useState<Vehicle>()
  const [applied, setApplied] = useState<string>()
  const selection = conditions.required_type === 'COLD' && vehicle?.body_type !== 'BOX' ? undefined : vehicle
  const input = selection && { ...conditions, ...selection }
  const key = JSON.stringify(input)
  const from = conditions.origin_address ?? conditions.origin_hub_id
  const to = conditions.destination_address ?? conditions.destination_hub_id
  const validRoute = from && to && from !== to
  const validWeight = Number.isSafeInteger(conditions.weight_kg) && conditions.weight_kg > 0

  return (
    <div className="grid min-w-0 gap-2 sm:col-span-2">
      <Field
        label="운임(원)"
        error={error}
        action={
          <Button variant="outline" size="sm" className="min-h-12" aria-expanded={open} onClick={() => setOpen(!open)}>
            {open ? '추천 운임 닫기' : '추천 운임 보기'}
          </Button>
        }
      >
        <Input type="number" inputMode="numeric" required min={0} max={MAX_FARE} step={1} value={value}
          onChange={(event) => { setApplied(undefined); onChange(event.target.value) }} />
      </Field>
      {applied && <p role="status" className="text-sm font-medium text-sign-deep whitespace-pre-line">
        {sentenceLines(applied === 'custom' ? '추가 비교액을 운임에 적용했습니다.' : applied === key ? '추천 운임을 적용했습니다. 필요한 경우 금액을 직접 수정할 수 있습니다.'
          : '비교 조건이 바뀌었습니다. 이전에 적용한 운임을 다시 확인해 주세요.')}
      </p>}
      {open && <section aria-label="추천 운임" className="grid gap-3 rounded-xl bg-road/60 p-3.5">
        <p className="text-sm text-sub whitespace-pre-line">운임 비교에 사용할 차량을 선택해 주세요.{'\n'}선택한 적재함과 톤급은 배차 조건에 추가되지 않습니다.</p>
        <CompareVehicle key={conditions.required_type} type={conditions.required_type} value={selection} onChange={setVehicle} />
        {!validRoute || !validWeight ? (
          <p className="text-sm text-sub">상차지와 하차지를 고르고 중량을 1kg 이상 정수로 입력해 주세요.</p>
        ) : input && (
          // 입력이 바뀌면 대기 중인 응답까지 버린다. 이전 조건으로 되돌려도 다시 조회해야 한다.
          <FareResult key={key} input={input} disabled={disabled} comparison={comparison}
            apply={(amount, custom) => { setApplied(custom ? 'custom' : key); onChange(String(amount)) }} />
        )}
      </section>}
    </div>
  )
}

function CompareVehicle({ type, value, onChange }: {
  type: FareInput['required_type']
  value?: Vehicle
  onChange: (vehicle?: Vehicle) => void
}) {
  const codes = useVehicleCodes()
  const [body, setBody] = useState(value?.body_type ?? '')
  const bodies = type === 'COLD' ? ['BOX'] : ['CARGO', 'WING', 'BOX']
  const tons = body === 'BOX' ? ['T1'] : ['T1', 'T1_4', 'T2_5', 'T3_5', 'T5', 'T11']
  if (codes.isPending) return <p role="status">차량 목록을 불러오는 중</p>
  if (!codes.data) return <Button variant="outline" size="sm" onClick={() => void codes.refetch()}>차량 목록 다시 불러오기</Button>
  return (
    <div className="grid grid-cols-2 gap-2">
      <Field label="비교용 적재함">
        <NativeSelect value={body} onChange={(event) => {
          setBody(event.target.value)
          onChange(undefined)
        }}>
          <option value="">선택하세요</option>
          {codes.data.body_types.filter(({ code }) => bodies.includes(code)).map(({ code, name }) =>
            <option key={code} value={code}>{name}</option>)}
        </NativeSelect>
      </Field>
      <Field label="비교용 톤급">
        <NativeSelect disabled={!body} value={value?.tonnage_class ?? ''} onChange={(event) => {
          const tonnage = event.target.value
          onChange(body && tonnage ? { body_type: body, tonnage_class: tonnage } : undefined)
        }}>
          <option value="">선택하세요</option>
          {codes.data.tonnage_classes.filter(({ code }) => tons.includes(code)).map(({ code, name }) =>
            <option key={code} value={code}>{name}</option>)}
        </NativeSelect>
      </Field>
    </div>
  )
}

function FareResult({ input, disabled, comparison, apply }: {
  input: FareInput
  disabled: boolean
  comparison?: ComparisonForm
  apply: (amount: number, custom?: boolean) => void
}) {
  const quote = useMutation({ mutationFn: previewFare })
  // 새 조회에서 산출한 운임만 적용할 수 있도록 단일 조회와 비교 조회 결과를 서로 지운다.
  const [revision, setRevision] = useState(0)
  const result = quote.data
  const amount = result?.status === 'OK' ? result.estimate_krw : null
  return (
    <>
      <Button variant="outline" disabled={disabled || quote.isPending} onClick={() => {
        setRevision((before) => before + 1)
        quote.mutate(input)
      }}>
        {quote.isPending ? '운임을 확인하는 중' : '추천 운임 확인'}
      </Button>
      {quote.isError && <p role="alert" className="text-sm text-brake whitespace-pre-line">
        {sentenceLines(quote.error.message)}{'\n'}운임을 직접 입력하거나 다시 확인해 주세요.
      </p>}
      <div aria-live="polite" className="empty:hidden">
        {result && (amount !== null && Number.isSafeInteger(amount) && amount > 0 && amount <= MAX_FARE ? (
          <div className="grid gap-2 rounded-lg bg-white p-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="text-xl font-bold text-sign-deep">{won(amount)}</span>
              <Button size="sm" disabled={disabled} onClick={() => apply(amount)}>이 금액 적용</Button>
            </div>
            <FareEvidence result={result} />
          </div>
        ) : <p className="text-sm text-sub whitespace-pre-line">{sentenceLines(result.message || '추천 운임을 확인할 수 없습니다.')}{'\n'}운임을 직접 입력해 주세요.</p>)}
      </div>
      {comparison && <FareComparison {...comparison} bodyType={input.body_type} tonnage={input.tonnage_class}
        revision={revision} disabled={disabled} onStart={quote.reset} apply={apply} />}
    </>
  )
}
