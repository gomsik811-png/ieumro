import { useState } from 'react'
import { useContract } from '@/features/contract'
import type { ShipperRequest } from '@/shared/api/types'
import { clock } from '@/shared/state/format'
import type { ShipperView } from '@/shared/state/shipperView'
import { Button } from '@/shared/ui/base/button'
import { ContractPaper } from '@/shared/ui/ContractPaper'
import { Loading, LoadFailed } from '@/shared/ui/StatePanel'
import { Steps } from '@/shared/ui/Steps'
import { DriverPanel } from './DriverPanel'
import { RequestFrame } from './Frame'
import { ReceiptPanel } from './ReceiptPanel'
import { SettlementPanel } from './SettlementPanel'
import { TransitMap } from './TransitMap'

const TITLE: Record<string, string> = {
  ASSIGNED: '화주와 기사 모두 서명했습니다. 상차를 기다립니다',
  LOADED: '기사가 상차를 완료했습니다',
  IN_TRANSIT: '하차지로 이동하고 있습니다',
  COMPLETED: '운송을 마쳤습니다',
}
/** 진행 단계에서 지금 하는 일. 상차와 출발은 기사가 버튼 하나로 처리한다. */
const PROGRESS: Record<string, number> = { ASSIGNED: 0, LOADED: 0, IN_TRANSIT: 1, COMPLETED: 2 }

/** SH07 운송 진행과 SH08~SH10 정산. 화주는 인수 번호를 받지 못한 하차만 승인한다. */
export function TransitView({ request, view }: { request: ShipperRequest; view: ShipperView }) {
  const contract = useContract(request.assignment!.assignment_id)
  const [open, setOpen] = useState(false)
  const terms = contract.data?.terms

  return (
    <RequestFrame
      request={request}
      step={view.step}
      title={request.status === 'IN_TRANSIT' && request.assignment!.receipt?.arrived_at ? '기사가 하차지에 도착했습니다' : TITLE[request.status]!}
      side={
        <section className="grid gap-3">
          <Button variant="outline" size="sm" aria-expanded={open} onClick={() => setOpen(!open)}>
            {open ? '계약서 접기' : '계약서 보기'}
          </Button>
          {open && contract.data && <ContractPaper contract={contract.data} order={request} />}
        </section>
      }
    >
      <ReceiptPanel request={request} />
      {request.status !== 'COMPLETED' && <TransitMap request={request} />}
      <SettlementPanel assignmentId={request.assignment!.assignment_id} />
      <section className="rounded-xl bg-white px-5 py-4">
        <h2 className="mb-3 text-lg font-bold">운송 단계</h2>
        <Steps
          current={PROGRESS[request.status]!}
          steps={[
            { name: '상차하고 출발' },
            { name: '하차 완료', note: request.status !== 'COMPLETED' ? `${clock(request.assignment!.expected_unload_at)} 예정` : undefined },
          ]}
        />
      </section>
      {terms ? (
        <DriverPanel terms={terms} unloadAt={request.assignment!.expected_unload_at} />
      ) : contract.isError ? (
        <LoadFailed message={contract.error.message} onRetry={() => void contract.refetch()} />
      ) : (
        <Loading rows={1} />
      )}
    </RequestFrame>
  )
}
