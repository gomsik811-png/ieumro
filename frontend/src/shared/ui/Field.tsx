import type { ReactNode } from 'react'

/**
 * 입력 칸과 이름, 입력 조건 안내, 서버가 돌려준 칸별 오류를 함께 묶는다.
 * 안내와 오류를 label 밖에 두어야 칸의 이름이 바뀌지 않는다.
 * 안내는 입력 칸의 aria-describedby에 hint.id를 넣어 함께 읽히게 한다.
 */
export function Field({ label, hint, error, children }: { label: string; hint?: { id: string; text: string }; error?: string; children: ReactNode }) {
  return (
    <div className="grid content-start gap-1.5">
      <label className="grid gap-1.5 text-[15px] font-semibold">
        {label}
        {children}
      </label>
      {hint && <span id={hint.id} className="text-sm text-sub">{hint.text}</span>}
      {error && <span role="alert" className="text-sm font-medium text-brake">{error}</span>}
    </div>
  )
}
