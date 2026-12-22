import { useRef, useState, type FormEvent, type ReactNode } from 'react'
import { useLocation } from 'react-router'
import { useMutation } from '@tanstack/react-query'
import { api } from '@/shared/api/client'
import { call } from '@/shared/api/error'
import type { components } from '@/shared/api/schema'
import { SlotRows } from './SlotPanel'
import { useConnection } from '@/features/connection'
import { useCreateRequest, useHubs } from '@/features/requests'
import { serverNow } from '@/shared/api/clock'
import { ApiError } from '@/shared/api/error'
import type { Hub, Order, RequestCreate } from '@/shared/api/types'
import { fromLocalInput, newId, toLocalInput } from '@/shared/state/format'
import { Button } from '@/shared/ui/base/button'
import { Input, NativeSelect } from '@/shared/ui/base/input'
import { CargoFare } from '@/shared/ui/CargoFare'
import { RouteSign } from '@/shared/ui/RouteSign'
import { Loading, LoadFailed } from '@/shared/ui/StatePanel'
import { TwoColumns } from './Frame'

/** SH02 화물 등록 */
export function RequestNewPage() {
  const hubs = useHubs()
  const location = useLocation()
  const copy = (location.state as { copy?: Order } | null)?.copy
  if (hubs.isPending) return <div className="p-4 lg:p-6"><Loading /></div>
  if (!hubs.data)
    return <div className="p-4 lg:p-6"><LoadFailed message={hubs.error?.message ?? ''} onRetry={() => void hubs.refetch()} /></div>
  return <RequestForm key={location.key} hubs={hubs.data} copy={copy} />
}

type Form = Record<
  'origin' | 'destination' | 'preferred' | 'latest' | 'type' | 'category' | 'weight' | 'fare' | 'load' | 'unload' | 'volume' | 'deadline' | 'mode',
  string
> & { consolidation: boolean }

function initial(copy?: Order): Form {
  const tomorrow = `${toLocalInput(new Date(serverNow().getTime() + 86_400_000)).slice(0, 10)}T09:00`
  const time = (iso: string) => (new Date(iso) > serverNow() ? toLocalInput(new Date(iso)) : tomorrow)
  return {
    origin: copy?.origin.hub_id ?? '',
    destination: copy?.destination.hub_id ?? '',
    preferred: copy ? time(copy.preferred_at) : tomorrow,
    latest: copy ? time(copy.latest_at) : tomorrow,
    type: copy?.required_type ?? 'DRY',
    category: copy?.cargo_category ?? '',
    weight: copy ? String(copy.weight_kg) : '',
    fare: copy ? String(copy.fare_krw) : '',
    load: String(copy?.load_min ?? 15),
    unload: String(copy?.unload_min ?? 15),
    volume: copy?.volume_m3 ?? '',
    deadline: copy?.delivery_deadline_at ? time(copy.delivery_deadline_at) : '',
    consolidation: copy?.allow_consolidation ?? false,
    mode: copy?.dispatch_mode ?? 'DIRECT',
  }
}

function toBody(form: Form): Omit<RequestCreate, 'submission_id'> {
  return {
    origin_hub_id: form.origin,
    destination_hub_id: form.destination,
    preferred_at: fromLocalInput(form.preferred),
    latest_at: fromLocalInput(form.latest),
    required_type: form.type === 'COLD' ? 'COLD' : 'DRY',
    cargo_category: form.category.trim(),
    weight_kg: Number(form.weight),
    fare_krw: Number(form.fare),
    load_min: Number(form.load),
    unload_min: Number(form.unload),
    allow_consolidation: form.consolidation,
    dispatch_mode: form.mode === 'AUTO' ? 'AUTO' : 'DIRECT',
    ...(form.consolidation && { volume_m3: form.volume, delivery_deadline_at: fromLocalInput(form.deadline) }),
  }
}

function RequestForm({ hubs, copy }: { hubs: Hub[]; copy?: Order }) {
  const [form, setForm] = useState(() => initial(copy))
  const create = useCreateRequest()
  const preview = useMutation({mutationFn: (body: Omit<RequestCreate,'submission_id'>) =>
    call<components['schemas']['UnregisteredSlots']>(api.POST('/api/requests/slots/preview/', {body}))})
  const currentPreview = preview.data && JSON.stringify(preview.variables) === JSON.stringify(toBody(form))
  const { online } = useConnection()
  // 내용이 그대로일 때만 같은 번호로 다시 보낸다. 고친 뒤 같은 번호를 쓰면 서버가 바뀐 내용을 무시한다.
  const sent = useRef<{ id: string; body: string } | null>(null)
  const failure = create.error instanceof ApiError ? create.error : null

  const field = (name: Exclude<keyof Form, 'consolidation'>) => ({
    value: form[name],
    onChange: (event: { target: { value: string } }) =>
      setForm((before) => {
        const next = { ...before, [name]: event.target.value }
        // 희망 시각을 뒤로 옮기면 허용 시각도 함께 옮긴다. 같은 형식의 글자라 그대로 비교할 수 있다.
        return next.latest < next.preferred && name === 'preferred' ? { ...next, latest: next.preferred } : next
      }),
  })
  const errorOf = (name: keyof RequestCreate) => failure?.fields[name]?.join(' ')

  function submit(event: FormEvent) {
    event.preventDefault()
    const body = toBody(form)
    const text = JSON.stringify(body)
    if (sent.current?.body !== text) sent.current = { id: newId(), body: text }
    create.mutate({ ...body, submission_id: sent.current.id })
  }

  const hub = (id: string) => hubs.find((item) => item.hub_id === id)
  const origin = hub(form.origin)
  const destination = hub(form.destination)

  return (
    <TwoColumns
      side={
        <section>
          <h2 className="mb-2 text-[17px] font-bold">기사에게 이렇게 보입니다</h2>
          {origin && destination ? (
            <div className="grid gap-3 rounded-2xl bg-white p-2 ring-1 ring-road-line">
              <RouteSign order={{ origin, destination, route_km: null }} />
              <div className="px-2 pb-1.5">
                <CargoFare
                  order={{
                    required_type: form.type,
                    cargo_category: form.category || '화물 종류',
                    weight_kg: Number(form.weight),
                    fare_krw: Number(form.fare),
                    fare_per_km: null,
                  }}
                />
              </div>
            </div>
          ) : (
            <p className="text-[15px] text-sub">상차지와 하차지를 고르면 콜 카드를 미리 볼 수 있습니다.</p>
          )}
          <p className="mt-3 text-sm text-sub">거리와 시간은 등록하면 서버가 채웁니다.</p>
        </section>
      }
    >
      <h1 className="text-2xl font-bold tracking-tight">새 화물 등록</h1>
      <form onSubmit={submit} className="grid gap-4 rounded-xl bg-white p-5 sm:grid-cols-2 lg:p-5.5">
        <Field label="상차지" error={errorOf('origin_hub_id')}>
          <HubSelect hubs={hubs} except={form.destination} {...field('origin')} />
        </Field>
        <Field label="하차지" error={errorOf('destination_hub_id')}>
          <HubSelect hubs={hubs} except={form.origin} {...field('destination')} />
        </Field>
        <Field label="희망 상차 시각" error={errorOf('preferred_at')}>
          <Input type="datetime-local" required min={toLocalInput(serverNow())} {...field('preferred')} />
        </Field>
        <Field label="늦어도 이때까지" error={errorOf('latest_at')}>
          <Input type="datetime-local" required min={form.preferred} {...field('latest')} />
        </Field>
        <Field label="차종" error={errorOf('required_type')}>
          <NativeSelect {...field('type')}><option value="DRY">일반</option><option value="COLD">냉장</option></NativeSelect>
        </Field>
        <Field label="중량(kg)" error={errorOf('weight_kg')}>
          <Input type="number" inputMode="numeric" required min={1} step={1} {...field('weight')} />
        </Field>
        <Field label="화물 종류" error={errorOf('cargo_category')}>
          <Input required maxLength={50} placeholder="예: 식품" {...field('category')} />
        </Field>
        <Field label="운임(원)" error={errorOf('fare_krw')}>
          <Input type="number" inputMode="numeric" required min={0} step={1} {...field('fare')} />
        </Field>
        <Field label="상차 작업 시간(분)" error={errorOf('load_min')}>
          <Input type="number" inputMode="numeric" required min={0} max={600} {...field('load')} />
        </Field>
        <Field label="하차 작업 시간(분)" error={errorOf('unload_min')}>
          <Input type="number" inputMode="numeric" required min={0} max={600} {...field('unload')} />
        </Field>
        <label className="flex min-h-11 items-start gap-2.5 font-medium sm:col-span-2">
          <input
            type="checkbox"
            className="mt-0.5 size-5.5 accent-sign"
            checked={form.consolidation}
            onChange={(event) => setForm((before) => ({ ...before, consolidation: event.target.checked }))}
          />
          <span>
            다른 화물과 함께 실어도 됩니다
            <span className="block text-sm font-normal text-sub">선택하지 않으면 혼적하지 않습니다.</span>
          </span>
        </label>
        {form.consolidation && (
          <>
            <Field label="부피(m³)" error={errorOf('volume_m3')}>
              <Input type="number" inputMode="decimal" required min={0.0001} step={0.0001} {...field('volume')} />
            </Field>
            <Field label="배송 마감" error={errorOf('delivery_deadline_at')}>
              <Input type="datetime-local" required min={form.latest} {...field('deadline')} />
            </Field>
          </>
        )}
        <Field label="배차 방식">
          <NativeSelect {...field('mode')}><option value="DIRECT">직접 배차</option><option value="AUTO">자동 추천</option></NativeSelect>
        </Field>
        {form.mode === 'AUTO' && <section className="grid gap-2 sm:col-span-2">
          <Button type="button" variant="outline" disabled={preview.isPending || !online} onClick={event => {
            if (event.currentTarget.form?.reportValidity()) preview.mutate(toBody(form))
          }}>등록 전 후보 수 확인</Button>
          {preview.isError && <p role="alert">후보를 확인하지 못했습니다. {preview.error.message}</p>}
          {currentPreview && <SlotRows slots={preview.data!.slots} choose={pickup => {
            setForm(before => ({...before,preferred:toLocalInput(new Date(pickup))}))
          }}/>}
        </section>}
        <p className="rounded-lg bg-road/60 px-3.5 py-3 text-[15px] text-sub sm:col-span-2">
          {form.mode === 'DIRECT' ? '직접 배차로 올립니다. 기사가 콜 목록에서 보고 수락합니다.' : '등록과 함께 최신 운행 조건으로 기사 찾기를 진행합니다.'}
        </p>
        {create.error && (
          <p role="alert" className="rounded-lg bg-brake-tint px-3.5 py-3 text-[15px] text-[#7d1d0c] sm:col-span-2">
            {create.error.message}
          </p>
        )}
        <Button type="submit" className="sm:col-span-2" disabled={create.isPending || !online}>
          {create.isPending ? '등록하는 중' : form.mode === 'AUTO' ? '자동 추천 요청 등록' : '콜 목록에 올리기'}
        </Button>
      </form>
    </TwoColumns>
  )
}

function Field({ label, error, children }: { label: string; error?: string; children: ReactNode }) {
  return (
    <label className="grid content-start gap-1.5 text-[15px] font-semibold">
      {label}
      {children}
      {error && <span role="alert" className="text-sm font-medium text-brake">{error}</span>}
    </label>
  )
}

function HubSelect({ hubs, except, ...props }: { hubs: Hub[]; except: string } & React.ComponentProps<'select'>) {
  return (
    <NativeSelect required {...props}>
      <option value="">선택하세요</option>
      {hubs.map((hub) => (
        <option key={hub.hub_id} value={hub.hub_id} disabled={hub.hub_id === except}>
          {hub.area}, {hub.name}
        </option>
      ))}
    </NativeSelect>
  )
}
