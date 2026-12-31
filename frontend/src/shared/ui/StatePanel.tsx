import { sentenceLines } from '@/shared/ui/sentenceLines'
import type { ReactNode } from 'react'
import { Button } from './base/button'

/** 불러오는 중, 빈 목록, 조회 실패를 보여 준다. 실패를 "없음"으로 보이지 않게 나눠 쓴다. */
export function StatePanel({ title, children, action }: { title: string; children?: ReactNode; action?: ReactNode }) {
  return (
    <section className="rounded-xl bg-white p-5">
      <h2 className="text-lg font-bold">{title}</h2>
      {children && <p className="mt-1 text-[15px] text-sub whitespace-pre-line">{typeof children === 'string' ? sentenceLines(children) : children}</p>}
      {action && <div className="mt-4">{action}</div>}
    </section>
  )
}

export function LoadFailed({ message, onRetry }: { message: string; onRetry: () => void }) {
  return (
    <div role="alert">
      <StatePanel title="불러오지 못했습니다" action={<Button size="sm" variant="outline" onClick={onRetry}>다시 불러오기</Button>}>
        {message}
      </StatePanel>
    </div>
  )
}

export function Loading({ rows = 3 }: { rows?: number }) {
  return (
    <div role="status" aria-label="불러오는 중" className="grid gap-2.5">
      {Array.from({ length: rows }, (_, row) => (
        <div key={row} className="ui-loading-row h-28 rounded-xl bg-white/70" />
      ))}
    </div>
  )
}
