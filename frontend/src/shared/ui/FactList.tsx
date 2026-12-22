import type { ReactNode } from 'react'
import { cn } from 'cn'

export type Fact = { label: string; value: ReactNode; strong?: boolean }

export function FactList({ facts, className }: { facts: Fact[]; className?: string }) {
  return (
    <dl className={className}>
      {facts.map(({ label, value, strong }) => (
        <div
          key={label}
          className={cn('flex justify-between gap-4 border-b border-road py-2 last:border-0', strong && 'mt-0.5 border-t-[1.5px] border-t-ink pt-3 font-bold')}
        >
          <dt className={cn('shrink-0', strong ? 'text-ink' : 'text-sub')}>{label}</dt>
          <dd className={cn('text-right', strong ? 'text-[22px] leading-tight' : 'font-medium')}>{value}</dd>
        </div>
      ))}
    </dl>
  )
}
