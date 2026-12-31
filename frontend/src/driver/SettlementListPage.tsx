import { Link } from 'react-router'
import { useAssignments } from '@/features/assignments'
import { useSettlement } from '@/features/settlement'
import type { Assignment } from '@/shared/api/types'
import { dayClock, won } from '@/shared/state/format'
import { RouteSign } from '@/shared/ui/RouteSign'
import { Loading, LoadFailed, StatePanel } from '@/shared/ui/StatePanel'
import { DriverPage } from './DriverLayout'

/** DR09 정산 목록. 서명을 마친 배차를 최근 상차 순서로 보여 준다. */
export function SettlementListPage() {
  const assignments = useAssignments()
  const rows = (assignments.data ?? [])
    .filter((assignment) => assignment.contract_status === 'SIGNED')
    .toSorted((a, b) => Date.parse(b.request.pickup_at) - Date.parse(a.request.pickup_at))
  return (
    <DriverPage title="정산">
      {assignments.isPending && <Loading />}
      {assignments.isError && !assignments.data && (
        <LoadFailed message={assignments.error.message} onRetry={() => void assignments.refetch()} />
      )}
      {assignments.data && rows.length === 0 && (
        <StatePanel title="정산할 운송이 없습니다">계약서에 서명을 마친 운송이 여기에 보입니다.</StatePanel>
      )}
      {rows.map((assignment) => <SettlementCard key={assignment.assignment_id} assignment={assignment} />)}
    </DriverPage>
  )
}

function SettlementCard({ assignment: { assignment_id, request } }: { assignment: Assignment }) {
  const { data, error } = useSettlement(assignment_id)
  const pending = data?.fare_items.filter((item) => item.status === 'PENDING').length ?? 0
  const state = !data ? (error ? '정산을 불러오지 못했습니다' : '불러오는 중')
    : data.status === 'COMPLETED' ? '정산 완료'
    : data.status === 'PENDING' ? '화주 결제 대기'
    : '정산 예정액'
  return (
    <Link to={`/driver/settlement/${assignment_id}`} aria-label={`요청 ${request.request_id} 정산`} className="block rounded-xl bg-white p-1.5">
      <RouteSign order={request} size="s" tone="plain" />
      <span className="flex items-end justify-between gap-3 px-2 pt-2 pb-1 text-[15px]">
        <span>
          {dayClock(request.pickup_at)} 상차
          <span className="block font-semibold">{state}{pending > 0 && ` · 추가 비용 ${pending}건 승인 대기`}</span>
        </span>
        {data && <b className="shrink-0 text-lg">{won(data.settlement_krw)}</b>}
      </span>
    </Link>
  )
}
