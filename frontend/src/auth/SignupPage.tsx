import { sentenceLines } from '@/shared/ui/sentenceLines'
import { useId, useRef, useState, type FormEvent } from 'react'
import { Link, useNavigate } from 'react-router'
import { useSignup, useUsernameCheck } from '@/features/session'
import { ApiError } from '@/shared/api/error'
import type { Role, Signup } from '@/shared/api/types'
import { Button } from '@/shared/ui/base/button'
import { Input } from '@/shared/ui/base/input'
import { Field } from '@/shared/ui/Field'
import { AuthFrame } from './AuthFrame'
import type { JoinedState } from './LoginPage'

// 서버의 검사와 같은 조건이다. 바꾸면 backend/config/settings.py와 SignupSerializer도 함께 본다.
const USERNAME_RULE = '영문, 숫자, @ . + - _만 사용할 수 있습니다. 최대 150자입니다.'
const PASSWORD_RULE = '8자 이상 입력해 주세요. 숫자로만 구성하거나 흔히 쓰는 비밀번호는 사용할 수 없습니다.'

const ROLES: { role: Role; label: string; name: string }[] = [
  { role: 'DRIVER', label: '기사', name: '이름' },
  { role: 'SHIPPER', label: '화주', name: '상호' },
]

/** CM02 가입 */
export function SignupPage() {
  const signup = useSignup()
  const navigate = useNavigate()
  const [role, setRole] = useState<Role>('DRIVER')
  const [mismatch, setMismatch] = useState(false)
  const id = useId()
  const usernameHint = { id: `${id}-username`, text: USERNAME_RULE }
  const passwordHint = { id: `${id}-password`, text: PASSWORD_RULE }
  const [username, setUsername] = useState('')
  const usernameInput = useRef<HTMLInputElement>(null)
  const check = useUsernameCheck()
  const failure = signup.error instanceof ApiError ? signup.error : null
  // 칸에 붙일 오류는 칸 아래에, 그 밖의 오류는 버튼 위에 보여 준다.
  const errorOf = (name: keyof Signup) =>
    failure?.code === 'USERNAME_TAKEN' && name === 'username' ? failure.message : failure?.fields[name]?.join(' ')
  // 중복 확인 결과는 지금 칸에 있는 아이디를 확인했을 때만 보여 준다.
  const checked = check.variables === username.trim() ? check : null
  const checkFailure = checked?.error instanceof ApiError ? checked.error : null
  const checkError =
    checked?.data?.available === false
      ? (checked.data.message ?? '이미 사용 중인 아이디입니다.')
      : (checkFailure?.fields.username?.join(' ') ?? checked?.error?.message)
  const usernameError = errorOf('username') ?? checkError
  const usernameOk = !usernameError && checked?.data?.available ? '사용할 수 있는 아이디입니다.' : undefined

  function checkUsername() {
    // 서버와 같은 형식 검사를 먼저 해서, 틀린 형식은 보내지 않고 바로 알려 준다.
    if (!usernameInput.current?.reportValidity()) return
    check.mutate(username.trim())
  }
  const placed = failure && (failure.code === 'USERNAME_TAKEN' || Object.keys(failure.fields).length > 0)

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    const text = (name: string) => String(form.get(name) ?? '').trim()
    if (form.get('password') !== form.get('password_again')) return setMismatch(true)
    setMismatch(false)
    const body: Signup = {
      role,
      username: text('username'),
      password: String(form.get('password')),
      display_name: text('display_name'),
      ...(text('phone') && { phone: text('phone') }),
    }
    signup.mutate(body, {
      onSuccess: () =>
        navigate('/login', { replace: true, state: { joined: true, username: body.username } satisfies JoinedState }),
    })
  }

  const name = ROLES.find((item) => item.role === role)!.name

  return (
    <AuthFrame>
      <form onSubmit={submit} className="grid gap-4 rounded-xl bg-white p-5">
        <h2 className="text-xl font-bold">회원가입</h2>
        <div className="grid grid-cols-2 gap-1 rounded-lg bg-road p-1" role="group" aria-label="가입 유형">
          {ROLES.map((item) => (
            <button
              key={item.role}
              type="button"
              aria-pressed={item.role === role}
              onClick={() => setRole(item.role)}
              className="min-h-11 rounded-md text-[15px] font-medium text-sub aria-pressed:bg-ink aria-pressed:font-bold aria-pressed:text-white"
            >
              {item.label}
            </button>
          ))}
        </div>
        <Field
          label="아이디"
          hint={usernameHint}
          error={usernameError}
          ok={usernameOk}
          action={
            <Button
              variant="outline"
              size="sm"
              className="h-12 shrink-0"
              disabled={check.isPending || !username.trim()}
              onClick={checkUsername}
            >
              {check.isPending ? '확인 중' : '중복 확인'}
            </Button>
          }
        >
          <Input
            ref={usernameInput}
            name="username"
            value={username}
            onChange={(event) => setUsername(event.target.value)}
            autoComplete="username"
            autoCapitalize="none"
            required
            maxLength={150}
            pattern="[\w.@+\-]+"
            title={USERNAME_RULE}
            aria-describedby={usernameHint.id}
            aria-invalid={Boolean(usernameError)}
          />
        </Field>
        <Field label="비밀번호" hint={passwordHint} error={errorOf('password')}>
          <Input
            name="password"
            type="password"
            autoComplete="new-password"
            required
            minLength={8}
            aria-describedby={passwordHint.id}
            aria-invalid={Boolean(errorOf('password'))}
          />
        </Field>
        <Field label="비밀번호 확인" error={mismatch ? '비밀번호가 일치하지 않습니다.' : undefined}>
          <Input name="password_again" type="password" autoComplete="new-password" required aria-invalid={mismatch} />
        </Field>
        <Field label={name} error={errorOf('display_name')}>
          <Input name="display_name" autoComplete={role === 'DRIVER' ? 'name' : 'organization'} required maxLength={50} />
        </Field>
        <Field label="연락처 (선택)" error={errorOf('phone')}>
          <Input name="phone" type="tel" inputMode="tel" autoComplete="tel" maxLength={20} placeholder="010-0000-0000" />
        </Field>
        {signup.error && !placed && (
          <p role="alert" className="rounded-lg bg-brake-tint px-3.5 py-3 text-[15px] text-[#7d1d0c] whitespace-pre-line">
            {sentenceLines(signup.error.message)}
          </p>
        )}
        <Button type="submit" disabled={signup.isPending}>
          {signup.isPending ? '가입하는 중' : '가입'}
        </Button>
        <Button asChild variant="outline" size="sm">
          <Link to="/login">로그인으로 돌아가기</Link>
        </Button>
      </form>
    </AuthFrame>
  )
}
