import { sentenceLines } from '@/shared/ui/sentenceLines'
import { useState, type FormEvent } from 'react'
import { Link, useParams, useSearchParams } from 'react-router'
import { useConnection } from '@/features/connection'
import { useSaveVehicle, useVehicleCodes, useVehicles } from '@/features/vehicles'
import { ApiError } from '@/shared/api/error'
import type { MyVehicle, VehicleCodes, VehicleInput } from '@/shared/api/types'
import { Button } from '@/shared/ui/base/button'
import { Input } from '@/shared/ui/base/input'
import { ChipRadio } from '@/shared/ui/ChipRadio'
import { Field } from '@/shared/ui/Field'
import { Loading, LoadFailed, StatePanel } from '@/shared/ui/StatePanel'
import { DriverPage } from './DriverLayout'

const back = <Link to="/driver/me" className="inline-flex min-h-10 items-center font-semibold text-sign">내 정보로</Link>

/** 톤급을 고르면 미리 채울 적재 한도. 제안값이라 기사가 고칠 수 있다. */
const TONNAGE_KG: Record<string, number> = { T0_5: 500, T1: 1000, T1_4: 1400, T2_5: 2500, T3_5: 3500, T5: 5000, T11: 11000 }

const TEMPERATURES = [{ code: 'DRY', name: '일반' }, { code: 'COLD', name: '냉장' }]

type Form = Record<'plate' | 'body' | 'tonnage' | 'type' | 'capacity' | 'volume' | 'length' | 'width' | 'height' | 'doorWidth' | 'doorHeight', string>

function initial(vehicle?: MyVehicle): Form {
  // 서버는 7.0000처럼 소수점 넷째 자리까지 보낸다.
  const size = (value?: string | null) => (value ? String(Number(value)) : '')
  return {
    plate: vehicle?.plate_no ?? '',
    body: vehicle?.body_type ?? '',
    tonnage: vehicle?.tonnage_class ?? '',
    type: vehicle?.vehicle_type ?? 'DRY',
    capacity: vehicle ? String(vehicle.capacity_kg) : '',
    volume: size(vehicle?.capacity_volume_m3),
    length: size(vehicle?.cargo_bay_length_m),
    width: size(vehicle?.cargo_bay_width_m),
    height: size(vehicle?.cargo_bay_height_m),
    doorWidth: size(vehicle?.door_width_m),
    doorHeight: size(vehicle?.door_height_m),
  }
}

const toInput = (form: Form): VehicleInput => ({
  plate_no: form.plate.trim(),
  body_type: form.body,
  tonnage_class: form.tonnage,
  vehicle_type: form.type === 'COLD' ? 'COLD' : 'DRY',
  capacity_kg: Number(form.capacity),
  // 수정할 때 지운 값도 저장되도록 빈칸은 null로 보낸다.
  capacity_volume_m3: form.volume || null,
  cargo_bay_length_m: form.length || null,
  cargo_bay_width_m: form.width || null,
  cargo_bay_height_m: form.height || null,
  door_width_m: form.doorWidth || null,
  door_height_m: form.doorHeight || null,
})

/** DR10 차량 등록과 수정. 등록할 때 ?next=schedule이면 저장한 뒤 일정 추가로 돌아간다. */
export function VehicleFormPage() {
  const { vehicleId } = useParams()
  const [params] = useSearchParams()
  const codes = useVehicleCodes()
  const vehicles = useVehicles()
  const title = vehicleId === undefined ? '차량 등록' : '차량 수정'

  if (codes.data && vehicles.data) {
    const vehicle = vehicles.data.find((item) => item.vehicle_id === vehicleId)
    if (vehicleId !== undefined && !vehicle) {
      return <DriverPage title={title} back={back}><StatePanel title="차량을 찾을 수 없습니다">내 정보에서 차량을 다시 골라 주세요.</StatePanel></DriverPage>
    }
    const next = params.get('next') === 'schedule' ? '/driver/me/schedule/new' : '/driver/me'
    return <VehicleForm key={vehicleId} title={title} vehicle={vehicle} codes={codes.data} next={next} />
  }
  const failed = codes.error ?? vehicles.error
  return (
    <DriverPage title={title} back={back}>
      {failed
        ? <LoadFailed message={failed.message} onRetry={() => void Promise.all([codes.refetch(), vehicles.refetch()])} />
        : <Loading rows={2} />}
    </DriverPage>
  )
}

function VehicleForm({ title, vehicle, codes, next }: { title: string; vehicle?: MyVehicle; codes: VehicleCodes; next: string }) {
  const [form, setForm] = useState(() => initial(vehicle))
  const save = useSaveVehicle(vehicle?.vehicle_id, next)
  const { online } = useConnection()
  const failure = save.error instanceof ApiError ? save.error : null

  const set = (name: keyof Form) => (value: string) => setForm((before) => ({ ...before, [name]: value }))
  const field = (name: keyof Form) => ({
    value: form[name],
    onChange: (event: { target: { value: string } }) => set(name)(event.target.value),
  })
  // 같은 코드가 번호를 그대로 둔 수정에서 오면 다른 기사도 쓰는 차량이라는 뜻이라, 번호 칸의 오류가 아니다.
  const plateTaken = failure?.code === 'VEHICLE_MISMATCH' && save.variables?.plate_no !== vehicle?.plate_no
  const errorOf = (name: keyof VehicleInput) =>
    name === 'plate_no' && plateTaken ? failure.message : failure?.fields[name]?.join(' ')
  const general = save.error && !plateTaken && failure?.code !== 'INVALID_INPUT' ? save.error.message : null

  /** 적재 한도가 비었거나 앞서 고른 톤급이 채운 값 그대로일 때만 새 값으로 바꾼다. 직접 넣은 값은 지킨다. */
  const pickTonnage = (code: string) =>
    setForm((before) => {
      const untouched = !before.capacity || Number(before.capacity) === TONNAGE_KG[before.tonnage]
      const suggested = TONNAGE_KG[code]
      return { ...before, tonnage: code, ...(untouched && suggested && { capacity: String(suggested) }) }
    })

  function submit(event: FormEvent) {
    event.preventDefault()
    save.mutate(toInput(form))
  }

  return (
    <DriverPage
      title={title}
      back={back}
      foot={
        <div className="grid w-full gap-2">
          {general && <p role="alert" className="text-[15px] font-medium text-brake whitespace-pre-line">{sentenceLines(general)}</p>}
          <Button type="submit" form="vehicle" className="w-full" disabled={save.isPending || !online}>저장</Button>
        </div>
      }
    >
      <form id="vehicle" onSubmit={submit} className="grid gap-4 rounded-xl bg-white p-4">
        <Field label="차량번호" error={errorOf('plate_no')}>
          <Input required maxLength={20} placeholder="예: 12가3456" {...field('plate')} />
        </Field>
        <ChipRadio label="적재함 형태" name="body_type" options={codes.body_types} value={form.body} onChange={set('body')} error={errorOf('body_type')} />
        <ChipRadio label="톤급" name="tonnage_class" options={codes.tonnage_classes} value={form.tonnage} onChange={pickTonnage} error={errorOf('tonnage_class')} />
        <Field
          label="적재 한도(kg)"
          hint={{ id: 'capacity-hint', text: '톤급을 선택하면 자동으로 입력됩니다. 실제 적재 한도와 다르면 수정해 주세요.' }}
          error={errorOf('capacity_kg')}
        >
          <Input type="number" inputMode="numeric" required min={1} step={1} aria-describedby="capacity-hint" {...field('capacity')} />
        </Field>
        <ChipRadio label="온도" name="vehicle_type" options={TEMPERATURES} value={form.type} onChange={set('type')} error={errorOf('vehicle_type')} />
        <Field
          label="적재 부피(m³)"
          hint={{ id: 'volume-hint', text: '비워 두면 부피를 입력한 화물은 받을 수 없습니다.' }}
          error={errorOf('capacity_volume_m3')}
        >
          <Input type="number" inputMode="decimal" min={0.0001} step={0.0001} aria-describedby="volume-hint" {...field('volume')} />
        </Field>
        <fieldset className="min-w-0">
          <legend className="mb-1.5 text-[15px] font-semibold">적재함 내부 치수(m) · 선택</legend>
          <div className="grid grid-cols-3 gap-2">
            <Field label="길이" error={errorOf('cargo_bay_length_m')}>
              <Input type="number" inputMode="decimal" min={0.001} step={0.001} required={Boolean(form.width || form.height)} {...field('length')} />
            </Field>
            <Field label="너비" error={errorOf('cargo_bay_width_m')}>
              <Input type="number" inputMode="decimal" min={0.001} step={0.001} required={Boolean(form.length || form.height)} {...field('width')} />
            </Field>
            <Field label="높이" error={errorOf('cargo_bay_height_m')}>
              <Input type="number" inputMode="decimal" min={0.001} step={0.001} required={Boolean(form.length || form.width)} {...field('height')} />
            </Field>
          </div>
        </fieldset>
        <fieldset className="min-w-0" aria-describedby="door-hint">
          <legend className="mb-1.5 text-[15px] font-semibold">적재함 문 크기(m) · 선택</legend>
          <div className="grid grid-cols-2 gap-2">
            <Field label="문 너비" error={errorOf('door_width_m')}>
              <Input type="number" inputMode="decimal" min={0.001} step={0.001} required={Boolean(form.doorHeight)} {...field('doorWidth')} />
            </Field>
            <Field label="문 높이" error={errorOf('door_height_m')}>
              <Input type="number" inputMode="decimal" min={0.001} step={0.001} required={Boolean(form.doorWidth)} {...field('doorHeight')} />
            </Field>
          </div>
          <p id="door-hint" className="mt-1.5 text-sm text-sub">함께 실을 화물을 찾으려면 적재 부피, 적재함 크기, 문 크기가 모두 필요합니다.</p>
        </fieldset>
      </form>
    </DriverPage>
  )
}
