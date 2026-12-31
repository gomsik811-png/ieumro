import type { ContractTerms } from '@/shared/api/types'
import { dayClock, kg, vehicleType } from '@/shared/state/format'
import { FactList } from '@/shared/ui/FactList'

/** 배차된 기사. 확정된 뒤 프로필이 바뀌어도 달라지지 않게 계약서의 값을 쓴다. */
export function DriverPanel({ terms, unloadAt }: { terms: ContractTerms; /** 지금 예정된 하차 시각 */ unloadAt: string }) {
  const { driver, vehicle } = terms
  return (
    <section className="rounded-xl bg-white px-5 py-4">
      <h2 className="text-lg font-bold">배차된 기사</h2>
      <FactList
        facts={[
          { label: '이름', value: driver.name ?? '이름 없음' },
          { label: '연락처', value: driver.phone ? <a className="text-sign underline" href={`tel:${driver.phone}`}>{driver.phone}</a> : '연락처 없음' },
          { label: '차량', value: `${vehicleType(vehicle.vehicle_type)} ${kg(vehicle.capacity_kg)}, ${vehicle.plate_no ?? '번호 없음'}` },
          {
            label: '하차 예정',
            // 다른 화물을 함께 실으면 늦어질 수 있다. 계약서의 시각은 그대로 두고 바뀐 시각을 함께 보여 준다.
            value: Date.parse(unloadAt) === Date.parse(terms.expected_dropoff_at)
              ? dayClock(unloadAt)
              : <>{dayClock(unloadAt)}<br /><span className="text-sm font-normal text-sub">계약서에는 {dayClock(terms.expected_dropoff_at)}</span></>,
          },
        ]}
      />
    </section>
  )
}
