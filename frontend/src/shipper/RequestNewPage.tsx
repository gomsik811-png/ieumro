import { sentenceLines } from '@/shared/ui/sentenceLines'
import { useRef, useState, type FormEvent } from 'react'
import { useLocation } from 'react-router'
import { useMutation } from '@tanstack/react-query'
import { previewSlots } from '@/features/recommendation'
import { SlotRows } from './SlotPanel'
import { useConnection } from '@/features/connection'
import { useRoutePreview, type Place } from '@/features/places'
import { useCargoCategories, useCreateRequest, useHubs } from '@/features/requests'
import { serverNow } from '@/shared/api/clock'
import { ApiError } from '@/shared/api/error'
import type { CargoCategory, Hub, PlacesInput, RequestCreate, ShipperRequest } from '@/shared/api/types'
import { duration, fromLocalInput, MOBILE, newId, phone, toLocalInput, won } from '@/shared/state/format'
import { Button } from '@/shared/ui/base/button'
import { Input, NativeSelect } from '@/shared/ui/base/input'
import { CargoFare } from '@/shared/ui/CargoFare'
import { Field } from '@/shared/ui/Field'
import { RouteSign } from '@/shared/ui/RouteSign'
import { Loading, LoadFailed } from '@/shared/ui/StatePanel'
import { TwoColumns } from './Frame'
import { PlaceField } from './PlaceField'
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
  return <RequestForm key={location.key} hubs={hubs.data.filter((hub) => hub.lat && hub.lon)} categories={categories.data} copy={copy} />
}

/** 다시 등록할 때 채울 조건. 받는 사람은 화주의 요청에만 있다. */
type Copy = Omit<ShipperRequest, 'assignment'>

type Form = Record<
  | 'origin' | 'destination' | 'preferred' | 'latest' | 'type' | 'kind' | 'item' | 'weight' | 'fare' | 'load' | 'unload' | 'volume'
  | 'deadline' | 'mode' | 'receiver' | 'receiverPhone' | 'sizeMode' | 'length' | 'width' | 'height' | 'quantity',
  string
> & { consolidation: boolean; isCopy: boolean; originPlace: Place | null; destinationPlace: Place | null }

/** 총부피만으로는 원래 치수를 입력했는지 알 수 없다. 불명확한 요청은 화주가 다시 선택한다. */
function initialSizeMode(copy?: Copy) {
  if (!copy) return 'NONE'
  const cargo = copy.cargo_input
  if (!cargo || !Number.isInteger(cargo.quantity) || cargo.quantity < 1 || cargo.quantity > 10000) return ''
  const sides = [cargo.length_cm, cargo.width_cm, cargo.height_cm]
  if (sides.every((side) => side === null)) return copy.volume_m3 || copy.allow_consolidation ? 'VOLUME' : 'NONE'
  return sides.every((side) => Number(side) > 0) ? 'DIMENSIONS' : ''
}

/** 배차 전 기사에게 보이는 만큼의 주소. 서버의 rough()와 같이 도로명부터 뒤를 뺀다. */
function rough(address: string) {
  const words = address.split(' ')
  const street = words.findIndex((word) => /(로|길),?$|\d/.test(word))
  return words.slice(0, street < 0 ? undefined : street).join(' ')
}

const placeOf = (address: string | null | undefined, hub: Hub | undefined): Place | null =>
  address && hub?.lat && hub.lon ? { address, lat: hub.lat, lon: hub.lon } : null

/** 곳마다 고른 거점이나 입력한 주소. 아직 고르지 않은 곳이 있으면 거점이 빈 글자다. */
function placesOf({ origin, destination, originPlace, destinationPlace }: Form): PlacesInput {
  return {
    ...(originPlace
      ? { origin_address: originPlace.address, origin_lat: originPlace.lat, origin_lon: originPlace.lon }
      : { origin_hub_id: origin }),
    ...(destinationPlace
      ? { destination_address: destinationPlace.address, destination_lat: destinationPlace.lat, destination_lon: destinationPlace.lon }
      : { destination_hub_id: destination }),
  }
}

function initial(copy?: Copy): Form {
  const tomorrow = `${toLocalInput(new Date(serverNow().getTime() + 86_400_000)).slice(0, 10)}T09:00`
  const time = (iso: string) => (new Date(iso) > serverNow() ? toLocalInput(new Date(iso)) : tomorrow)
  const cargo = copy?.cargo_input
  const sizeMode = initialSizeMode(copy)
  return {
    isCopy: Boolean(copy),
    origin: copy?.origin.hub_id ?? '',
    destination: copy?.destination.hub_id ?? '',
    originPlace: placeOf(copy?.origin_address, copy?.origin),
    destinationPlace: placeOf(copy?.destination_address, copy?.destination),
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
    sizeMode,
    volume: sizeMode === 'DIMENSIONS' ? '' : copy?.volume_m3 ?? '',
    length: cargo?.length_cm ?? '',
    width: cargo?.width_cm ?? '',
    height: cargo?.height_cm ?? '',
    quantity: copy ? String(cargo?.quantity ?? '') : '1',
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
    ...placesOf(form),
    preferred_at: fromLocalInput(form.preferred),
    latest_at: fromLocalInput(form.latest),
    required_type: form.type === 'COLD' ? 'COLD' : 'DRY',
    ...(kind && { category_code: kind.code }),
    // 품명은 서버에서 필수다. 비워 두면 고른 종류의 이름을 보낸다.
    cargo_category: form.item.trim() || (kind?.name ?? ''),
    weight_kg: Number(form.weight),
    // 한 방식의 값만 전송한다. 개별 치수를 입력한 경우 총부피 계산과 올림은 서버에서 한다.
    quantity: form.isCopy || form.sizeMode === 'DIMENSIONS' ? Number(form.quantity) : 1,
    ...(form.sizeMode === 'DIMENSIONS' && { length_cm: form.length, width_cm: form.width, height_cm: form.height }),
    ...(form.sizeMode === 'VOLUME' && { volume_m3: form.volume }),
    fare_krw: Number(form.fare),
    load_min: Number(form.load),
    unload_min: Number(form.unload),
    allow_consolidation: form.consolidation,
    dispatch_mode: form.mode === 'AUTO' ? 'AUTO' : 'DIRECT',
    receiver_name: form.receiver.trim(),
    receiver_phone: phone(form.receiverPhone),
    ...(form.consolidation && { delivery_deadline_at: fromLocalInput(form.deadline) }),
  }
}

function RequestForm({ hubs, categories, copy }: { hubs: Hub[]; categories: CargoCategory[]; copy?: Copy }) {
  const [form, setForm] = useState(() => {
    const first = initial(copy)
    // 위치가 없는 거점은 거리를 구할 수 없어 목록에 없다. 복사한 요청이 그런 거점이면 다시 고르게 한다.
    const known = (id: string) => (hubs.some((hub) => hub.hub_id === id) ? id : '')
    return { ...first, origin: known(first.origin), destination: known(first.destination) }
  })
  const create = useCreateRequest()
  // 숫자로 바꾸기 전의 입력을 구분한다. 빈칸과 0원은 서버 본문으로 변환하면 둘 다 0이 된다.
  const formKey = JSON.stringify(form)
  const { online } = useConnection()
  // 내용이 그대로일 때만 같은 번호로 다시 보낸다. 고친 뒤 같은 번호를 쓰면 서버가 바뀐 내용을 무시한다.
  const sent = useRef<{ id: string; body: string } | null>(null)
  // 이전 등록 오류는 그때 제출한 본문에만 적용한다. 조건 수정 후에는 오래된 오류를 숨긴다.
  const currentFailure = create.variables && JSON.stringify({ ...create.variables, submission_id: undefined }) === JSON.stringify(toBody(form, categories)) ? create.error : null
  const failure = currentFailure instanceof ApiError ? currentFailure : null
  // 서버 model/slots.py와 동일한 30분 간격(양 끝 포함)으로 먼저 확인한다.
  const slotCount = Math.floor((Date.parse(fromLocalInput(form.latest)) - Date.parse(fromLocalInput(form.preferred))) / (30 * 60_000)) + 1
  const wideWindow = form.mode === 'AUTO' && slotCount > 96
  const windowError = wideWindow ? `현재 ${slotCount}개 시각입니다. 30분 간격으로 최대 96개까지 비교할 수 있습니다. 허용 시간을 줄여 주세요.` : undefined

  const field = (name: Exclude<keyof Form, 'consolidation' | 'isCopy' | 'originPlace' | 'destinationPlace'>) => ({
    value: form[name],
    onChange: (event: { target: { value: string } }) =>
      setForm((before) => {
        const next = { ...before, [name]: event.target.value }
        // 희망 시각을 뒤로 옮기면 허용 시각도 함께 옮긴다. 같은 형식의 글자라 그대로 비교할 수 있다.
        return next.latest < next.preferred && name === 'preferred' ? { ...next, latest: next.preferred } : next
      }),
  })
  const errorOf = (name: keyof RequestCreate) => failure?.fields[name]?.join(' ')
  const quantityField = (
    <Field label="수량(개)" error={errorOf('quantity')}>
      <Input type="number" inputMode="numeric" required min={1} max={10000} step={1} {...field('quantity')} />
    </Field>
  )

  function submit(event: FormEvent) {
    event.preventDefault()
    if (wideWindow) return
    const body = toBody(form, categories)
    const text = JSON.stringify(body)
    if (sent.current?.body !== text) sent.current = { id: newId(), body: text }
    create.mutate({ ...body, submission_id: sent.current.id })
  }

  const byAddress = Boolean(form.originPlace || form.destinationPlace)
  const bothPlaces = Boolean((form.originPlace || form.origin) && (form.destinationPlace || form.destination))
  const route = useRoutePreview(bothPlaces ? placesOf(form) : null)
  const setPlace = (name: 'originPlace' | 'destinationPlace') => (place: Place | null) =>
    // 혼적은 거점을 기준으로 계산해서 주소로 등록하는 화물에는 아직 쓸 수 없다.
    setForm((before) => ({ ...before, [name]: place, consolidation: place ? false : before.consolidation }))
  const sign = (id: string, place: Place | null, area?: string): Hub | undefined =>
    place ? { hub_id: '', name: rough(place.address), address: place.address, area: area ?? '확인 중' } : hubs.find((item) => item.hub_id === id)
  const origin = sign(form.origin, form.originPlace, route.data?.origin_area)
  const destination = sign(form.destination, form.destinationPlace, route.data?.destination_area)

  return (
    <TwoColumns
      side={
        <section>
          <h2 className="mb-2 text-[17px] font-bold">기사 화면 미리보기</h2>
          {origin && destination ? (
            <div className="grid gap-3 rounded-2xl bg-white p-2 ring-1 ring-road-line">
              <RouteSign order={{ origin, destination, route_km: route.data?.route_km ?? null }} waiting={route.isError ? undefined : '거리 확인 중'} />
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
          <p className="mt-3 text-sm text-sub">
            {byAddress ? '배차 전에는 기사에게 대략적인 위치만 표시하며, 배차 후에는 전체 주소를 표시합니다.' : '등록 전에 확인한 도로 거리를 등록 후에도 적용합니다.'}
          </p>
        </section>
      }
    >
      <h1 className="text-2xl font-bold tracking-tight">새 화물 등록</h1>
      <form onSubmit={submit} className="grid gap-4 rounded-xl bg-white p-5 sm:grid-cols-2 lg:p-5.5">
        <PlaceField
          label="상차지" hubs={hubs} except={form.destinationPlace ? '' : form.destination} hub={form.origin} place={form.originPlace}
          onHub={(origin) => setForm((before) => ({ ...before, origin }))} onPlace={setPlace('originPlace')}
          error={errorOf('origin_hub_id') ?? errorOf('origin_address')}
        />
        <PlaceField
          label="하차지" hubs={hubs} except={form.originPlace ? '' : form.origin} hub={form.destination} place={form.destinationPlace}
          onHub={(destination) => setForm((before) => ({ ...before, destination }))} onPlace={setPlace('destinationPlace')}
          error={errorOf('destination_hub_id') ?? errorOf('destination_address')}
        />
        {bothPlaces && (
          <div aria-live="polite" className="rounded-lg bg-road/60 px-3.5 py-3 text-[15px] sm:col-span-2">
            {route.data ? (
              <>
                <p className="font-semibold">
                  도로 거리 {route.data.route_km.toLocaleString('ko-KR')}km, 약 {duration(route.data.drive_min)}
                  {route.data.toll_krw !== null && `, 통행료 ${won(route.data.toll_krw)}`}
                </p>
                {route.data.problem
                  ? <p role="alert" className="mt-1 font-medium text-brake whitespace-pre-line">{sentenceLines(route.data.problem)}{'\n'}예상 운임은 확인할 수 있습니다.</p>
                  : byAddress && <p className="mt-1 text-sub">가까운 거점({route.data.origin_hub!.area} → {route.data.destination_hub!.area})을 운행하는 기사에게 보냅니다.</p>}
              </>
            ) : route.isError ? (
              <p role="alert" className="flex flex-wrap items-center gap-2 text-brake whitespace-pre-line">
                {sentenceLines(route.error.message)}
                <Button variant="outline" size="sm" onClick={() => void route.refetch()}>다시 확인</Button>
              </p>
            ) : (
              <p className="text-sub">도로 거리를 확인하는 중</p>
            )}
          </div>
        )}
        <Field label="희망 상차 시각" error={errorOf('preferred_at')}>
          <Input type="datetime-local" required min={toLocalInput(serverNow())} {...field('preferred')} />
        </Field>
        <Field label="최종 상차 허용 시각" error={windowError ?? errorOf('latest_at')}>
          <Input type="datetime-local" required min={form.preferred} {...field('latest')} />
        </Field>
        <Field label="차종" error={errorOf('required_type')}
          hint={form.kind === 'CHILLED_FOOD' && form.type !== 'COLD' && !errorOf('required_type')
            ? { id: 'chilled-cargo-hint', text: '냉장 식품은 냉장 차량을 선택해 주세요.' } : undefined}>
          <NativeSelect aria-describedby={form.kind === 'CHILLED_FOOD' && form.type !== 'COLD' && !errorOf('required_type') ? 'chilled-cargo-hint' : undefined}
            {...field('type')}><option value="DRY">일반</option><option value="COLD">냉장</option></NativeSelect>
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
            ...placesOf(form),
            required_type: form.type === 'COLD' ? 'COLD' : 'DRY',
            weight_kg: Number(form.weight),
            ...(form.kind && { category_code: form.kind }),
          }}
          value={form.fare}
          comparison={form.mode === 'AUTO' && !wideWindow ? { request: toBody(form, categories), formKey } : undefined}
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
            disabled={byAddress}
            onChange={(event) => {
              const consolidation = event.target.checked
              setForm((before) => ({
                ...before, consolidation,
                sizeMode: consolidation && before.sizeMode === 'NONE' ? 'DIMENSIONS' : before.sizeMode,
              }))
            }}
          />
          <span>
            다른 화물과 함께 실어도 됩니다
            <span className="block text-sm font-normal text-sub">{byAddress ? '주소로 등록하는 화물은 아직 혼적할 수 없습니다.' : '선택하지 않으면 혼적하지 않습니다.'}</span>
          </span>
        </label>
        <Field label="화물 크기 입력" hint={form.sizeMode ? undefined : {
          id: 'copy-size-help', text: '이전 요청의 크기와 수량을 모두 확인할 수 없습니다. 입력 방식을 직접 선택하고 수량을 확인해 주세요.',
        }}>
          <NativeSelect required aria-describedby={form.sizeMode ? undefined : 'copy-size-help'} {...field('sizeMode')}>
            {!form.sizeMode && <option value="" disabled>입력 방식 선택</option>}
            {!form.consolidation && <option value="NONE">입력하지 않음</option>}
            <option value="VOLUME">전체 부피 입력</option>
            <option value="DIMENSIONS">한 개의 크기와 수량 입력</option>
          </NativeSelect>
        </Field>
        {form.isCopy && form.sizeMode !== 'DIMENSIONS' && quantityField}
        {form.sizeMode === 'VOLUME' && (
          <Field label="부피(m³)" error={errorOf('volume_m3')}
            hint={{ id: 'volume-help', text: form.consolidation ? '전체 부피만 입력하면 단일 배차는 가능하지만 혼적 검색에는 개별 치수와 수량이 필요합니다.' : '전체 부피만 검사합니다. 개별 화물의 적재 가능 여부를 확인하려면 치수와 수량을 입력해 주세요.' }}>
            <Input type="number" inputMode="decimal" required min={0.0001} max={99999999.9999} step={0.0001}
              aria-describedby="volume-help" {...field('volume')} />
          </Field>
        )}
        {form.sizeMode === 'DIMENSIONS' && (
          <fieldset className="min-w-0 sm:col-span-2">
            <legend className="font-semibold">포장한 화물 한 개의 크기</legend>
            <p className="mb-2 text-sm text-sub whitespace-pre-line">크기가 같은 화물만 묶어서 입력해 주세요.{'\n'}중량은 전체 화물 기준입니다.</p>
            <div className="grid grid-cols-2 gap-3">
              {([['length', '가로'], ['width', '세로'], ['height', '높이']] as const).map(([name, label]) => (
                <Field key={name} label={`${label}(cm)`} error={errorOf(`${name}_cm`)}>
                  <Input type="number" inputMode="decimal" required min={0.1} max={99999.9} step={0.1} {...field(name)} />
                </Field>
              ))}
              {quantityField}
            </div>
          </fieldset>
        )}
        {form.consolidation && (
          <Field label="배송 마감" error={errorOf('delivery_deadline_at')}>
            <Input type="datetime-local" required min={form.latest} {...field('deadline')} />
          </Field>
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
          disabled={!online || create.isPending || wideWindow}
          choose={(pickup) => setForm((before) => ({ ...before, preferred: toLocalInput(new Date(pickup)) }))}
        />}
        <p className="rounded-lg bg-road/60 px-3.5 py-3 text-[15px] text-sub sm:col-span-2 whitespace-pre-line">
          {sentenceLines(form.mode === 'DIRECT' ? '직접 배차로 등록합니다. 조건에 맞는 기사가 콜 목록에서 수락할 수 있습니다.' : '등록과 동시에 최신 운행 조건에 맞는 기사를 찾습니다.')}
        </p>
        {currentFailure && (
          <p role="alert" className="rounded-lg bg-brake-tint px-3.5 py-3 text-[15px] text-[#7d1d0c] sm:col-span-2 whitespace-pre-line">
            {sentenceLines(currentFailure.message)}
          </p>
        )}
        <Button type="submit" className="sm:col-span-2" disabled={create.isPending || !online || wideWindow || Boolean(byAddress && route.data?.problem)}>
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
      {preview.isError && <p className="whitespace-pre-line" role="alert">후보를 확인하지 못했습니다.{'\n'}{sentenceLines(preview.error.message)}</p>}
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
