import { useRef, useState, type FormEvent } from 'react'
import { useLocation } from 'react-router'
import { useMutation } from '@tanstack/react-query'
import { previewSlots } from '@/features/recommendation'
import { SlotRows } from './SlotPanel'
import { useConnection } from '@/features/connection'
import { useCargoCategories, useCreateRequest, useHubs } from '@/features/requests'
import { serverNow } from '@/shared/api/clock'
import { ApiError } from '@/shared/api/error'
import type { CargoCategory, Hub, RequestCreate, ShipperRequest } from '@/shared/api/types'
import { fromLocalInput, MOBILE, newId, phone, toLocalInput } from '@/shared/state/format'
import { Button } from '@/shared/ui/base/button'
import { Input, NativeSelect } from '@/shared/ui/base/input'
import { CargoFare } from '@/shared/ui/CargoFare'
import { Field } from '@/shared/ui/Field'
import { HubSelect } from '@/shared/ui/HubSelect'
import { RouteSign } from '@/shared/ui/RouteSign'
import { Loading, LoadFailed } from '@/shared/ui/StatePanel'
import { TwoColumns } from './Frame'
import { FareField } from './FareField'

/** SH02 화물 등록 */
export function RequestNewPage() {
  const hubs = useHubs()
  const categories = useCargoCategories()
  const location = useLocation()
  const copy = (location.state as { copy?: Copy } | null)?.copy
  if (hubs.isPending || categories.isPending) return <div className="p-4 lg:p-6"><Loading /></div>
  if (!hubs.data || !categories.data) {
    const retry = () => void Promise.all([hubs.refetch(), categories.refetch()])
    return <div className="p-4 lg:p-6"><LoadFailed message={(hubs.error ?? categories.error)?.message ?? ''} onRetry={retry} /></div>
  }
  return <RequestForm key={location.key} hubs={hubs.data} categories={categories.data} copy={copy} />
}

/** 다시 등록할 때 채울 조건. 받는 사람은 화주의 요청에만 있다. */
type Copy = Omit<ShipperRequest, 'assignment'>

type Form = Record<
  | 'origin' | 'destination' | 'preferred' | 'latest' | 'type' | 'kind' | 'item' | 'weight' | 'fare' | 'load' | 'unload' | 'volume'
  | 'deadline' | 'mode' | 'receiver' | 'receiverPhone',
  string
> & { consolidation: boolean }

function initial(copy?: Copy): Form {
  const tomorrow = `${toLocalInput(new Date(serverNow().getTime() + 86_400_000)).slice(0, 10)}T09:00`
  const time = (iso: string) => (new Date(iso) > serverNow() ? toLocalInput(new Date(iso)) : tomorrow)
  return {
    origin: copy?.origin.hub_id ?? '',
    destination: copy?.destination.hub_id ?? '',
    preferred: copy ? time(copy.preferred_at) : tomorrow,
    latest: copy ? time(copy.latest_at) : tomorrow,
    type: copy?.required_type ?? 'DRY',
    // 화물 종류(kind)는 목록의 코드, 품명(item)은 '사과 10kg 박스'처럼 자세한 이름이다.
    kind: copy?.category_code ?? '',
    item: copy?.cargo_category ?? '',
    weight: copy ? String(copy.weight_kg) : '',
    fare: copy ? String(copy.fare_krw) : '',
    load: String(copy?.load_min ?? 15),
    unload: String(copy?.unload_min ?? 15),
    volume: copy?.volume_m3 ?? '',
    deadline: copy?.delivery_deadline_at ? time(copy.delivery_deadline_at) : '',
    consolidation: copy?.allow_consolidation ?? false,
    mode: copy?.dispatch_mode ?? 'DIRECT',
    receiver: copy?.receiver_name ?? '',
    receiverPhone: copy?.receiver_phone ?? '',
  }
}

function toBody(form: Form, categories: CargoCategory[]): Omit<RequestCreate, 'submission_id'> {
  const kind = categories.find((category) => category.code === form.kind)
  return {
    origin_hub_id: form.origin,
    destination_hub_id: form.destination,
    preferred_at: fromLocalInput(form.preferred),
    latest_at: fromLocalInput(form.latest),
    required_type: form.type === 'COLD' ? 'COLD' : 'DRY',
    ...(kind && { category_code: kind.code }),
    // 품명은 서버에서 필수다. 비워 두면 고른 종류의 이름을 보낸다.
    cargo_category: form.item.trim() || (kind?.name ?? ''),
    weight_kg: Number(form.weight),
    // 화면에서 수량을 아직 받지 않는다. 서버 기본값과 같은 1을 보낸다(크기 입력은 #31).
    quantity: 1,
    fare_krw: Number(form.fare),
    load_min: Number(form.load),
    unload_min: Number(form.unload),
    allow_consolidation: form.consolidation,
    dispatch_mode: form.mode === 'AUTO' ? 'AUTO' : 'DIRECT',
    receiver_name: form.receiver.trim(),
    receiver_phone: phone(form.receiverPhone),
    ...(form.consolidation && { volume_m3: form.volume, delivery_deadline_at: fromLocalInput(form.deadline) }),
  }
}

function RequestForm({ hubs, categories, copy }: { hubs: Hub[]; categories: CargoCategory[]; copy?: Copy }) {
  const [form, setForm] = useState(() => initial(copy))
  const create = useCreateRequest()
  // 숫자로 바꾸기 전의 입력을 구분한다. 빈칸과 0원은 서버 본문으로 변환하면 둘 다 0이 된다.
  const formKey = JSON.stringify(form)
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
    const body = toBody(form, categories)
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
                    cargo_category: form.item || categories.find((category) => category.code === form.kind)?.name || '화물 종류',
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
        <Field label="화물 종류" error={errorOf('category_code')}>
          <CategorySelect categories={categories} {...field('kind')} />
        </Field>
        <Field label="품명 (선택)" hint={{ id: 'item-hint', text: '비워 두면 화물 종류 이름으로 저장합니다.' }} error={errorOf('cargo_category')}>
          <Input maxLength={50} placeholder="예: 사과 10kg 박스" aria-describedby="item-hint" {...field('item')} />
        </Field>
        <div className="sm:col-span-2">
          <Field label="배차 방식">
            <NativeSelect {...field('mode')}><option value="DIRECT">직접 배차</option><option value="AUTO">자동 추천</option></NativeSelect>
          </Field>
          {form.mode === 'AUTO' && <p className="mt-1.5 text-sm text-sub">추천 운임 보기에서 운임별로 기사 추천 결과를 비교할 수 있습니다.</p>}
        </div>
        <FareField
          conditions={{
            origin_hub_id: form.origin,
            destination_hub_id: form.destination,
            required_type: form.type === 'COLD' ? 'COLD' : 'DRY',
            weight_kg: Number(form.weight),
            ...(form.kind && { category_code: form.kind }),
          }}
          value={form.fare}
          comparison={form.mode === 'AUTO' ? { request: toBody(form, categories), formKey } : undefined}
          onChange={(fare) => setForm((before) => ({ ...before, fare }))}
          error={errorOf('fare_krw')}
          disabled={!online || create.isPending}
        />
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
        <Field label="받는 사람" error={errorOf('receiver_name')}>
          <Input required pattern=".*\S.*" title="이름을 입력해 주세요." maxLength={50} autoComplete="off" {...field('receiver')} />
        </Field>
        <Field
          label="받는 사람 휴대폰"
          hint={{ id: 'receiver-hint', text: '기사가 하차지에 도착하면 이 번호로 인수 번호를 보냅니다.' }}
          error={errorOf('receiver_phone')}
        >
          <Input
            type="tel" inputMode="tel" required pattern={MOBILE} title="010-1234-5678처럼 휴대폰 번호를 입력해 주세요."
            maxLength={13} placeholder="010-0000-0000" autoComplete="off" aria-describedby="receiver-hint" {...field('receiverPhone')}
          />
        </Field>
        {form.mode === 'AUTO' && <CandidatePreview
          key={formKey}
          request={toBody(form, categories)}
          disabled={!online || create.isPending}
          choose={(pickup) => setForm((before) => ({ ...before, preferred: toLocalInput(new Date(pickup)) }))}
        />}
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

/** 입력이 바뀌면 이 조회를 폐기한다. 원래 입력으로 돌아와도 늦게 도착한 예전 응답을 쓰지 않는다. */
function CandidatePreview({ request, disabled, choose }: {
  request: Omit<RequestCreate, 'submission_id'>
  disabled: boolean
  choose: (pickup: string) => void
}) {
  const preview = useMutation({ mutationFn: previewSlots })
  return (
    <section className="grid gap-2 sm:col-span-2">
      <Button type="button" variant="outline" disabled={preview.isPending || disabled} onClick={(event) => {
        if (event.currentTarget.form?.reportValidity()) preview.mutate(request)
      }}>등록 전 후보 수 확인</Button>
      {preview.isError && <p role="alert">후보를 확인하지 못했습니다. {preview.error.message}</p>}
      {preview.data && <SlotRows slots={preview.data.slots} choose={choose} />}
    </section>
  )
}

/** 화물 종류를 묶음(식품, 공산품 …)별로 보여 준다. 묶음이 없는 종류는 맨 아래에 둔다. */
function CategorySelect({ categories, ...props }: { categories: CargoCategory[] } & React.ComponentProps<'select'>) {
  const groups = [...new Set(categories.map((category) => category.group_name ?? ''))]
  const options = (group: string) =>
    categories
      .filter((category) => (category.group_name ?? '') === group)
      .map((category) => <option key={category.code} value={category.code}>{category.name}</option>)
  return (
    <NativeSelect required {...props}>
      <option value="">선택하세요</option>
      {groups.map((group) => (group ? <optgroup key={group} label={group}>{options(group)}</optgroup> : options(group)))}
    </NativeSelect>
  )
}
