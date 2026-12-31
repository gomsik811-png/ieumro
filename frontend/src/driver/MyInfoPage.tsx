import { useState, type ReactNode } from 'react'
import { Link } from 'react-router'
import { useConnection } from '@/features/connection'
import { splitSchedules, useAvailability, useDeleteAvailability } from '@/features/availability'
import { useChangeLocationConsent, useLocationConsent } from '@/features/locationConsent'
import { useHubs } from '@/features/requests'
import { usePreferredRegions } from '@/features/regions'
import { useLogout, useMe } from '@/features/session'
import { codeName, useVehicleCodes, useVehicles } from '@/features/vehicles'
import { serverNow } from '@/shared/api/clock'
import type { Availability, Hub, MyVehicle, VehicleCodes } from '@/shared/api/types'
import { clock, day, dayClock, duration, kg, km, vehicleType } from '@/shared/state/format'
import { Button } from '@/shared/ui/base/button'
import { ConfirmDialog } from '@/shared/ui/ConfirmDialog'
import { FactList } from '@/shared/ui/FactList'
import { Loading, LoadFailed } from '@/shared/ui/StatePanel'
import { DriverPage } from './DriverLayout'
import { LocationConsentDialog } from './LocationConsentDialog'


const APPROVAL: Record<string, string> = { PENDING: '승인 대기', APPROVED: '승인됨', SUSPENDED: '이용 정지' }
const LINK = 'inline-flex min-h-11 min-w-11 items-center text-[15px] font-semibold text-sign'

/** DR10 내 정보. 기본 정보, 내 차량, 선호 지역, 운행 일정, 계정 순서로 보여 준다. */
export function MyInfoPage() {
  const me = useMe()
  const rows = useAvailability()
  const hubs = useHubs()
  const logout = useLogout()
  const { upcoming, past } = splitSchedules(rows.data ?? [], serverNow())
  const vehicles = useVehicles()
  const codes = useVehicleCodes()
  const regions = usePreferredRegions()

  return (
    <DriverPage title="내 정보">
      <Card
        title="기본 정보"
        action={me.data && <Button asChild size="sm" variant="outline"><Link to="/driver/me/edit">수정</Link></Button>}
      >
        <FactList
          facts={[
            { label: '이름', value: me.data?.display_name ?? '—' },
            { label: '아이디', value: me.data?.username ?? '—' },
            { label: '연락처', value: me.data ? (me.data.contact_phone ?? '미등록') : '—' },
            { label: '가입 승인', value: APPROVAL[me.data?.approval_status ?? ''] ?? '—' },
          ]}
        />
        {me.data?.approval_status === 'PENDING' && (
          <p className="mt-2 text-[15px] text-sub whitespace-pre-line">가입이 승인되면 콜을 받을 수 있습니다.{'\n'}운행 일정은 미리 등록할 수 있습니다.</p>
        )}
      </Card>

      <Card
        title="내 차량"
        action={<Button asChild size="sm" variant="outline"><Link to="/driver/me/vehicles/new">차량 추가</Link></Button>}
      >
        {vehicles.isPending && <Loading rows={1} />}
        {vehicles.isError && !vehicles.data && <LoadFailed message={vehicles.error.message} onRetry={() => void vehicles.refetch()} />}
        {vehicles.data?.length === 0 && (
          <p className="text-[15px] text-sub whitespace-pre-line">운송에 사용할 차량을 등록해 주세요.{'\n'}여러 대도 등록할 수 있습니다.</p>
        )}
        <ul className="grid gap-2">
          {vehicles.data?.map((vehicle) => <VehicleItem key={vehicle.vehicle_id} vehicle={vehicle} codes={codes.data} />)}
        </ul>
      </Card>

      <Card
        title="선호 지역"
        action={<Button asChild size="sm" variant="outline"><Link to="/driver/me/regions" aria-label="선호 지역 수정">수정</Link></Button>}
      >
        {regions.isPending && <Loading rows={1} />}
        {regions.isError && !regions.data && <LoadFailed message={regions.error.message} onRetry={() => void regions.refetch()} />}
        {regions.data && (regions.data.length
          ? <p className="font-semibold">{regions.data.map(({ name }) => name).join(', ')}</p>
          : <p className="text-[15px] text-sub whitespace-pre-line">등록한 선호 지역이 없습니다.{'\n'}등록하면 상차지와 하차지를 기준으로 추천 점수에 반영합니다.{'\n'}등록하지 않아도 다른 지역의 콜을 받을 수 있습니다.</p>)}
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
          {upcoming.map((row) => <ScheduleItem key={row.availability_id} row={row} hubs={hubs.data ?? []} editable />)}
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

      <LocationCard />

      <Card title="계정">
        <Button variant="outline" className="w-full" onClick={() => logout.mutate()}>로그아웃</Button>
      </Card>
    </DriverPage>
  )
}

function LocationCard() {
  const consent = useLocationConsent()
  const change = useChangeLocationConsent()
  const { online } = useConnection()
  const [asking, setAsking] = useState(false)
  const agreed = consent.data?.agreed_at
  return (
    <Card title="위치 제공">
      {consent.isPending && <Loading rows={1} />}
      {consent.isError && !consent.data && <LoadFailed message={consent.error.message} onRetry={() => void consent.refetch()} />}
      {agreed && (
        <>
          <p className="mb-3 text-[15px] whitespace-pre-line">{dayClock(agreed)}에 동의했습니다.{'\n'}운송 중에만 화주에게 현재 위치를 보여 줍니다.</p>
          <ConfirmDialog
            title="위치 제공 동의를 거둘까요?"
            description="화주에게 현재 위치를 더 보여 주지 않고, 저장된 위치도 지웁니다. 지운 위치는 되살릴 수 없습니다."
            confirm="동의 거두기"
            onConfirm={() => change.mutate(false)}
            trigger={(open) => (
              <Button variant="outline" className="w-full" disabled={change.isPending || !online} onClick={open}>동의 거두기</Button>
            )}
          />
        </>
      )}
      {consent.data && !agreed && (
        <>
          <p className="mb-3 text-[15px] text-sub whitespace-pre-line">동의하지 않았습니다.{'\n'}화주에게 현재 위치를 보여 주지 않습니다.</p>
          <Button variant="outline" className="w-full" disabled={!online} onClick={() => setAsking(true)}>내용 확인 및 동의</Button>
        </>
      )}
      {asking && <LocationConsentDialog onClose={() => setAsking(false)} />}
    </Card>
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

function VehicleItem({ vehicle, codes }: { vehicle: MyVehicle; codes?: VehicleCodes }) {
  const bay = [vehicle.cargo_bay_length_m, vehicle.cargo_bay_width_m, vehicle.cargo_bay_height_m]
  const volume = vehicle.capacity_volume_m3
  const facts = [
    codeName(codes?.body_types, vehicle.body_type),
    codeName(codes?.tonnage_classes, vehicle.tonnage_class),
    vehicleType(vehicle.vehicle_type),
    kg(vehicle.capacity_kg),
    volume ? `${Number(volume).toLocaleString('ko-KR')}m³` : '적재 부피 미등록',
  ]
  return (
    <li className="rounded-lg border border-road-line p-3">
      <div className="flex items-center justify-between gap-3">
        <p className="font-bold">{vehicle.plate_no}</p>
        <Link
          to={`/driver/me/vehicles/${encodeURIComponent(vehicle.vehicle_id)}`}
          aria-label={`${vehicle.plate_no} 수정`}
          className="-my-2 inline-flex min-h-11 min-w-11 items-center justify-end text-[15px] font-semibold text-sign"
        >
          수정
        </Link>
      </div>
      <p className="text-[15px] text-sub">{facts.filter(Boolean).join(' · ')}</p>
      {(!vehicle.body_type || !vehicle.tonnage_class) && (
        <p className="text-sm text-sub whitespace-pre-line">적재함 형태와 톤급이 등록되지 않았습니다.{'\n'}차량 정보에서 수정해 주세요.</p>
      )}
      {bay.every(Boolean) && (
        <p className="text-sm text-sub">적재함 {bay.map((side) => Number(side).toLocaleString('ko-KR')).join(' × ')}m</p>
      )}
    </li>
  )
}

/** 근무 시간을 가장 크게, 구간과 차량을 그 아래에 둔다. 다음 날로 복사하면 같은 시간으로 일정 추가 화면을 연다. 지난 일정은 복사만 한다. */
function ScheduleItem({ row, hubs, editable = false }: { row: Availability; hubs: Hub[]; editable?: boolean }) {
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
        상차지까지 {km(Number(row.deadhead_km))} · {duration(row.approach_min)}
      </p>
      <div className="mt-1 flex items-center gap-4">
        <Link to={`/driver/me/schedule/new?copy=${encodeURIComponent(row.availability_id)}`} className={`${LINK} mr-auto`}>
          다음 날로 복사
        </Link>
        {editable && (
          <>
            <Link to={`/driver/me/schedule/${encodeURIComponent(row.availability_id)}`} aria-label={`${time} 일정 수정`} className={`${LINK} justify-center`}>
              수정
            </Link>
            <DeleteSchedule id={row.availability_id} time={time} />
          </>
        )}
      </div>
    </li>
  )
}

function DeleteSchedule({ id, time }: { id: string; time: string }) {
  const remove = useDeleteAvailability()
  const { online } = useConnection()
  return (
    <ConfirmDialog
      title="운행 일정을 삭제할까요?"
      description={`${time} 일정을 삭제합니다. 이 일정으로 받은 추천 콜은 마감됩니다.`}
      confirm="일정 삭제"
      onConfirm={() => remove.mutate(id)}
      trigger={(open) => (
        <button
          type="button"
          aria-label={`${time} 일정 삭제`}
          disabled={remove.isPending || !online}
          onClick={open}
          className="inline-flex min-h-11 min-w-11 items-center justify-center text-[15px] font-semibold text-brake disabled:opacity-50"
        >
          삭제
        </button>
      )}
    />
  )
}
