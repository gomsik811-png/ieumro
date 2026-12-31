import { sentenceLines } from '@/shared/ui/sentenceLines'
import { useState, type FormEvent } from 'react'
import { Link, useNavigate } from 'react-router'
import { useConnection } from '@/features/connection'
import { useMe, useUpdateProfile } from '@/features/session'
import { ApiError } from '@/shared/api/error'
import type { Me } from '@/shared/api/types'
import { Button } from '@/shared/ui/base/button'
import { Input } from '@/shared/ui/base/input'
import { Field } from '@/shared/ui/Field'
import { Loading, LoadFailed } from '@/shared/ui/StatePanel'
import { DriverPage } from './DriverLayout'

const back = <Link to="/driver/me" className="inline-flex min-h-10 items-center font-semibold text-sign">내 정보로</Link>

/** DR10 기본 정보 수정. 아이디와 승인 상태는 바꿀 수 없다. */
export function ProfileFormPage() {
  const me = useMe()
  if (me.data) return <ProfileForm me={me.data} />
  return (
    <DriverPage title="기본 정보 수정" back={back}>
      {me.isError ? <LoadFailed message={me.error.message} onRetry={() => void me.refetch()} /> : <Loading rows={1} />}
    </DriverPage>
  )
}

function ProfileForm({ me }: { me: Me }) {
  const [name, setName] = useState(me.display_name)
  const [phone, setPhone] = useState(me.contact_phone ?? '')
  const [blank, setBlank] = useState(false)
  const save = useUpdateProfile()
  const navigate = useNavigate()
  const { online } = useConnection()
  const failure = save.error instanceof ApiError ? save.error : null
  const errorOf = (field: string) => failure?.fields[field]?.join(' ')

  function submit(event: FormEvent) {
    event.preventDefault()
    const display_name = name.trim()
    // 공백만 넣으면 브라우저의 필수 검사를 지나간다.
    setBlank(!display_name)
    if (!display_name) return
    const contact_phone = phone.trim() || null
    const change = {
      ...(display_name !== me.display_name && { display_name }),
      ...(contact_phone !== (me.contact_phone ?? null) && { contact_phone }),
    }
    if (Object.keys(change).length === 0) void navigate('/driver/me')
    else save.mutate(change)
  }

  return (
    <DriverPage
      title="기본 정보 수정"
      back={back}
      foot={<Button type="submit" form="profile" className="w-full" disabled={save.isPending || !online}>저장</Button>}
    >
      <form id="profile" onSubmit={submit} className="grid gap-4 rounded-xl bg-white p-4">
        <Field label="이름" error={blank ? '이름을 입력해 주세요.' : errorOf('display_name')}>
          <Input required maxLength={50} autoComplete="name" value={name} onChange={(event) => setName(event.target.value)} />
        </Field>
        <Field
          label="연락처 (선택)"
          hint={{ id: 'phone-hint', text: '앞으로 발급되는 계약서에 연락처가 표시됩니다. 이미 발급된 계약서는 변경되지 않습니다.' }}
          error={errorOf('contact_phone')}
        >
          <Input
            type="tel"
            inputMode="tel"
            autoComplete="tel"
            maxLength={20}
            placeholder="010-0000-0000"
            aria-describedby="phone-hint"
            value={phone}
            onChange={(event) => setPhone(event.target.value)}
          />
        </Field>
        {failure && failure.code !== 'INVALID_INPUT' && <p role="alert" className="text-[15px] font-medium text-brake whitespace-pre-line">{sentenceLines(failure.message)}</p>}
      </form>
    </DriverPage>
  )
}
