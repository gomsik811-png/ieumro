import { sentenceLines } from '@/shared/ui/sentenceLines'
import { Link, useParams } from 'react-router'
import { useAssignment } from '@/features/assignments'
import { useConnection } from '@/features/connection'
import { useContract, useSignContract } from '@/features/contract'
import { Button } from '@/shared/ui/base/button'
import { ContractPaper } from '@/shared/ui/ContractPaper'
import { Loading, LoadFailed } from '@/shared/ui/StatePanel'
import { DriverPage } from './DriverLayout'

/** DR05 계약서 */
export function ContractPage() {
  const { assignmentId = '' } = useParams()
  const assignment = useAssignment(assignmentId)
  const contract = useContract(assignmentId)
  const sign = useSignContract(assignmentId)
  const { online } = useConnection()
  const failed = [assignment, contract].find((query) => query.isError && !query.data)
  const signed = contract.data?.signed_roles.includes('DRIVER')

  return (
    <DriverPage
      title="계약서 확인"
      back={<Link to="/driver/trip" className="inline-flex min-h-10 items-center font-semibold text-sign">내 운송으로</Link>}
      foot={
        contract.data &&
        (signed ? (
          <Button asChild className="w-full"><Link to="/driver/trip">내 운송으로 가기</Link></Button>
        ) : (
          <Button className="w-full" disabled={sign.isPending || !online} onClick={() => sign.mutate(contract.data.content_sha256)}>
            {sign.isPending ? '서명하는 중' : '계약서에 서명하기'}
          </Button>
        ))
      }
    >
      {failed && <LoadFailed message={failed.error!.message} onRetry={() => void failed.refetch()} />}
      {!failed && !(assignment.data && contract.data) && <Loading rows={2} />}
      {assignment.data && contract.data && (
        <>
          <p className="rounded-[10px] bg-sign-tint px-3.5 py-3 text-[15px] font-medium text-sign-deep whitespace-pre-line">
            {sentenceLines(contract.data.status === 'SIGNED'
              ? '화주와 기사 모두 서명했습니다. 이제 상차할 수 있습니다.'
              : signed
                ? '기사 서명을 완료했습니다. 화주가 서명하면 상차할 수 있습니다.'
                : '배차가 확정되었습니다. 화주와 기사 모두 서명하면 상차할 수 있습니다.')}
          </p>
          <ContractPaper contract={contract.data} order={assignment.data.request} />
        </>
      )}
    </DriverPage>
  )
}
