import { Link } from 'react-router'
import { useCalls } from '@/features/calls'
import { useConnection } from '@/features/connection'
import { useMe, useToggleCalling } from '@/features/session'
import { Button } from '@/shared/ui/base/button'
import { OrderCard } from '@/shared/ui/OrderCard'
import { Loading, LoadFailed, StatePanel } from '@/shared/ui/StatePanel'
import { DriverPage } from './DriverLayout'

/** DR04 콜 목록. 받을 수 있는 콜을 위에, 받을 수 없는 콜은 이유와 함께 아래에 둔다. */
export function CallListPage() {
  const me = useMe()
  const calls = useCalls()
  const toggle = useToggleCalling()
  const { online } = useConnection()
  const open = calls.data?.filter((call) => call.can_accept) ?? []
  const blocked = calls.data?.filter((call) => !call.can_accept) ?? []
  const missing = blocked.some((call) => call.reasons.some((reason) => reason.code === 'MISSING_DATA'))

  return (
    <DriverPage title="콜 목록">
      {me.data?.accepting_calls === false && (
        <StatePanel
          title="콜 받기가 꺼져 있습니다"
          action={<Button className="w-full" disabled={toggle.isPending || !online} onClick={() => toggle.mutate(true)}>콜 받기 켜기</Button>}
        >
          켜면 조건에 맞는 콜을 수락할 수 있습니다. 진행 중인 운송은 그대로 이어집니다.
        </StatePanel>
      )}
      {missing && (
        <StatePanel
          title="운행 정보가 부족합니다"
          action={<Button asChild className="w-full"><Link to="/driver/me/schedule/new">운행 일정 등록</Link></Button>}
        >
          근무 시간과 차량을 등록하면 조건에 맞는 콜을 받을 수 있습니다.
        </StatePanel>
      )}
      {calls.isPending && <Loading />}
      {calls.isError && !calls.data && <LoadFailed message={calls.error.message} onRetry={() => void calls.refetch()} />}
      {calls.data?.length === 0 && (
        <StatePanel title="올라온 콜이 없습니다">화주가 직접 배차로 화물을 올리면 여기에 나타납니다.</StatePanel>
      )}
      {open.length > 0 && <h2 className="px-1 pt-1 text-[15px] font-semibold">받을 수 있는 콜 {open.length}건</h2>}
      {open.map((call) => <OrderCard key={call.request_id} call={call} to={call.request_id} />)}
      {blocked.length > 0 && <h2 className="px-1 pt-2 text-[15px] font-semibold">받을 수 없는 콜 {blocked.length}건</h2>}
      {blocked.map((call) => <OrderCard key={call.request_id} call={call} to={call.request_id} />)}
    </DriverPage>
  )
}
