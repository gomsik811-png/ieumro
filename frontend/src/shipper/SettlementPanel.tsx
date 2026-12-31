import { sentenceLines } from '@/shared/ui/sentenceLines'
import { useState, type FormEvent } from 'react'
import { useConnection } from '@/features/connection'
import { useDecideFareItem, usePay, useSettlement } from '@/features/settlement'
import type { FareItem, Payment, PaymentCreate, Settlement } from '@/shared/api/types'
import { dayClock, won } from '@/shared/state/format'
import { Button } from '@/shared/ui/base/button'
import { Input } from '@/shared/ui/base/input'
import { ChipRadio } from '@/shared/ui/ChipRadio'
import { CostList } from '@/shared/ui/CostList'
import { FactList } from '@/shared/ui/FactList'
import { Field } from '@/shared/ui/Field'
import { Loading, LoadFailed } from '@/shared/ui/StatePanel'

const CARDS = [
  { code: 'APPROVE', name: '승인되는 카드' },
  { code: 'DECLINE', name: '거절되는 카드' },
  { code: 'NO_RESPONSE', name: '응답이 없는 카드' },
]
const cardName = (code: string) => CARDS.find((card) => card.code === code)?.name ?? code

/** SH08 추가 비용 승인, SH09 결제, SH10 정산 내역. 금액과 결제 가능 여부는 모두 서버가 정한다. */
export function SettlementPanel({ assignmentId }: { assignmentId: string }) {
  const settlement = useSettlement(assignmentId)
  const { data } = settlement
  if (settlement.isPending) return <Loading rows={1} />
  if (!data?.shipper) return <LoadFailed message={settlement.error?.message ?? ''} onRetry={() => void settlement.refetch()} />

  const { shipper: bill, fare_items: items } = data
  return (
    <section className="grid gap-4 rounded-xl bg-white px-5 py-4" aria-labelledby="settlement-title">
      <h2 id="settlement-title" className="text-lg font-bold" aria-live="polite">{titleOf(data)}</h2>
      {items.length > 0 && <CostList items={items} action={(item) => item.status === 'PENDING' && <Decide item={item} />} />}
      <FactList
        facts={[
          { label: '계약 운임', value: won(data.contract_fare_krw) },
          { label: '승인한 추가 비용', value: won(data.approved_extra_krw) },
          { label: data.status ? '기사 정산액' : '기사 정산 예정액', value: won(data.settlement_krw) },
          { label: `중개 수수료 ${Number((bill.fee_rate * 100).toFixed(2))}%`, value: won(bill.fee_krw) },
          { label: data.status === 'COMPLETED' ? '결제한 금액' : data.status ? '결제할 금액' : '결제 예정액', value: won(bill.total_krw), strong: true },
        ]}
      />
      {data.status === null && <p className="text-[15px] text-sub whitespace-pre-line">하차가 완료되면 결제할 수 있습니다.{'\n'}하차 전 승인한 추가 비용은 정산액에 포함됩니다.</p>}
      {data.status === 'PENDING' && <Pay assignmentId={assignmentId} settlement={data} payments={bill.payments} />}
      {bill.payments.length > 0 && <Payments rows={bill.payments} />}
    </section>
  )
}

const waitingCosts = (settlement: Settlement) => settlement.fare_items.filter((item) => item.status === 'PENDING').length

/** 하차 뒤의 순서는 기능 명세서 2장 P6의 15~18번을 따른다. */
function titleOf(settlement: Settlement) {
  if (settlement.status === 'COMPLETED') return '정산을 마쳤습니다'
  const last = settlement.shipper?.payments.at(-1)
  if (last?.status === 'REQUESTED') return '결제 결과를 확인하고 있습니다'
  if (waitingCosts(settlement)) return '기사가 올린 추가 비용을 확인해 주세요'
  if (settlement.status === null) return '정산 예정'
  return last?.status === 'DECLINED' ? '결제하지 못했습니다' : '운임을 결제해 주세요'
}

/** 비용 한 건의 승인과 반려. 한 건을 처리하는 동안 그 비용의 버튼만 모두 잠근다. */
function Decide({ item }: { item: FareItem }) {
  const decide = useDecideFareItem(item.fare_item_id)
  const { online } = useConnection()
  const [rejecting, setRejecting] = useState(false)
  const [reason, setReason] = useState('')
  const locked = decide.isPending || !online

  function reject(event: FormEvent) {
    event.preventDefault()
    if (reason.trim()) decide.mutate({ status: 'REJECTED', reject_reason: reason.trim() })
  }

  if (rejecting)
    return (
      <form onSubmit={reject} className="mt-3 grid gap-2.5">
        <Field label="반려 사유" hint={{ id: `${item.fare_item_id}-hint`, text: '기사에게 그대로 보입니다.' }}>
          <Input autoFocus required maxLength={500} aria-describedby={`${item.fare_item_id}-hint`} value={reason} onChange={(event) => setReason(event.target.value)} />
        </Field>
        <div className="flex gap-2">
          <Button variant="outline" size="sm" disabled={decide.isPending} onClick={() => setRejecting(false)}>취소</Button>
          <Button type="submit" size="sm" className="flex-1" disabled={locked || !reason.trim()}>{decide.isPending ? '반려하는 중' : '반려 확정'}</Button>
        </div>
      </form>
    )
  return (
    <div className="mt-3 flex gap-2">
      <Button variant="outline" size="sm" disabled={locked} aria-label={`${item.item_type} 반려하기`} onClick={() => setRejecting(true)}>반려하기</Button>
      <Button size="sm" className="flex-1" disabled={locked} aria-label={`${item.item_type} 승인하기`} onClick={() => decide.mutate({ status: 'APPROVED' })}>
        {decide.isPending ? '승인하는 중' : '승인하기'}
      </Button>
    </div>
  )
}

function Pay({ assignmentId, settlement, payments }: { assignmentId: string; settlement: Settlement; payments: Payment[] }) {
  const { pay, check, waiting, isPending } = usePay(assignmentId, payments)
  const { online } = useConnection()
  const [card, setCard] = useState<PaymentCreate['card']>('APPROVE')
  const total = settlement.shipper!.total_krw
  const last = payments.at(-1)

  if (waiting)
    return (
      <div className="grid gap-3">
        <p className="text-[15px] text-sub whitespace-pre-line">카드사 응답을 확인하지 못했습니다.{'\n'}중복 결제를 피하려면 새로 결제하지 말고 기존 결제 결과를 확인해 주세요.</p>
        <Button disabled={isPending || !online} onClick={check}>{isPending ? '확인하는 중' : '결제 결과 확인하기'}</Button>
      </div>
    )
  if (waitingCosts(settlement))
    return <p className="text-[15px] text-sub">추가 비용을 모두 승인하거나 반려하면 결제할 수 있습니다.</p>
  return (
    <div className="grid gap-3">
      {last?.status === 'DECLINED' && (
        <p role="alert" className="rounded-[10px] bg-brake-tint px-3.5 py-3 text-[15px] font-medium text-brake whitespace-pre-line">{last.failure_reason && <>{sentenceLines(last.failure_reason)}{'\n'}</>}다른 카드로 다시 결제해 주세요.</p>
      )}
      <ChipRadio label="시험 카드" name="card" options={CARDS} value={card} onChange={(code) => setCard(code as PaymentCreate['card'])} />
      <Button disabled={isPending || !online} onClick={() => pay({ total_krw: total, card })}>{isPending ? '결제하는 중' : `${won(total)} 결제하기`}</Button>
      <p className="text-sm text-sub whitespace-pre-line">시연용 모의 결제입니다.{'\n'}실제로 결제되지 않습니다.</p>
    </div>
  )
}

const RESULT: Record<string, string> = { REQUESTED: '확인 중', APPROVED: '승인', DECLINED: '거절' }

function Payments({ rows }: { rows: Payment[] }) {
  return (
    <div>
      <h3 className="text-[15px] font-semibold">결제 기록</h3>
      <ul>
        {rows.map((row) => (
          <li key={row.payment_id} className="flex justify-between gap-4 border-b border-road py-2 text-[15px] last:border-0">
            <span className="text-sub">{dayClock(row.requested_at)} · {cardName(row.card)}</span>
            <span className="shrink-0 font-medium">{won(row.total_krw)} {RESULT[row.status] ?? row.status}</span>
          </li>
        ))}
      </ul>
    </div>
  )
}
