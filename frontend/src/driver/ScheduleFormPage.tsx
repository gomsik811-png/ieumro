import { useState, type FormEvent } from 'react'
import { Link, useNavigate, useParams, useSearchParams } from 'react-router'
import {
  nextDay,
  useAvailability,
  useSaveAvailability,
  useUpdateAvailability,
  type AvailabilityChange,
  type AvailabilityInput,
} from '@/features/availability'
import { useConnection } from '@/features/connection'
import { useHubs } from '@/features/requests'
import { codeName, useVehicleCodes, useVehicles } from '@/features/vehicles'
import { serverNow } from '@/shared/api/clock'
import { ApiError } from '@/shared/api/error'
import type { Availability, Hub, MyVehicle, Vehicle, VehicleCodes } from '@/shared/api/types'
import { fromLocalInput, kg, toLocalInput } from '@/shared/state/format'
import { Button } from '@/shared/ui/base/button'
import { Input, NativeSelect } from '@/shared/ui/base/input'
import { Field } from '@/shared/ui/Field'
import { HubSelect } from '@/shared/ui/HubSelect'
import { Loading, LoadFailed, StatePanel } from '@/shared/ui/StatePanel'
import { DriverPage } from './DriverLayout'

const back = <Link to="/driver/me" className="inline-flex min-h-10 items-center font-semibold text-sign">내 정보로</Link>

type Form = {
  vehicle: string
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
    vehicle: (vehicles.find((item) => item.vehicle_id === copy?.vehicle_id) ?? vehicles[0])?.vehicle_id ?? '',
    origin: copy?.origin_hub_id ?? '',
    destination: copy?.destination_hub_id ?? '',
    from: copy ? local(copy.available_from) : `${tomorrow}T08:00`,
    to: copy ? local(copy.available_to) : `${tomorrow}T18:00`,
    deadhead: copy ? String(Number(copy.deadhead_km)) : '',
    approach: copy ? String(copy.approach_min) : '',
    preference: String(copy?.prefers_destination ?? null),
  }
}

const toInput = (form: Form): AvailabilityInput => ({
  vehicle_id: form.vehicle,
  origin_hub_id: form.origin,
  destination_hub_id: form.destination,
  available_from: fromLocalInput(form.from),
  available_to: fromLocalInput(form.to),
  deadhead_km: form.deadhead,
  approach_min: Number(form.approach),
  prefers_destination: form.preference === 'null' ? null : form.preference === 'true',
})

/** 처음 연 값과 달라진 칸만 보낸다. 거리 6과 6.000처럼 모양만 다른 값은 바뀐 것으로 보지 않는다. */
function toChange(form: Form, before: Form): AvailabilityChange {
  const { vehicle_id: _vehicle, ...input } = toInput(form)
  const changed = {
    origin_hub_id: form.origin !== before.origin,
    destination_hub_id: form.destination !== before.destination,
    available_from: form.from !== before.from,
    available_to: form.to !== before.to,
    deadhead_km: form.deadhead !== before.deadhead,
    approach_min: form.approach !== before.approach,
    prefers_destination: form.preference !== before.preference,
  }
  return Object.fromEntries(Object.entries(input).filter(([name]) => changed[name as keyof typeof changed]))
}

/** DR10 운행 일정 추가와 수정. ?copy=<id>면 그 일정을 다음 날로 옮겨 채운다. */
export function ScheduleFormPage() {
  const rows = useAvailability()
  const hubs = useHubs()
  const vehicles = useVehicles()
  const codes = useVehicleCodes()
  const [params] = useSearchParams()
  const copyId = params.get('copy')
  const { availabilityId } = useParams()
  const title = availabilityId === undefined ? '운행 일정 추가' : '운행 일정 수정'

  if (!rows.data || !hubs.data || (availabilityId === undefined && !vehicles.data)) {
    const failed = rows.error ?? hubs.error ?? vehicles.error
    const retry = () => void Promise.all([rows.refetch(), hubs.refetch(), vehicles.refetch()])
    return (
      <DriverPage title={title} back={back}>
        {failed ? <LoadFailed message={failed.message} onRetry={retry} /> : <Loading rows={2} />}
      </DriverPage>
    )
  }
  if (availabilityId !== undefined) {
    const row = rows.data.find((item) => item.availability_id === availabilityId)
    if (row) return <EditSchedule key={availabilityId} row={row} hubs={hubs.data} />
    return (
      <DriverPage title={title} back={back}>
        <StatePanel title="운행 일정을 찾을 수 없습니다">이미 지운 일정일 수 있습니다. 내 정보에서 다시 골라 주세요.</StatePanel>
      </DriverPage>
    )
  }
  // 새 일정은 내 차량 중에서 고른다. 수정은 차량이 정해져 있어 차량 목록을 기다리지 않는다.
  if (!vehicles.data?.length) {
    return (
      <DriverPage title={title} back={back}>
        <StatePanel
          title="먼저 차량을 등록해 주세요"
          action={<Button asChild className="w-full"><Link to="/driver/me/vehicles/new?next=schedule">차량 등록</Link></Button>}
        >
          일정마다 운행할 차량을 골라야 합니다. 차량을 저장하면 이 화면으로 돌아옵니다.
        </StatePanel>
      </DriverPage>
    )
  }
  const source = rows.data.find((row) => row.availability_id === copyId)
  const copy = source ? nextDay(source, serverNow()) : null
  return <AddSchedule key={copyId} vehicles={vehicles.data} codes={codes.data} hubs={hubs.data} copy={copy} />
}

function AddSchedule({ vehicles, codes, hubs, copy }: { vehicles: MyVehicle[]; codes?: VehicleCodes; hubs: Hub[]; copy: AvailabilityInput | null }) {
  const [first] = useState(() => initial(vehicles, copy))
  const save = useSaveAvailability()
  return (
    <ScheduleForm
      title={copy ? '운행 일정 복사' : '운행 일정 추가'}
      note={copy ? '같은 조건을 다음 날로 옮겼습니다. 날짜를 확인해 주세요.' : undefined}
      first={first}
      vehicles={vehicles}
      codes={codes}
      hubs={hubs}
      save={save}
      onSave={(form) => save.mutate(toInput(form))}
    />
  )
}

function EditSchedule({ row, hubs }: { row: Availability; hubs: Hub[] }) {
  // 입력하는 동안 목록을 다시 불러와도 처음 연 값과 비교한다.
  const [first] = useState(() => initial([row.vehicle], { ...row, vehicle_id: row.vehicle.vehicle_id }))
  const save = useUpdateAvailability(row.availability_id)
  const navigate = useNavigate()
  return (
    <ScheduleForm
      title="운행 일정 수정"
      first={first}
      vehicles={[row.vehicle]}
      hubs={hubs}
      save={save}
      editing
      onSave={(form) => {
        const change = toChange(form, first)
        if (Object.keys(change).length === 0) void navigate('/driver/me')
        else save.mutate(change)
      }}
    />
  )
}

/** 일정에 붙어 온 차량에는 적재함 형태가 없다. */
type ScheduleVehicle = Vehicle & Partial<Pick<MyVehicle, 'body_type'>>

type ScheduleFormProps = {
  title: string
  note?: string
  first: Form
  vehicles: ScheduleVehicle[]
  codes?: VehicleCodes
  hubs: Hub[]
  save: { error: Error | null; isPending: boolean }
  /** 수정할 때는 차량을 바꿀 수 없고, 이미 시작한 근무도 고칠 수 있다. */
  editing?: boolean
  onSave: (form: Form) => void
}

function ScheduleForm({ title, note, first, vehicles, codes, hubs, save, editing = false, onSave }: ScheduleFormProps) {
  const [form, setForm] = useState(first)
  const [order, setOrder] = useState<string | null>(null)
  const { online } = useConnection()
  const failure = save.error instanceof ApiError ? save.error : null

  const field = (name: keyof Form) => ({
    value: form[name],
    onChange: (event: { target: { value: string } }) => setForm((before) => ({ ...before, [name]: event.target.value })),
  })
  const errorOf = (name: string) => failure?.fields[name]?.join(' ')
  const hubError = failure?.code === 'INVALID_HUB' ? failure.message : undefined
  const general = failure && !['INVALID_INPUT', 'INVALID_HUB'].includes(failure.code) ? failure.message : null

  function submit(event: FormEvent) {
    event.preventDefault()
    if (form.to <= form.from) {
      setOrder('근무 종료는 시작보다 늦어야 합니다.')
      return
    }
    setOrder(null)
    onSave(form)
  }

  return (
    <DriverPage
      title={title}
      back={back}
      foot={<Button type="submit" form="schedule" className="w-full" disabled={save.isPending || !online}>저장</Button>}
    >
      {note && <p className="px-1 text-[15px] text-sub">{note}</p>}
      <form id="schedule" onSubmit={submit} className="grid gap-4 rounded-xl bg-white p-4">
        <Field label="근무 시작" error={errorOf('available_from')}>
          <Input type="datetime-local" required min={editing ? undefined : toLocalInput(serverNow())} {...field('from')} />
        </Field>
        <Field label="근무 종료" error={order ?? errorOf('available_to')}>
          <Input type="datetime-local" required min={form.from} {...field('to')} />
        </Field>

        <Field
          label="차량"
          hint={editing ? { id: 'vehicle-hint', text: '차량을 바꾸려면 이 일정을 지우고 새로 등록해 주세요.' } : undefined}
          error={errorOf('vehicle_id')}
        >
          <NativeSelect required disabled={editing} aria-describedby={editing ? 'vehicle-hint' : undefined} {...field('vehicle')}>
            {vehicles.map((vehicle) => (
              <option key={vehicle.vehicle_id} value={vehicle.vehicle_id}>
                {[vehicle.plate_no, codeName(codes?.body_types, vehicle.body_type ?? null), kg(vehicle.capacity_kg)].filter(Boolean).join(' · ')}
              </option>
            ))}
          </NativeSelect>
        </Field>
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
        <Field label="도착지 선호" hint={{ id: 'legacy-preference-hint', text: '기존 운행 정보용입니다. 새 자동 추천은 내 정보의 선호 지역을 사용합니다.' }} error={errorOf('prefers_destination')}>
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
