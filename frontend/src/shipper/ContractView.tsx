import { useConnection } from '@/features/connection'
import { useContract, useSignContract } from '@/features/contract'
import type { ShipperRequest } from '@/shared/api/types'
import type { ShipperView } from '@/shared/state/shipperView'
import { Button } from '@/shared/ui/base/button'
import { ContractPaper } from '@/shared/ui/ContractPaper'
import { Loading, LoadFailed, StatePanel } from '@/shared/ui/StatePanel'
import { DriverPanel } from './DriverPanel'
import { RequestFrame } from './Frame'

/** SH06 계약 서명 */
export function ContractView({ request, view }: { request: ShipperRequest; view: ShipperView }) {
  const assignmentId = request.assignment!.assignment_id
  const contract = useContract(assignmentId)
  const sign = useSignContract(assignmentId)
  const { online } = useConnection()
  const signed = contract.data?.signed_roles.includes('SHIPPER')

  return (
    <RequestFrame
      request={request}
      step={view.step}
      title="먼저 수락한 기사로 배차가 확정되었습니다"
      side={
        contract.data ? (
          <section className="grid gap-3">
            <ContractPaper contract={contract.data} order={request} />
            {!signed && (
              <Button className="sticky bottom-4 shadow-[0_0_0_8px_white]" disabled={sign.isPending || !online} onClick={() => sign.mutate(contract.data.content_sha256)}>
                {sign.isPending ? '서명하는 중' : '계약서에 서명하기'}
              </Button>
            )}
          </section>
        ) : contract.isError ? (
          <LoadFailed message={contract.error.message} onRetry={() => void contract.refetch()} />
        ) : (
          <Loading rows={2} />
        )
      }
    >
      {contract.data && <DriverPanel terms={contract.data.terms} unloadAt={request.assignment!.expected_unload_at} />}
      <StatePanel title={signed ? '기사의 서명을 기다립니다' : '계약서를 확인하고 서명해 주세요'}>
        두 사람이 모두 서명해야 기사가 상차를 완료할 수 있습니다.
      </StatePanel>
    </RequestFrame>
  )
}
