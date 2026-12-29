import { useState } from 'react'
import { useMutation } from '@tanstack/react-query'
import { previewFare } from '@/features/recommendation'
import { useVehicleCodes } from '@/features/vehicles'
import type { components } from '@/shared/api/schema'
import { km, won } from '@/shared/state/format'
import { Button } from '@/shared/ui/base/button'
import { Input, NativeSelect } from '@/shared/ui/base/input'
import { Field } from '@/shared/ui/Field'

type FareInput = components['schemas']['FarePreviewInput']
type Vehicle = Pick<FareInput, 'body_type' | 'tonnage_class'>
type Conditions = Omit<FareInput, keyof Vehicle>
type FareProps = {
  conditions: Conditions
  value: string
  onChange: (fare: string) => void
  error?: string
  disabled: boolean
}

// 비교용 차량은 등록할 화물의 조건과 별도로 고른다. 화물 무게로 차량 톤급을 추정하지 않는다.
export function FareField({ conditions, value, onChange, error, disabled }: FareProps) {
  const [open, setOpen] = useState(false)
  const [vehicle, setVehicle] = useState<Vehicle>()
  const [applied, setApplied] = useState<string>()
  const selection = conditions.required_type === 'COLD' && vehicle?.body_type !== 'BOX' ? undefined : vehicle
  const input = selection && { ...conditions, ...selection }
  const key = JSON.stringify(input)
  const validRoute = conditions.origin_hub_id && conditions.destination_hub_id
    && conditions.origin_hub_id !== conditions.destination_hub_id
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
        <Input type="number" inputMode="numeric" required min={0} step={1} value={value}
          onChange={(event) => { setApplied(undefined); onChange(event.target.value) }} />
      </Field>
      {applied && <p role="status" className="text-sm font-medium text-sign-deep">
        {applied === key ? '추천 운임을 적용했습니다. 금액은 직접 수정할 수 있습니다.'
          : '비교 조건이 바뀌었습니다. 이전에 적용한 운임을 다시 확인해 주세요.'}
      </p>}
      {open && <section aria-label="추천 운임" className="grid gap-3 rounded-xl bg-road/60 p-3.5">
        <p className="text-sm text-sub">운임을 비교할 차량을 고르세요. 적재함과 톤급은 배차 조건에 추가되지 않습니다.</p>
        <CompareVehicle key={conditions.required_type} type={conditions.required_type} value={selection} onChange={setVehicle} />
        {!validRoute || !validWeight ? (
          <p className="text-sm text-sub">상차지와 하차지를 고르고 중량을 1kg 이상 정수로 입력해 주세요.</p>
        ) : input && (
          // 입력이 바뀌면 대기 중인 응답까지 버린다. 이전 조건으로 되돌려도 다시 조회해야 한다.
          <FareResult key={key} input={input} disabled={disabled}
            apply={(amount) => { setApplied(key); onChange(String(amount)) }} />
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

function FareResult({ input, disabled, apply }: { input: FareInput; disabled: boolean; apply: (amount: number) => void }) {
  const quote = useMutation({ mutationFn: previewFare })
  const result = quote.data
  const amount = result?.status === 'OK' ? result.estimate_krw : null
  return (
    <>
      <Button variant="outline" disabled={disabled || quote.isPending} onClick={() => quote.mutate(input)}>
        {quote.isPending ? '운임을 확인하는 중' : '추천 운임 확인'}
      </Button>
      {quote.isError && <p role="alert" className="text-sm text-brake">
        {quote.error.message} 운임을 직접 입력하거나 다시 확인해 주세요.
      </p>}
      <div aria-live="polite" className="empty:hidden">
        {result && (amount !== null && Number.isSafeInteger(amount) && amount > 0 ? (
          <div className="grid gap-2 rounded-lg bg-white p-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="text-xl font-bold text-sign-deep">{won(amount)}</span>
              <Button size="sm" disabled={disabled} onClick={() => apply(amount)}>이 금액 적용</Button>
            </div>
            <p className="font-semibold">{result.vehicle_label} · {result.distance_source === 'DEMO' ? '시연 거리' : '운송 거리'} {km(result.route_km)}</p>
            <p className="text-sm text-sub">
              {result.price_month} 기준 · 해당 차량 검증 표본 {result.sample_count.toLocaleString('ko-KR')}건
              {result.mae_krw !== null && <span className="block">평균 절대 오차 {won(result.mae_krw)}</span>}
            </p>
            <p className="text-sm text-sub">{result.message}</p>
          </div>
        ) : <p className="text-sm text-sub">{result.message || '추천 운임을 확인할 수 없습니다.'} 운임을 직접 입력해 주세요.</p>)}
      </div>
    </>
  )
}
