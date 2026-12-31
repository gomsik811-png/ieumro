import { Link, useParams } from 'react-router'
import { useAssignment } from '@/features/assignments'
import { useSettlement } from '@/features/settlement'
import type { Settlement } from '@/shared/api/types'
import { dayClock, won } from '@/shared/state/format'
import { Button } from '@/shared/ui/base/button'
import { CostList } from '@/shared/ui/CostList'
import { FactList } from '@/shared/ui/FactList'
import { RouteSign } from '@/shared/ui/RouteSign'
import { Loading, LoadFailed } from '@/shared/ui/StatePanel'
import { DriverPage } from './DriverLayout'

function messageOf({ status, settled_at }: Settlement) {
  if (status === 'COMPLETED') return `정산 완료${settled_at ? ` · ${dayClock(settled_at)}` : ''}`
  return status === 'PENDING' ? '화주 결제를 기다립니다' : '하차를 마치면 정산을 시작합니다'
}

/** DR09 배차 한 건의 정산. 화주의 수수료와 결제 기록은 서버가 보내지 않는다. */
export function SettlementPage() {
  const { assignmentId = '' } = useParams()
  const assignment = useAssignment(assignmentId)
  const settlement = useSettlement(assignmentId)
  const failed = [assignment, settlement].find((query) => query.isError && !query.data)
  const { data } = settlement
  const signed = assignment.data?.contract_status === 'SIGNED'

  return (
    <DriverPage
      title="정산"
      back={<Link to="/driver/settlement" className="inline-flex min-h-10 items-center font-semibold text-sign">정산 목록으로</Link>}
      foot={signed && data && data.status !== 'COMPLETED' && (
        <Button asChild className="w-full"><Link to={`/driver/settlement/${assignmentId}/cost`}>추가 비용 올리기</Link></Button>
      )}
    >
      {failed && <LoadFailed message={failed.error!.message} onRetry={() => void failed.refetch()} />}
      {!failed && !(assignment.data && data) && <Loading rows={2} />}
      {assignment.data && data && (
        <>
          <section className="rounded-2xl bg-white px-2 pt-2 pb-3.5">
            <RouteSign order={assignment.data.request} />
            <p className="px-2 pt-3.5 text-[21px] leading-snug font-bold tracking-tight" aria-live="polite">{messageOf(data)}</p>
          </section>
          <section className="rounded-xl bg-white p-4">
            <FactList
              facts={[
                { label: '요청 번호', value: assignment.data.request_id },
                { label: '계약 운임', value: won(data.contract_fare_krw) },
                { label: '승인된 추가 비용', value: won(data.approved_extra_krw) },
                { label: data.status ? '정산액' : '정산 예정액', value: won(data.settlement_krw), strong: true },
              ]}
            />
            <p className="mt-2 text-sm text-sub">중개 수수료는 화주가 따로 내며 이 금액에서 빼지 않습니다.</p>
            <Button asChild variant="outline" size="sm" className="mt-3 w-full">
              <Link to={`/driver/assignments/${assignmentId}/contract`}>계약서 보기</Link>
            </Button>
          </section>
          <section className="rounded-xl bg-white p-4">
            <h2 className="mb-2 text-lg font-bold">추가 비용</h2>
            {data.fare_items.length > 0
              ? <CostList items={data.fare_items} />
              : <p className="text-[15px] text-sub whitespace-pre-line">등록한 추가 비용이 없습니다.{'\n'}대기료, 수작업비, 통행료가 발생하면 화주에게 승인을 요청해 주세요.</p>}
          </section>
        </>
      )}
    </DriverPage>
  )
}
