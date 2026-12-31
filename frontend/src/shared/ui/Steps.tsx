import { cn } from 'cn'

export type Step = { name: string; note?: string }

/** 진행 단계. current보다 앞은 끝난 일, current는 지금 할 일이다. */
export function Steps({ steps, current }: { steps: Step[]; current: number }) {
  return (
    <ol>
      {steps.map(({ name, note }, index) => {
        const done = index < current
        const now = index === current
        return (
          <li key={name} aria-current={now ? 'step' : undefined} className="ui-step relative grid grid-cols-[22px_1fr_auto] gap-2.5 pb-4 text-sub last:pb-0">
            {index < steps.length - 1 && (
              <span aria-hidden className={cn('absolute top-3 -bottom-1.5 left-[9px] border-l-2', done ? 'border-sign' : 'border-[#a5b2ad]')} />
            )}
            <span
              aria-hidden
              className={cn('ui-step-dot z-10 mt-[5px] ml-[3px] size-3.5 rounded-full border-[3px] border-[#a5b2ad] bg-white', done && 'border-sign bg-sign', now && 'border-ink bg-plate')}
            />
            <span className={cn(now && 'font-bold text-ink')}>
              {name}
              {done && <span className="sr-only"> 완료</span>}
            </span>
            <span className="font-medium">{note}</span>
          </li>
        )
      })}
    </ol>
  )
}
