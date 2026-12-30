import type { ReactNode } from 'react'
import { cn } from 'cn'
import type { FareItem } from '@/shared/api/types'
import { won } from '@/shared/state/format'

const STATUS: Record<string, { name: string; style: string }> = {
  PENDING: { name: '승인 대기', style: 'bg-plate text-[#1d1a08]' },
  APPROVED: { name: '승인됨', style: 'bg-sign-tint text-sign-deep' },
  REJECTED: { name: '반려됨', style: 'bg-brake-tint text-brake' },
}

/** 추가 비용 목록. 화주와 기사가 같은 내용을 보고, 화주 화면만 비용마다 버튼(action)을 붙인다. */
export function CostList({ items, action }: { items: FareItem[]; action?: (item: FareItem) => ReactNode }) {
  return (
    <ul className="grid gap-2.5" aria-label="추가 비용">
      {items.map((item) => {
        const status = STATUS[item.status] ?? { name: item.status, style: 'bg-road' }
        return (
          <li key={item.fare_item_id} className="rounded-[10px] border border-road-line px-3.5 py-3">
            <div className="flex items-center gap-2">
              <b className="min-w-0 truncate">{item.item_type}</b>
              <span className={cn('shrink-0 rounded-full px-2 py-0.5 text-[13px] font-semibold', status.style)}>{status.name}</span>
              <b className={cn('ml-auto shrink-0 text-lg', item.status === 'REJECTED' && 'text-sub line-through')}>{won(item.amount_krw)}</b>
            </div>
            <p className="mt-0.5 text-[15px] break-words text-sub">{item.reason}</p>
            {item.reject_reason && <p className="mt-1 text-[15px] font-medium break-words text-brake">반려 사유: {item.reject_reason}</p>}
            {action?.(item)}
          </li>
        )
      })}
    </ul>
  )
}
