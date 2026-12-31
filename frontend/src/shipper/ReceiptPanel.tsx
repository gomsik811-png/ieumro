import { sentenceLines } from '@/shared/ui/sentenceLines'
import { useCallback, useState, type FormEvent } from 'react'
import { useAssignment } from '@/features/assignments'
import { useConnection } from '@/features/connection'
import { useChangeReceiver, useDecideApproval, useProofPhoto, useReceiverMessages, useSendCode } from '@/features/receipt'
import { ApiError } from '@/shared/api/error'
import type { Receipt, ShipperRequest } from '@/shared/api/types'
import { clock, MOBILE, phone } from '@/shared/state/format'
import { Button } from '@/shared/ui/base/button'
import { Input } from '@/shared/ui/base/input'
import { ConfirmDialog } from '@/shared/ui/ConfirmDialog'
import { FactList } from '@/shared/ui/FactList'
import { Field } from '@/shared/ui/Field'
import { Loading, LoadFailed } from '@/shared/ui/StatePanel'

/** SH07 하차 확인. 받는 사람을 고치고, 인수 번호 없이 끝내 달라는 요청을 승인하거나 반려한다. */
export function ReceiptPanel({ request }: { request: ShipperRequest }) {
  const { assignment_id, receipt } = request.assignment!
  const [editing, setEditing] = useState(false)
  const resend = useSendCode(assignment_id)
  const { online } = useConnection()
  const ended = request.status === 'COMPLETED'
  // 인수 번호가 생기기 전에 끝난 운송은 보여 줄 기록이 없다.
  if (!receipt || (ended && !receipt.confirmed_at)) return null
  const { receiver_name, receiver_phone, code, exception, arrived_at } = receipt
  const stuck = !ended && (code?.status === 'EXPIRED' || code?.status === 'LOCKED')
  return (
    <section className="grid gap-3 rounded-xl bg-white px-5 py-4">
      <h2 className="text-lg font-bold">하차 확인</h2>
      <p aria-live="polite" className="text-[15px] text-sub whitespace-pre-line">{sentenceLines(progress(receipt))}</p>
      {!ended && exception?.status === 'PENDING' && <Approval assignmentId={assignment_id} exception={exception} />}
      {editing && !ended ? (
        <ReceiverForm requestId={request.request_id} receipt={receipt} onClose={() => setEditing(false)} />
      ) : (
        <>
          <FactList facts={[{ label: '받는 사람', value: receiver_name ? `${receiver_name}, ${receiver_phone}` : '등록하지 않음' }]} />
          {!ended && (
            <div className="flex flex-wrap gap-2">
              <Button variant="outline" size="sm" onClick={() => setEditing(true)}>{receiver_name ? '받는 사람 정보 수정' : '받는 사람 등록'}</Button>
              {stuck && <Button variant="outline" size="sm" disabled={resend.isPending || !online} onClick={() => resend.mutate()}>번호 다시 보내기</Button>}
            </div>
          )}
        </>
      )}
      <DemoPhone requestId={request.request_id} name={receiver_name} arrived={arrived_at !== null} />
    </section>
  )
}

function progress({ arrived_at, receiver_name, code, confirmed_at, confirmed_by, exception }: Receipt) {
  if (confirmed_at) return `${clock(confirmed_at)}에 ${confirmed_by === 'CODE' ? '받는 사람의 인수 번호로' : '화주의 승인으로'} 하차를 확인했습니다.`
  if (exception?.status === 'PENDING') return '기사가 인수 번호를 받지 못해 하차 승인을 요청했습니다. 사진과 사유를 확인해 주세요.'
  if (!receiver_name) return '받는 사람을 등록하지 않으면 기사가 보낸 사진을 화주가 직접 승인해야 하차가 완료됩니다.'
  if (!arrived_at) return '기사가 하차지에 도착하면 받는 사람에게 인수 번호를 보냅니다. 기사가 그 번호를 입력해야 하차가 완료됩니다.'
  if (code?.status === 'LOCKED') return '기사가 인수 번호를 5회 잘못 입력해 잠겼습니다. 번호를 다시 보내 주세요.'
  if (code?.status === 'EXPIRED') return '인수 번호의 유효 시간이 지났습니다. 번호를 다시 보내 주세요.'
  return `기사가 ${clock(arrived_at)}에 하차지에 도착했습니다. 받는 사람이 기사에게 인수 번호를 알려 주면 하차가 완료됩니다.`
}

function Approval({ assignmentId, exception }: { assignmentId: string; exception: NonNullable<Receipt['exception']> }) {
  const assignment = useAssignment(assignmentId)
  const decide = useDecideApproval(assignmentId)
  const { online } = useConnection()
  const [rejecting, setRejecting] = useState(false)
  const [reason, setReason] = useState('')
  const busy = decide.isPending || !online

  function reject(event: FormEvent) {
    event.preventDefault()
    decide.mutate({ status: 'REJECTED', reject_reason: reason.trim() })
  }
  return (
    <div className="grid gap-3 rounded-lg border-[1.5px] border-road-line p-4">
      <p className="text-[15px]"><b>{clock(exception.requested_at)} 기사의 사유</b><br />{exception.reason}</p>
      {assignment.data ? (
        assignment.data.proofs.map(({ proof_id }) => <ProofPhoto key={proof_id} assignmentId={assignmentId} proofId={proof_id} />)
      ) : assignment.isError ? (
        <LoadFailed message={assignment.error.message} onRetry={() => void assignment.refetch()} />
      ) : (
        <Loading rows={1} />
      )}
      {rejecting ? (
        <form onSubmit={reject} className="grid gap-3">
          <Field label="반려 사유">
            <Input required pattern=".*\S.*" title="반려 사유를 입력해 주세요." maxLength={200} placeholder="예: 화물이 보이게 다시 찍어 주세요" value={reason} onChange={(event) => setReason(event.target.value)} />
          </Field>
          <div className="flex gap-2">
            <Button variant="outline" size="sm" onClick={() => setRejecting(false)}>닫기</Button>
            <Button type="submit" size="sm" disabled={busy}>반려하기</Button>
          </div>
        </form>
      ) : (
        <div className="flex flex-wrap gap-2">
          <ConfirmDialog
            title="하차를 승인할까요?"
            description="승인하면 인수 번호 없이 하차가 완료되고 되돌릴 수 없습니다. 받는 사람에게 화물을 받았는지 먼저 확인해 주세요."
            confirm="하차 승인"
            onConfirm={() => decide.mutate({ status: 'APPROVED' })}
            trigger={(open) => <Button size="sm" disabled={busy} onClick={open}>{decide.isPending ? '처리하는 중' : '승인하고 하차 완료'}</Button>}
          />
          <Button variant="outline" size="sm" disabled={busy} onClick={() => setRejecting(true)}>반려</Button>
        </div>
      )}
    </div>
  )
}

function ProofPhoto({ assignmentId, proofId }: { assignmentId: string; proofId: string }) {
  const photo = useProofPhoto(assignmentId, proofId)
  const blob = photo.data
  const show = useCallback((image: HTMLImageElement) => {
    const url = URL.createObjectURL(blob!)
    image.src = url
    return () => URL.revokeObjectURL(url)
  }, [blob])
  if (photo.isError && !blob) return <LoadFailed message={photo.error.message} onRetry={() => void photo.refetch()} />
  if (!blob) return <Loading rows={1} />
  return <img ref={show} alt="기사가 올린 하차 사진" className="max-h-80 w-full rounded-lg bg-road object-contain" />
}

function ReceiverForm({ requestId, receipt, onClose }: { requestId: string; receipt: Receipt; onClose: () => void }) {
  const [name, setName] = useState(receipt.receiver_name ?? '')
  const [mobile, setMobile] = useState(receipt.receiver_phone ?? '')
  const save = useChangeReceiver(requestId)
  const { online } = useConnection()
  const errorOf = (field: string) => (save.error instanceof ApiError ? save.error.fields[field]?.join(' ') : undefined)

  function submit(event: FormEvent) {
    event.preventDefault()
    save.mutate({ receiver_name: name.trim(), receiver_phone: phone(mobile) }, { onSuccess: onClose })
  }
  return (
    <form onSubmit={submit} className="grid gap-3 sm:grid-cols-2">
      <Field label="받는 사람" error={errorOf('receiver_name')}>
        <Input required pattern=".*\S.*" title="이름을 입력해 주세요." maxLength={50} autoComplete="off" value={name} onChange={(event) => setName(event.target.value)} />
      </Field>
      <Field label="받는 사람 휴대폰" error={errorOf('receiver_phone')}>
        <Input
          type="tel" inputMode="tel" required pattern={MOBILE} title="010-1234-5678처럼 휴대폰 번호를 입력해 주세요."
          maxLength={13} autoComplete="off" value={mobile} onChange={(event) => setMobile(event.target.value)}
        />
      </Field>
      {receipt.arrived_at && <p className="text-sm text-sub sm:col-span-2 whitespace-pre-line">저장하면 새로운 인수 번호를 보냅니다.{'\n'}이전 번호는 사용할 수 없습니다.</p>}
      {save.error && !errorOf('receiver_name') && !errorOf('receiver_phone') && <p role="alert" className="text-[15px] font-medium text-brake sm:col-span-2 whitespace-pre-line">{sentenceLines(save.error.message)}</p>}
      <div className="flex gap-2 sm:col-span-2">
        <Button variant="outline" size="sm" onClick={onClose}>닫기</Button>
        <Button type="submit" size="sm" disabled={save.isPending || !online}>{save.isPending ? '저장하는 중' : '저장'}</Button>
      </div>
    </form>
  )
}

/** 실제 문자 대신 보여 주는 받는 사람의 휴대폰. 시연 서버에서 화주에게만 나온다. */
function DemoPhone({ requestId, name, arrived }: { requestId: string; name: string | null; arrived: boolean }) {
  const [open, setOpen] = useState(false)
  const messages = useReceiverMessages(requestId, open)
  if (!messages.data) return null
  return (
    <div className="grid gap-3 border-t border-road pt-3">
      <Button variant="outline" size="sm" className="justify-self-start" aria-expanded={open} onClick={() => { setOpen(!open); void messages.refetch() }}>
        {open ? '받는 사람 휴대폰 닫기' : '받는 사람 휴대폰 보기 (시연)'}
      </Button>
      {open && (
        <section aria-label="받는 사람 휴대폰" aria-live="polite" className="mx-auto grid w-full max-w-[340px] content-start gap-3 rounded-[28px] border-[6px] border-ink bg-road px-3 pt-4 pb-6">
          <div className="text-center">
            <h3 className="font-bold">{name ?? '받는 사람'} 님의 휴대폰</h3>
            <p className="text-sm text-sub whitespace-pre-line">시연용입니다.{'\n'}실제 문자는 보내지 않습니다.</p>
          </div>
          {messages.data.length === 0 && <p className="rounded-2xl bg-white px-4 py-3 text-[15px] text-sub">{arrived ? '아직 받은 메시지가 없습니다.' : '기사가 하차지에 도착하면 메시지가 옵니다.'}</p>}
          {messages.data.map(({ body, sent_at }, index) => (
            <div key={sent_at + index}>
              <p className={index === 0 ? 'rounded-2xl rounded-tl-xs bg-white px-4 py-3 whitespace-pre-line' : 'rounded-2xl rounded-tl-xs bg-white/60 px-4 py-3 whitespace-pre-line text-sub'}>
                {/* 인수 번호는 줄이 바뀌어도 나뉘지 않게 굵게 묶는다. */}
                {body.split(/(\d{3} \d{3})/).map((part, at) => (at % 2 ? <b key={at} className="text-lg whitespace-nowrap">{part}</b> : part))}
              </p>
              <p className="mt-1 px-1 text-sm text-sub">{clock(sent_at)}{index > 0 && ', 이전 메시지'}</p>
            </div>
          ))}
        </section>
      )}
    </div>
  )
}
