import { cn } from 'cn'
import type { Order } from '@/shared/api/types'
import { kg, vehicleType, won } from '@/shared/state/format'

export function VehicleBadge({ type }: { type: string }) {
  return (
    <span className={cn('mr-1.5 inline-block rounded px-1.5 text-sm font-semibold', type === 'COLD' ? 'bg-cold-tint text-cold' : 'bg-road')}>
      {vehicleType(type)}
    </span>
  )
}

type Cargo = Pick<Order, 'required_type' | 'weight_kg' | 'cargo_category' | 'fare_krw' | 'fare_per_km'>

/** 무엇을, 얼마에. 운임을 카드에서 가장 크게 보여 준다. */
export function CargoFare({ order, capacityKg }: { order: Cargo; capacityKg?: number }) {
  return (
    <div className="flex items-end justify-between gap-3">
      <p className="text-base leading-snug font-semibold">
        <VehicleBadge type={order.required_type} />
        {kg(order.weight_kg)}
        <span className="block text-sm font-normal text-sub">
          {order.cargo_category}
          {capacityKg !== undefined && `, 적재 한도 ${kg(capacityKg)}`}
        </span>
      </p>
      <p className="text-right leading-none whitespace-nowrap">
        <b className="text-3xl font-bold tracking-tight">{won(order.fare_krw)}</b>
        {order.fare_per_km !== null && (
          <span className="mt-1.5 block text-sm text-sub">km당 {won(Math.round(order.fare_per_km))}</span>
        )}
      </p>
    </div>
  )
}
