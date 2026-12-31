import { sentenceLines } from '@/shared/ui/sentenceLines'
import type { FormEvent } from 'react'
import { Link, useLocation } from 'react-router'
import { useLogin } from '@/features/session'
import { Button } from '@/shared/ui/base/button'
import { Input } from '@/shared/ui/base/input'
import { AuthFrame } from './AuthFrame'

/** 가입을 마치고 넘어올 때 함께 오는 값 */
export type JoinedState = { joined: true; username: string }

/** CM01 로그인 */
export function LoginPage() {
  const login = useLogin()
  const state = useLocation().state as Partial<JoinedState> | null
  const joined = state?.joined ? (state as JoinedState) : null

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    login.mutate({ username: String(form.get('username')), password: String(form.get('password')) })
  }

  return (
    <AuthFrame>
      <form onSubmit={submit} className="grid gap-4 rounded-xl bg-white p-5">
        {joined && (
          <p role="status" className="rounded-lg bg-sign-tint px-3.5 py-3 text-[15px] font-medium text-sign-deep whitespace-pre-line">
            가입이 완료되었습니다.{'\n'}로그인해 주세요.
          </p>
        )}
        <label className="grid gap-1.5 text-[15px] font-semibold">
          아이디
          <Input name="username" autoComplete="username" autoCapitalize="none" required defaultValue={joined?.username} />
        </label>
        <label className="grid gap-1.5 text-[15px] font-semibold">
          비밀번호
          <Input name="password" type="password" autoComplete="current-password" required autoFocus={Boolean(joined)} />
        </label>
        {login.error && (
          <p role="alert" className="rounded-lg bg-brake-tint px-3.5 py-3 text-[15px] text-[#7d1d0c] whitespace-pre-line">
            {sentenceLines(login.error.message)}
          </p>
        )}
        <Button type="submit" disabled={login.isPending}>
          {login.isPending ? '로그인하는 중' : '로그인'}
        </Button>
        <Button asChild variant="outline" size="sm">
          <Link to="/signup">회원가입</Link>
        </Button>
      </form>
    </AuthFrame>
  )
}
