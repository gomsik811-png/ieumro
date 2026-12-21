import type { FormEvent } from 'react'
import { useLogin } from '@/features/session'
import { Button } from '@/shared/ui/base/button'
import { Input } from '@/shared/ui/base/input'

/** CM01 로그인 */
export function LoginPage() {
  const login = useLogin()

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    login.mutate({ username: String(form.get('username')), password: String(form.get('password')) })
  }

  return (
    <main className="mx-auto grid min-h-dvh w-full max-w-[430px] content-center gap-6 p-4">
      <h1 className="rounded-xl bg-sign p-1.5 text-white">
        <span className="block rounded-lg border-2 border-white px-5 py-6 text-4xl font-bold tracking-tight">
          이음로
          <span className="mt-1 block text-base font-normal tracking-normal text-[#e2f1ea]">
            화주와 화물 기사를 바로 잇습니다
          </span>
        </span>
      </h1>
      <form onSubmit={submit} className="grid gap-4 rounded-xl bg-white p-5">
        <label className="grid gap-1.5 text-[15px] font-semibold">
          아이디
          <Input name="username" autoComplete="username" autoCapitalize="none" required />
        </label>
        <label className="grid gap-1.5 text-[15px] font-semibold">
          비밀번호
          <Input name="password" type="password" autoComplete="current-password" required />
        </label>
        {login.error && (
          <p role="alert" className="rounded-lg bg-brake-tint px-3.5 py-3 text-[15px] text-[#7d1d0c]">
            {login.error.message}
          </p>
        )}
        <Button type="submit" disabled={login.isPending}>
          {login.isPending ? '로그인하는 중' : '로그인'}
        </Button>
      </form>
    </main>
  )
}
