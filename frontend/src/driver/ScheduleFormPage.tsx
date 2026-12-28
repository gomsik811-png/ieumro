import { useState, type FormEvent } from 'react'
import { Link, useSearchParams } from 'react-router'
import { nextDay, useAvailability, useSaveAvailability, vehiclesOf, type AvailabilityInput } from '@/features/availability'
import { useConnection } from '@/features/connection'
import { useHubs } from '@/features/requests'
import { serverNow } from '@/shared/api/clock'
import { ApiError } from '@/shared/api/error'
import type { Hub, Vehicle } from '@/shared/api/types'
import { fromLocalInput, kg, toLocalInput, vehicleType } from '@/shared/state/format'
import { Button } from '@/shared/ui/base/button'
import { Input, NativeSelect } from '@/shared/ui/base/input'
import { Field } from '@/shared/ui/Field'
import { HubSelect } from '@/shared/ui/HubSelect'
import { Loading, LoadFailed } from '@/shared/ui/StatePanel'
import { DriverPage } from './DriverLayout'

const NEW = 'new'
const back = <Link to="/driver/me" className="inline-flex min-h-10 items-center font-semibold text-sign">내 정보로</Link>

type Form = {
  vehicle: string
  plate: string
  type: string
  capacity: string
  volume: string
  length: string
  width: string
  height: string
  origin: string
  destination: string
  from: string
  to: string
  deadhead: string
  approach: string
  preference: string
}

function initial(vehicles: Vehicle[], copy: AvailabilityInput | null): Form {
  const tomorrow = toLocalInput(new Date(serverNow().getTime() + 24 * 3_600_000)).slice(0, 10)
  const local = (iso: string) => toLocalInput(new Date(iso))
  return {
    vehicle: copy?.vehicle.plate_no ?? vehicles[0]?.plate_no ?? NEW,
    plate: '',
    type: 'DRY',
    capacity: '',
    volume: '',
    length: '',
    width: '',
    height: '',
    origin: copy?.origin_hub_id ?? '',
    destination: copy?.destination_hub_id ?? '',
    from: copy ? local(copy.available_from) : `${tomorrow}T08:00`,
    to: copy ? local(copy.available_to) : `${tomorrow}T18:00`,
    deadhead: copy ? String(Number(copy.deadhead_km)) : '',
    approach: copy ? String(copy.approach_min) : '',
    preference: String(copy?.prefers_destination ?? null),
  }
}

function toInput(form: Form, vehicles: Vehicle[]): AvailabilityInput {
  const chosen = vehicles.find((vehicle) => vehicle.plate_no === form.vehicle)
  const bay = form.length && form.width && form.height
  const vehicle: AvailabilityInput['vehicle'] = chosen ?? {
    plate_no: form.plate.trim(),
    vehicle_type: form.type === 'COLD' ? 'COLD' : 'DRY',
    capacity_kg: Number(form.capacity),
    ...(form.volume && { capacity_volume_m3: form.volume }),
    ...(bay && { cargo_bay_length_m: form.length, cargo_bay_width_m: form.width, cargo_bay_height_m: form.height }),
  }
  return {
    vehicle,
    origin_hub_id: form.origin,
    destination_hub_id: form.destination,
    available_from: fromLocalInput(form.from),
    available_to: fromLocalInput(form.to),
    deadhead_km: form.deadhead,
    approach_min: Number(form.approach),
    prefers_destination: form.preference === 'null' ? null : form.preference === 'true',
  }
}

/** DR10 운행 일정 추가. ?copy=<id>면 그 일정을 다음 날로 옮겨 채운다. */
export function ScheduleFormPage() {
  const rows = useAvailability()
  const hubs = useHubs()
  const [params] = useSearchParams()
  const copyId = params.get('copy')

  if (rows.isPending || hubs.isPending) return <DriverPage title="운행 일정 추가" back={back}><Loading rows={2} /></DriverPage>
  const failed = rows.error ?? hubs.error
  if (!rows.data || !hubs.data) {
    return (
      <DriverPage title="운행 일정 추가" back={back}>
        <LoadFailed message={failed?.message ?? ''} onRetry={() => void Promise.all([rows.refetch(), hubs.refetch()])} />
      </DriverPage>
    )
  }
  const source = rows.data.find((row) => row.availability_id === copyId)
  const copy = source ? nextDay(source, serverNow()) : null
  return <ScheduleForm key={copyId ?? NEW} vehicles={vehiclesOf(rows.data)} hubs={hubs.data} copy={copy} />
}

function ScheduleForm({ vehicles, hubs, copy }: { vehicles: Vehicle[]; hubs: Hub[]; copy: AvailabilityInput | null }) {
  const [form, setForm] = useState(() => initial(vehicles, copy))
  const [order, setOrder] = useState<string | null>(null)
  const save = useSaveAvailability()
  const { online } = useConnection()
  const failure = save.error instanceof ApiError ? save.error : null
  const isNew = form.vehicle === NEW

  const field = (name: keyof Form) => ({
    value: form[name],
    onChange: (event: { target: { value: string } }) => setForm((before) => ({ ...before, [name]: event.target.value })),
  })
  // 차량 칸의 오류는 vehicle 아래에 한 단계 더 들어 있다.
  const fields = (failure?.fields ?? {}) as Record<string, string[] | Record<string, string[]>>
  const errorOf = (name: string) => {
    const found = fields[name]
    return Array.isArray(found) ? found.join(' ') : undefined
  }
  const vehicleError = (name: string) => {
    const nested = fields.vehicle
    const found = nested && !Array.isArray(nested) ? nested[name] : undefined
    if (name === 'plate_no' && failure?.code === 'VEHICLE_MISMATCH') return failure.message
    return found?.join(' ')
  }
  const hubError = failure?.code === 'INVALID_HUB' ? failure.message : undefined
  const general = failure && !['INVALID_INPUT', 'VEHICLE_MISMATCH', 'INVALID_HUB'].includes(failure.code) ? failure.message : null

  function submit(event: FormEvent) {
    event.preventDefault()
    if (form.to <= form.from) {
      setOrder('근무 종료는 시작보다 늦어야 합니다.')
      return
    }
    setOrder(null)
    save.mutate(toInput(form, vehicles))
  }

  return (
    <DriverPage
      title={copy ? '운행 일정 복사' : '운행 일정 추가'}
      back={back}
      foot={<Button type="submit" form="schedule" className="w-full" disabled={save.isPending || !online}>저장</Button>}
    >
      {copy && <p className="px-1 text-[15px] text-sub">같은 조건을 다음 날로 옮겼습니다. 날짜를 확인해 주세요.</p>}
      <form id="schedule" onSubmit={submit} className="grid gap-4 rounded-xl bg-white p-4">
        <Field label="근무 시작" error={errorOf('available_from')}>
          <Input type="datetime-local" required min={toLocalInput(serverNow())} {...field('from')} />
        </Field>
        <Field label="근무 종료" error={order ?? errorOf('available_to')}>
          <Input type="datetime-local" required min={form.from} {...field('to')} />
        </Field>

        <Field label="차량" error={isNew ? undefined : vehicleError('plate_no')}>
          <NativeSelect {...field('vehicle')}>
            {vehicles.map((vehicle) => (
              <option key={vehicle.plate_no} value={vehicle.plate_no}>
                {vehicle.plate_no} · {vehicleType(vehicle.vehicle_type)} {kg(vehicle.capacity_kg)}
              </option>
            ))}
            <option value={NEW}>새 차량 등록</option>
          </NativeSelect>
        </Field>
        {isNew && (
          <fieldset className="grid gap-4 rounded-lg border border-road-line p-3">
            <legend className="px-1 text-[15px] font-semibold">새 차량</legend>
            <Field label="차량번호" error={vehicleError('plate_no')}>
              <Input required maxLength={20} placeholder="예: 12가3456" {...field('plate')} />
            </Field>
            <Field label="차종" error={vehicleError('vehicle_type')}>
              <NativeSelect {...field('type')}><option value="DRY">일반</option><option value="COLD">냉장</option></NativeSelect>
            </Field>
            <Field label="적재 한도(kg)" error={vehicleError('capacity_kg')}>
              <Input type="number" inputMode="numeric" required min={1} step={1} {...field('capacity')} />
            </Field>
            <Field
              label="적재 부피(m³)"
              hint={{ id: 'volume-hint', text: '비워 두면 부피를 입력한 화물은 받을 수 없습니다.' }}
              error={vehicleError('capacity_volume_m3')}
            >
              <Input type="number" inputMode="decimal" min={0.0001} step={0.0001} aria-describedby="volume-hint" {...field('volume')} />
            </Field>
            <p className="text-[15px] font-semibold">적재함 안쪽 크기(m) · 선택</p>
            <div className="grid grid-cols-3 gap-2">
              <Field label="길이" error={vehicleError('cargo_bay_length_m')}>
                <Input type="number" inputMode="decimal" min={0.001} step={0.001} required={Boolean(form.width || form.height)} {...field('length')} />
              </Field>
              <Field label="너비" error={vehicleError('cargo_bay_width_m')}>
                <Input type="number" inputMode="decimal" min={0.001} step={0.001} required={Boolean(form.length || form.height)} {...field('width')} />
              </Field>
              <Field label="높이" error={vehicleError('cargo_bay_height_m')}>
                <Input type="number" inputMode="decimal" min={0.001} step={0.001} required={Boolean(form.length || form.width)} {...field('height')} />
              </Field>
            </div>
          </fieldset>
        )}

        <Field label="출발 거점" error={hubError ?? errorOf('origin_hub_id')}>
          <HubSelect hubs={hubs} except={form.destination} {...field('origin')} />
        </Field>
        <Field label="도착 거점" error={errorOf('destination_hub_id')}>
          <HubSelect hubs={hubs} except={form.origin} {...field('destination')} />
        </Field>
        <Field
          label="상차지까지 거리(km)"
          hint={{ id: 'deadhead-hint', text: '시연 값입니다. 나중에는 위치로 자동 계산합니다.' }}
          error={errorOf('deadhead_km')}
        >
          <Input type="number" inputMode="decimal" required min={0} step={0.001} aria-describedby="deadhead-hint" {...field('deadhead')} />
        </Field>
        <Field label="상차지까지 이동 시간(분)" error={errorOf('approach_min')}>
          <Input type="number" inputMode="numeric" required min={0} max={1440} step={1} {...field('approach')} />
        </Field>
        <Field label="도착지 선호" error={errorOf('prefers_destination')}>
          <NativeSelect {...field('preference')}>
            <option value="true">선호</option>
            <option value="null">상관없음</option>
            <option value="false">선호하지 않음</option>
          </NativeSelect>
        </Field>
        {general && <p role="alert" className="text-[15px] font-medium text-brake">{general}</p>}
      </form>
    </DriverPage>
  )
}
