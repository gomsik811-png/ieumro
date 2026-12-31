import type { ReactNode } from 'react'

/** 로그인(CM01)과 가입(CM02)이 함께 쓰는 틀 */
export function AuthFrame({ children }: { children: ReactNode }) {
  return (
    <main className="ui-auth mx-auto grid min-h-dvh w-full max-w-[430px] content-center gap-6 p-4">
      <h1 className="ui-brand rounded-xl bg-sign p-1.5 text-white">
        <span className="block rounded-lg border-2 border-white px-5 py-6 text-4xl font-bold tracking-tight">
          이음로
          <span className="mt-1 block text-base font-normal tracking-normal text-[#e2f1ea]">
            화주와 화물 기사를 바로 잇습니다
          </span>
        </span>
      </h1>
      {children}
    </main>
  )
}
