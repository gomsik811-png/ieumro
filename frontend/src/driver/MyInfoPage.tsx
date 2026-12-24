import type { ReactNode } from 'react'
import { Link } from 'react-router'
import { splitSchedules, useAvailability, vehiclesOf } from '@/features/availability'
import { useHubs } from '@/features/requests'
import { useLogout, useMe } from '@/features/session'
import { serverNow } from '@/shared/api/clock'
import type { Availability, Hub, Vehicle } from '@/shared/api/types'
import { clock, day, duration, kg, km, vehicleType } from '@/shared/state/format'
import { Button } from '@/shared/ui/base/button'
import { FactList } from '@/shared/ui/FactList'
import { Loading, LoadFailed } from '@/shared/ui/StatePanel'
import { DriverPage } from './DriverLayout'

const PREFERENCE: Record<string, string> = { true: '선호', false: '선호하지 않음', null: '상관없음' }

/** DR10 내 정보. 기본 정보, 내 차량, 운행 일정, 계정 순서로 보여 준다. */
export function MyInfoPage() {
  const me = useMe()
  const rows = useAvailability()
  const hubs = useHubs()
  const logout = useLogout()
  const { upcoming, past } = splitSchedules(rows.data ?? [], serverNow())
  const vehicles = vehiclesOf(rows.data ?? [])

  return (
    <DriverPage title="내 정보">
      <Card title="기본 정보">
        <FactList
          facts={[
            { label: '이름', value: me.data?.display_name ?? '—' },
            { label: '아이디', value: me.data?.username ?? '—' },
          ]}
        />
      </Card>

      <Card title="내 차량">
        {rows.data && vehicles.length === 0 && (
          <p className="text-[15px] text-sub">운행 일정을 등록할 때 차량도 함께 등록됩니다.</p>
        )}
        <ul className="grid gap-2">
          {vehicles.map((vehicle) => <VehicleItem key={vehicle.plate_no} vehicle={vehicle} />)}
        </ul>
      </Card>

      <Card
        title="운행 일정"
        action={<Button asChild size="sm" variant="outline"><Link to="/driver/me/schedule/new">일정 추가</Link></Button>}
      >
        {rows.isPending && <Loading rows={1} />}
        {rows.isError && !rows.data && <LoadFailed message={rows.error.message} onRetry={() => void rows.refetch()} />}
        {rows.data && upcoming.length === 0 && (
          <p className="text-[15px] text-sub">근무 시간을 등록해야 콜을 받을 수 있습니다.</p>
        )}
        <ul className="grid gap-2">
          {upcoming.map((row) => <ScheduleItem key={row.availability_id} row={row} hubs={hubs.data ?? []} />)}
        </ul>
        {past.length > 0 && (
          <details className="mt-3">
            <summary className="min-h-11 cursor-pointer py-2.5 text-[15px] font-semibold text-sub">지난 일정 {past.length}건</summary>
            <ul className="grid gap-2">
              {past.map((row) => <ScheduleItem key={row.availability_id} row={row} hubs={hubs.data ?? []} />)}
            </ul>
          </details>
        )}
      </Card>

      <Card title="계정">
        <Button variant="outline" className="w-full" onClick={() => logout.mutate()}>로그아웃</Button>
      </Card>
    </DriverPage>
  )
}

function Card({ title, action, children }: { title: string; action?: ReactNode; children: ReactNode }) {
  return (
    <section className="rounded-xl bg-white p-4" aria-label={title}>
      <div className="mb-2 flex min-h-11 items-center justify-between gap-3">
        <h2 className="text-[17px] font-bold">{title}</h2>
        {action}
      </div>
      {children}
    </section>
  )
}

function VehicleItem({ vehicle }: { vehicle: Vehicle }) {
  const bay = [vehicle.cargo_bay_length_m, vehicle.cargo_bay_width_m, vehicle.cargo_bay_height_m]
  const volume = vehicle.capacity_volume_m3
  return (
    <li className="rounded-lg border border-road-line p-3">
      <p className="font-bold">{vehicle.plate_no}</p>
      <p className="text-[15px] text-sub">
        {vehicleType(vehicle.vehicle_type)} · {kg(vehicle.capacity_kg)}
        {volume ? ` · ${Number(volume).toLocaleString('ko-KR')}m³` : ' · 적재 부피 미등록'}
      </p>
      {bay.every(Boolean) && (
        <p className="text-sm text-sub">적재함 {bay.map((side) => Number(side).toLocaleString('ko-KR')).join(' × ')}m</p>
      )}
    </li>
  )
}

/** 근무 시간을 가장 크게, 구간과 차량을 그 아래에 둔다. 다음 날로 복사하면 같은 시간으로 일정 추가 화면을 연다. */
function ScheduleItem({ row, hubs }: { row: Availability; hubs: Hub[] }) {
  const area = (id: string) => hubs.find((hub) => hub.hub_id === id)?.area ?? id
  const sameDay = day(row.available_from) === day(row.available_to)
  const time = sameDay
    ? `${day(row.available_from)} ${clock(row.available_from)}~${clock(row.available_to)}`
    : `${day(row.available_from)} ${clock(row.available_from)} ~ ${day(row.available_to)} ${clock(row.available_to)}`
  return (
    <li className="rounded-lg border border-road-line p-3">
      <p className="text-[17px] font-bold">{time}</p>
      <p className="text-[15px]">{area(row.origin_hub_id)} → {area(row.destination_hub_id)} · {row.vehicle.plate_no}</p>
      <p className="text-sm text-sub">
        상차지까지 {km(Number(row.deadhead_km))} · {duration(row.approach_min)} · 도착지 {PREFERENCE[String(row.prefers_destination ?? null)]}
      </p>
      <Link
        to={`/driver/me/schedule/new?copy=${encodeURIComponent(row.availability_id)}`}
        className="mt-1 inline-flex min-h-11 items-center text-[15px] font-semibold text-sign"
      >
        다음 날로 복사
      </Link>
    </li>
  )
}
