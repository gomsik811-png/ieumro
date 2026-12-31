import { sentenceLines } from '@/shared/ui/sentenceLines'
import { useRef, useState, type FormEvent } from 'react'
import { Link, useNavigate, useParams } from 'react-router'
import { useConnection } from '@/features/connection'
import { useAddFareItem } from '@/features/settlement'
import { ApiError } from '@/shared/api/error'
import { newId } from '@/shared/state/format'
import { Button } from '@/shared/ui/base/button'
import { Input } from '@/shared/ui/base/input'
import { ChipRadio } from '@/shared/ui/ChipRadio'
import { ConfirmDialog } from '@/shared/ui/ConfirmDialog'
import { Field } from '@/shared/ui/Field'
import { DriverPage } from './DriverLayout'

// 서버는 항목 이름을 글자 그대로 받는다. 종류는 팀이 정할 때까지 예시 세 가지만 쓴다.
const TYPES = ['대기료', '수작업비', '통행료'].map((name) => ({ code: name, name }))
const BACK = 'inline-flex min-h-10 items-center font-semibold text-sign'

/** DR07 추가 비용 올리기 */
export function CostFormPage() {
  const { assignmentId = '' } = useParams()
  const navigate = useNavigate()
  const add = useAddFareItem(assignmentId)
  const { online } = useConnection()
  const [type, setType] = useState('')
  const [amount, setAmount] = useState('')
  const [reason, setReason] = useState('')
  const sent = useRef<{ id: string; body: string }>(undefined)
  const page = `/driver/settlement/${assignmentId}`
  const failure = add.error instanceof ApiError ? add.error : null
  const errorOf = (name: string) => failure?.fields[name]?.join(' ')

  function submit(event: FormEvent) {
    event.preventDefault()
    const body = { item_type: type, amount_krw: Number(amount), reason: reason.trim() }
    if (!body.reason) return
    // 같은 내용을 다시 보내면 같은 번호를 써서 한 건만 올라간다.
    const text = JSON.stringify(body)
    if (sent.current?.body !== text) sent.current = { id: newId(), body: text }
    add.mutate({ ...body, submission_id: sent.current.id })
  }

  return (
    <DriverPage
      title="추가 비용 올리기"
      back={type || amount || reason ? (
        <ConfirmDialog
          title="입력한 내용을 버릴까요?"
          description="아직 화주에게 보내지 않았습니다."
          confirm="버리고 나가기"
          onConfirm={() => void navigate(page)}
          trigger={(open) => <button type="button" className={BACK} onClick={open}>정산으로</button>}
        />
      ) : (
        <Link to={page} className={BACK}>정산으로</Link>
      )}
      foot={
        <div className="grid w-full gap-2">
          {failure && failure.code !== 'INVALID_INPUT' && <p role="alert" className="text-[15px] font-medium text-brake whitespace-pre-line">{sentenceLines(failure.message)}</p>}
          <Button type="submit" form="cost" className="w-full" disabled={add.isPending || !online}>{add.isPending ? '보내는 중' : '화주에게 보내기'}</Button>
        </div>
      }
    >
      <form id="cost" onSubmit={submit} className="grid gap-4 rounded-xl bg-white p-4">
        <ChipRadio label="항목" name="item_type" options={TYPES} value={type} onChange={setType} error={errorOf('item_type')} />
        <Field label="금액(원)" error={errorOf('amount_krw')}>
          <Input type="number" inputMode="numeric" required min={1} max={2147483647} step={1} placeholder="예: 20000" value={amount} onChange={(event) => setAmount(event.target.value)} />
        </Field>
        <Field label="사유" hint={{ id: 'reason-hint', text: '화주가 이 내용을 보고 승인합니다.' }} error={errorOf('reason')}>
          <Input required maxLength={500} pattern=".*\S.*" placeholder="예: 상차지에서 1시간 대기" aria-describedby="reason-hint" value={reason} onChange={(event) => setReason(event.target.value)} />
        </Field>
        <p className="text-sm text-sub whitespace-pre-line">화주에게 보낸 추가 비용은 수정하거나 삭제할 수 없습니다.{'\n'}잘못 등록했다면 화주에게 반려를 요청한 후 다시 등록해 주세요.</p>
      </form>
    </DriverPage>
  )
}
