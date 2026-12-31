import { sentenceLines } from '@/shared/ui/sentenceLines'
import { useEffect, useState, type FormEvent } from 'react'
import { Link, useParams } from 'react-router'
import { useAssignment } from '@/features/assignments'
import { useConnection } from '@/features/connection'
import { useRequestApproval, useSendCode, useVerifyCode } from '@/features/receipt'
import { serverNow } from '@/shared/api/clock'
import { ApiError } from '@/shared/api/error'
import type { Assignment, Receipt } from '@/shared/api/types'
import { clock, digits, newId } from '@/shared/state/format'
import { Button } from '@/shared/ui/base/button'
import { Input } from '@/shared/ui/base/input'
import { ChipRadio } from '@/shared/ui/ChipRadio'
import { Field } from '@/shared/ui/Field'
import { RouteSign } from '@/shared/ui/RouteSign'
import { Loading, LoadFailed, StatePanel } from '@/shared/ui/StatePanel'
import { DriverPage } from './DriverLayout'

/** DR11 인수 번호. 받는 사람에게 들은 번호를 넣어야 하차가 완료된다. */
export function ReceiptPage() {
  const { assignmentId = '' } = useParams()
  const assignment = useAssignment(assignmentId)
  return (
    <DriverPage
      title="인수 번호 확인"
      back={<Link to="/driver/trip" className="inline-flex min-h-10 items-center font-semibold text-sign">내 운송으로</Link>}
    >
      {assignment.data ? (
        <>
          <section className="rounded-2xl bg-white p-2"><RouteSign order={assignment.data.request} size="s" /></section>
          <ReceiptBody assignment={assignment.data} />
        </>
      ) : assignment.isError ? (
        <LoadFailed message={assignment.error.message} onRetry={() => void assignment.refetch()} />
      ) : (
        <Loading rows={2} />
      )}
    </DriverPage>
  )
}

function ReceiptBody({ assignment }: { assignment: Assignment }) {
  const { assignment_id, receipt, proofs, status } = assignment
  const trips = <Button asChild className="w-full"><Link to="/driver/trip">내 운송으로 가기</Link></Button>
  if (status === 'COMPLETED')
    return (
      <StatePanel title="하차를 완료했습니다" action={trips}>
        {receipt?.confirmed_at && `${clock(receipt.confirmed_at)}에 ${receipt.confirmed_by === 'CODE' ? '인수 번호를 확인했습니다.' : '화주가 하차를 승인했습니다.'}`}
      </StatePanel>
    )
  if (!receipt?.arrived_at)
    return <StatePanel title="아직 하차지에 도착하지 않았습니다" action={trips}>내 운송에서 하차지 도착을 누르면 받는 사람에게 인수 번호를 보냅니다.</StatePanel>

  const { exception, code } = receipt
  return (
    <>
      {exception?.status === 'REJECTED' && (
        <p role="alert" className="rounded-xl bg-brake-tint px-4 py-3 text-[15px] text-[#7d1d0c]">
          <b>화주가 하차 승인 요청을 반려했습니다.</b><br />{exception.reject_reason}
        </p>
      )}
      {code && <CodeForm assignmentId={assignment_id} receipt={receipt} code={code} />}
      {exception?.status === 'PENDING' ? (
        <StatePanel title="화주의 승인을 기다리고 있습니다">
          {clock(exception.requested_at)}에 보낸 사유: {exception.reason}
          {code && '\n인수 번호를 받으면 입력하여 하차를 완료할 수 있습니다.'}
        </StatePanel>
      ) : (
        <ApprovalForm key={receipt.receiver_name ? 'code' : 'photo'} assignmentId={assignment_id} noReceiver={!receipt.receiver_name} hasPhoto={proofs.length > 0} />
      )}
    </>
  )
}

const BLOCKED: Record<string, string | null> = {
  SENT: null,
  EXPIRED: '인수 번호의 유효 시간이 지났습니다. 번호를 다시 보내 주세요.',
  LOCKED: '인수 번호를 5회 잘못 입력해 잠겼습니다. 번호를 다시 보내 주세요.',
}

const codeOf = (error: unknown) => (error instanceof ApiError ? error.code : null)

function CodeForm({ assignmentId, receipt, code: sent }: { assignmentId: string; receipt: Receipt; code: NonNullable<Receipt['code']> }) {
  const [typed, setTyped] = useState('')
  const verify = useVerifyCode(assignmentId)
  const resend = useSendCode(assignmentId)
  const { online } = useConnection()
  const waiting = useWaiting(sent.resend_at)
  const blocked = BLOCKED[sent.status]
  const limit = codeOf(resend.error) === 'RESEND_LIMIT'
  // 막힌 뒤에는 막힌 이유만 보여 준다. 남은 횟수는 거절된 뒤 다시 조회한 값이다.
  const wrong = codeOf(verify.error) === 'CODE_MISMATCH' ? `\n${sent.remaining_attempts}번 더 입력할 수 있습니다.` : ''
  const error = blocked ?? (verify.error && verify.error.message + wrong) ?? undefined

  function submit(event: FormEvent) {
    event.preventDefault()
    verify.mutate(digits(typed), { onError: (failure) => { if (codeOf(failure) === 'CODE_MISMATCH') setTyped('') } })
  }

  return (
    <form onSubmit={submit} className="grid gap-3 rounded-xl bg-white p-4">
      <p className="text-[15px] text-sub whitespace-pre-line">
        <b className="text-ink">{receipt.receiver_name}</b> 님({receipt.receiver_phone})에게 인수 번호를 보냈습니다.{'\n'}화물을 확인한 뒤 번호를 알려 달라고 요청해 주세요.
      </p>
      <Field
        label="인수 번호 6자리"
        hint={blocked ? undefined : { id: 'code-hint', text: `${clock(sent.expires_at)}까지 사용할 수 있는 번호입니다.` }}
        error={error}
      >
        <Input
          required
          inputMode="numeric"
          autoComplete="off"
          pattern="[0-9]{3} ?[0-9]{3}"
          title="숫자 6자리를 입력해 주세요."
          maxLength={7}
          placeholder="000 000"
          aria-describedby="code-hint"
          className="h-16 text-center text-[28px] font-bold tracking-[0.2em]"
          disabled={Boolean(blocked)}
          value={typed}
          onChange={(event) => {
            const value = digits(event.target.value).slice(0, 6)
            setTyped(value.length > 3 ? `${value.slice(0, 3)} ${value.slice(3)}` : value)
          }}
        />
      </Field>
      {!blocked && (
        <Button type="submit" disabled={verify.isPending || resend.isPending || !online}>{verify.isPending ? '확인하는 중' : '확인하고 하차 완료'}</Button>
      )}
      {limit ? (
        <p className="text-sm text-sub whitespace-pre-line">인수 번호를 더 보낼 수 없습니다.{'\n'}아래에서 화주에게 하차 승인을 요청해 주세요.</p>
      ) : (
        <>
          <Button
            variant={blocked ? 'default' : 'outline'}
            size={blocked ? 'default' : 'sm'}
            disabled={waiting || resend.isPending || verify.isPending || !online}
            onClick={() => resend.mutate(undefined, { onSuccess: () => { setTyped(''); verify.reset() } })}
          >
            {resend.isPending ? '보내는 중' : '번호 다시 보내기'}
          </Button>
          <p className="text-sm text-sub whitespace-pre-line">{waiting && '1분 뒤에 다시 보낼 수 있습니다.\n'}다시 보내면 이전 인수 번호는 사용할 수 없습니다.</p>
        </>
      )}
    </form>
  )
}

/** 그 시각이 지나면 화면을 다시 그린다. */
function useWaiting(until: string) {
  const [, redraw] = useState(0)
  useEffect(() => {
    const left = Date.parse(until) - serverNow().getTime()
    if (left <= 0) return
    const timer = setTimeout(() => redraw((count) => count + 1), left + 50)
    return () => clearTimeout(timer)
  }, [until])
  return new Date(until) > serverNow()
}

const REASONS = [
  { code: 'ABSENT', name: '받는 사람이 없음' },
  { code: 'NO_MESSAGE', name: '메시지를 받지 못함' },
  { code: 'OTHER', name: '다른 사유' },
]

/** 번호를 받을 수 없을 때. 자동으로 끝나지 않고 화주가 사진을 보고 승인해야 한다. */
function ApprovalForm({ assignmentId, noReceiver, hasPhoto }: { assignmentId: string; noReceiver: boolean; hasPhoto: boolean }) {
  const [open, setOpen] = useState(noReceiver)
  const [why, setWhy] = useState(noReceiver ? 'OTHER' : '')
  const [detail, setDetail] = useState(noReceiver ? '받는 사람이 등록되지 않은 요청' : '')
  const [photo, setPhoto] = useState<{ file: File; id: string } | null>(null)
  const ask = useRequestApproval(assignmentId)
  const { online } = useConnection()

  if (!open) return <Button variant="outline" onClick={() => setOpen(true)}>인수 번호를 받지 못했나요?</Button>

  function submit(event: FormEvent) {
    event.preventDefault()
    const chosen = why === 'OTHER' ? '' : REASONS.find((reason) => reason.code === why)!.name
    ask.mutate({ reason: [chosen, detail.trim()].filter(Boolean).join('. '), photo: photo?.file ?? null, submission_id: photo?.id ?? '' })
  }
  return (
    <form onSubmit={submit} className="grid gap-4 rounded-xl bg-white p-4">
      <div>
        <h2 className="text-lg font-bold">화주에게 하차 승인 요청</h2>
        <p className="mt-1 text-[15px] text-sub whitespace-pre-line">
          {noReceiver && '받는 사람이 등록되지 않아 인수 번호를 보낼 수 없습니다.\n'}하차한 화물의 사진과 사유를 보내 주세요.{'\n'}화주가 승인하면 하차가 완료됩니다.
        </p>
      </div>
      <ChipRadio label="사유" name="reason" options={REASONS} value={why} onChange={setWhy} />
      <Field label={why === 'OTHER' ? '설명' : '설명 (선택)'}>
        <Input required={why === 'OTHER'} pattern=".*\S.*" title="사유를 입력해 주세요." maxLength={180} value={detail} onChange={(event) => setDetail(event.target.value)} />
      </Field>
      <Field label={hasPhoto ? '사진 더 올리기 (선택)' : '내린 화물 사진'}>
        <input
          type="file"
          required={!hasPhoto}
          accept="image/jpeg,image/png"
          className="w-full text-[15px] font-normal file:mr-3 file:min-h-11 file:rounded-[10px] file:border-[1.5px] file:border-solid file:border-road-line file:bg-white file:px-3.5 file:font-bold"
          onChange={(event) => {
            const file = event.target.files?.[0]
            setPhoto(file ? { file, id: newId() } : null)
          }}
        />
      </Field>
      {ask.error && <p role="alert" className="text-[15px] font-medium text-brake whitespace-pre-line">{sentenceLines(ask.error.message)}</p>}
      <Button type="submit" variant={noReceiver ? 'default' : 'outline'} disabled={ask.isPending || !online}>
        {ask.isPending ? '보내는 중' : '화주에게 보내기'}
      </Button>
    </form>
  )
}
