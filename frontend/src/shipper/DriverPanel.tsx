import type { ContractTerms } from '@/shared/api/types'
import { dayClock, kg, vehicleType } from '@/shared/state/format'
import { FactList } from '@/shared/ui/FactList'

/** 배차된 기사. 확정된 뒤 프로필이 바뀌어도 달라지지 않게 계약서의 값을 쓴다. */
export function DriverPanel({ terms }: { terms: ContractTerms }) {
  const { driver, vehicle } = terms
  return (
    <section className="rounded-xl bg-white px-5 py-4">
      <h2 className="text-lg font-bold">배차된 기사</h2>
      <FactList
        facts={[
          { label: '이름', value: driver.name ?? '이름 없음' },
          { label: '연락처', value: driver.phone ? <a className="text-sign underline" href={`tel:${driver.phone}`}>{driver.phone}</a> : '연락처 없음' },
          { label: '차량', value: `${vehicleType(vehicle.vehicle_type)} ${kg(vehicle.capacity_kg)}, ${vehicle.plate_no ?? '번호 없음'}` },
          { label: '하차 예정', value: dayClock(terms.expected_dropoff_at) },
        ]}
      />
    </section>
  )
}
