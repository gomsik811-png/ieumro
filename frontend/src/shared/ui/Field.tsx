import { sentenceLines } from '@/shared/ui/sentenceLines'
import type { ReactNode } from 'react'

/**
 * 입력 칸과 이름, 입력 조건 안내, 확인 결과, 서버가 돌려준 칸별 오류를 함께 묶는다.
 * 안내와 오류를 label 밖에 두어야 칸의 이름이 바뀌지 않는다.
 * 안내는 입력 칸의 aria-describedby에 hint.id를 넣어 함께 읽히게 한다.
 * action(예: 중복 확인 버튼)은 label 밖, 입력 칸 오른쪽에 둔다. label 안에 두면 버튼도 칸 이름을 갖게 된다.
 */
export function Field({
  label,
  hint,
  error,
  ok,
  action,
  children,
}: {
  label: string
  hint?: { id: string; text: string }
  error?: string
  ok?: string
  action?: ReactNode
  children: ReactNode
}) {
  const control = (
    <label className="grid gap-1.5 text-[15px] font-semibold">
      {label}
      {children}
    </label>
  )
  return (
    <div className="grid content-start gap-1.5">
      {action ? (
        <div className="flex items-end gap-2">
          <div className="min-w-0 flex-1">{control}</div>
          {action}
        </div>
      ) : (
        control
      )}
      {hint && <span id={hint.id} className="text-sm text-sub whitespace-pre-line">{sentenceLines(hint.text)}</span>}
      {ok && <span role="status" className="text-sm font-medium text-sign-deep whitespace-pre-line">{sentenceLines(ok)}</span>}
      {error && <span role="alert" className="text-sm font-medium text-brake whitespace-pre-line">{sentenceLines(error)}</span>}
    </div>
  )
}
