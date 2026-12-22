import type { ReactNode } from 'react'

/**
 * 입력 칸과 이름, 서버가 돌려준 칸별 오류를 함께 묶는다.
 * 오류를 label 밖에 두어야 오류가 떠도 칸의 이름이 바뀌지 않는다.
 */
export function Field({ label, error, children }: { label: string; error?: string; children: ReactNode }) {
  return (
    <div className="grid content-start gap-1.5">
      <label className="grid gap-1.5 text-[15px] font-semibold">
        {label}
        {children}
      </label>
      {error && <span role="alert" className="text-sm font-medium text-brake">{error}</span>}
    </div>
  )
}
