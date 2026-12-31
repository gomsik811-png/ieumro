import { cn } from 'cn'
import type { Contract, Order, Role } from '@/shared/api/types'
import { dayClock, kg, vehicleType, won } from '@/shared/state/format'
import { FactList } from './FactList'
import { RouteSign } from './RouteSign'

/** 화주와 기사가 함께 보는 계약서. 내용은 요청의 현재 값이 아니라 계약서에 복사된 조건(terms)을 쓴다. */
export function ContractPaper({ contract, order }: { contract: Contract; order: Order }) {
  const { terms } = contract
  const place = (at: string, name: string) => <>{dayClock(at)}<br />{name}</>
  return (
    <article className="rounded-xs border border-t-[6px] border-road-line border-t-sign bg-white px-4.5 py-5">
      <header className="mb-3 flex items-start justify-between gap-2">
        <h2 className="text-xl leading-tight font-bold tracking-tight">화물 운송 계약서</h2>
        <p className="text-right text-[13px] whitespace-nowrap text-sub">시연용 문서<br />요청 {terms.request_id}, {contract.version}버전</p>
      </header>
      <RouteSign order={order} size="s" />
      <FactList
        className="mt-2"
        facts={[
          { label: '상차', value: place(terms.pickup_at, terms.origin.name) },
          { label: '하차 예정', value: place(terms.expected_dropoff_at, terms.destination.name) },
          { label: '화물', value: terms.cargo.map((item) => `${item.category ?? item.category_name ?? '화물'} ${kg(item.weight_kg)}`).join(', ') },
          { label: '혼적', value: terms.allow_consolidation ? '다른 화물과 함께 실을 수 있음' : '다른 화물과 함께 싣지 않음' },
          { label: '차량', value: `${vehicleType(terms.vehicle.vehicle_type)} ${kg(terms.vehicle.capacity_kg)}, ${terms.vehicle.plate_no ?? '번호 없음'}` },
          { label: '화주', value: <PartyLine {...terms.shipper} /> },
          { label: '기사', value: <PartyLine {...terms.driver} /> },
          ...(terms.receiver_name ? [{ label: '받는 사람', value: terms.receiver_name }] : []),
          { label: '계약 운임', value: won(contract.contract_fare_krw), strong: true },
        ]}
      />
      <div className="mt-3.5 grid grid-cols-2 gap-2">
        <Seal role="SHIPPER" name="화주" signed={contract.signed_roles} />
        <Seal role="DRIVER" name="기사" signed={contract.signed_roles} />
      </div>
    </article>
  )
}

const PartyLine = ({ name, phone }: { name: string | null; phone: string | null }) => (
  <>{name ?? '이름 없음'}<br /><span className="text-sm font-normal text-sub">{phone ?? '연락처 없음'}</span></>
)

function Seal({ role, name, signed }: { role: Role; name: string; signed: string[] }) {
  const done = signed.includes(role)
  return (
    <div className={cn('rounded-lg border-[1.5px] border-dashed border-[#8d9c96] p-3 text-sm text-sub', done && 'border-solid border-sign bg-sign-tint text-sign-deep')}>
      {name}
      <b className="block text-base text-ink">{done ? '서명 완료' : '서명 필요'}</b>
    </div>
  )
}
