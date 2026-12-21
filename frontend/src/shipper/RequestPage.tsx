import { useParams } from 'react-router'
import { useRequest } from '@/features/requests'
import { serverNow } from '@/shared/api/clock'
import { shipperView } from '@/shared/state/shipperView'
import { Loading, LoadFailed } from '@/shared/ui/StatePanel'
import { ClosedView } from './ClosedView'
import { ContractView } from './ContractView'
import { HoldView } from './HoldView'
import { OpenView } from './OpenView'
import { TransitView } from './TransitView'

const SCREENS = { open: OpenView, hold: HoldView, contract: ContractView, transit: TransitView, closed: ClosedView }

/** 요청의 상태에 맞는 화면을 고른다. 버튼을 누른 뒤에도 화면을 직접 옮기지 않고 다시 조회한 상태를 따른다. */
export function RequestPage() {
  const { requestId = '' } = useParams()
  const request = useRequest(requestId)
  if (request.isPending) return <div className="p-4 lg:p-6"><Loading /></div>
  if (!request.data)
    return <div className="p-4 lg:p-6"><LoadFailed message={request.error?.message ?? ''} onRetry={() => void request.refetch()} /></div>
  const view = shipperView(request.data, serverNow())
  const Screen = SCREENS[view.screen]
  return <Screen key={request.data.request_id} request={request.data} view={view} />
}
