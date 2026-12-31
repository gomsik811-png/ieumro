import { cn } from 'cn'
import type { Call } from '@/shared/api/types'
import { dayBar } from '@/shared/state/dayBar'
import { clock, duration } from '@/shared/state/format'

/** 빗금은 상차지까지 이동, 먹색은 상하차, 초록은 운전, 흰 부분은 근무가 끝날 때까지 남는 시간. */
export function DayBar({ call }: { call: Pick<Call, 'fit' | 'pickup_at' | 'load_min' | 'drive_min' | 'unload_min'> }) {
  const bar = dayBar(call)
  const { fit } = call
  if (!bar || !fit?.depart_at) return null
  const late = fit.remaining_min < 0
  const label = `${clock(fit.depart_at)} 출발, ${clock(call.pickup_at)} 상차, ${clock(fit.expected_unload_at)} 하차 완료, ${clock(fit.work_ends_at)} 근무 종료. ${late ? `${duration(-fit.remaining_min)} 늦음` : `${duration(fit.remaining_min)} 여유`}`
  const part = 'h-full shrink-0 border-r border-white'
  return (
    <div role="img" aria-label={label}>
      <div className={cn('flex h-4.5 overflow-hidden rounded border border-ink bg-white', bar.tight && 'bg-brake-tint')}>
        <i className={cn(part, 'bg-[repeating-linear-gradient(135deg,#8a9994_0_3px,#dfe6e3_3px_6px)]')} style={{ width: `${bar.approach}%` }} />
        <i className={cn(part, 'bg-ink')} style={{ width: `${bar.load}%` }} />
        <i className={cn(part, 'bg-sign')} style={{ width: `${bar.drive}%` }} />
        <i className={cn(part, 'bg-ink')} style={{ width: `${bar.unload}%` }} />
      </div>
      <div className="relative mt-1 h-10 text-[13px] leading-tight text-sub">
        <Mark at={clock(call.pickup_at)} text="상차" style={{ left: `${Math.min(bar.approach, 40)}%` }} />
        <Mark
          at={clock(fit.expected_unload_at)}
          text="하차 완료"
          className={bar.done > 72 ? 'text-right' : '-translate-x-1/2'}
          style={bar.done > 72 ? { right: 84 } : { left: `${bar.done}%` }}
        />
        <Mark at={clock(fit.work_ends_at)} text="근무 종료" className="text-right" style={{ right: 0 }} />
      </div>
    </div>
  )
}

function Mark({ at, text, className, style }: { at: string; text: string; className?: string; style: React.CSSProperties }) {
  return (
    <span className={cn('absolute whitespace-nowrap', className)} style={style}>
      <strong className="block text-base font-bold text-ink">{at}</strong>
      {text}
    </span>
  )
}
