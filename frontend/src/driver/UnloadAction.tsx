import { Link, useNavigate } from 'react-router'
import { useConnection } from '@/features/connection'
import { useArrive } from '@/features/receipt'
import type { Assignment } from '@/shared/api/types'
import { Button } from '@/shared/ui/base/button'
import { ConfirmDialog } from '@/shared/ui/ConfirmDialog'

/** 운송 중의 아래쪽 버튼. 도착을 알린 뒤에는 인수 번호 화면으로 간다. */
export function UnloadAction({ assignment, arrived }: { assignment: Assignment; arrived: boolean }) {
  const arrive = useArrive(assignment.assignment_id)
  const navigate = useNavigate()
  const { online } = useConnection()
  const next = `/driver/assignments/${assignment.assignment_id}/receipt`
  if (arrived) return <Button asChild className="w-full"><Link to={next}>인수 번호 입력하기</Link></Button>
  return (
    <ConfirmDialog
      title="하차지에 도착했나요?"
      description={`${assignment.request.destination.name}에 도착했다고 알리고, 받는 사람에게 인수 번호를 보냅니다.`}
      confirm="도착했습니다"
      onConfirm={() => arrive.mutate(undefined, { onSuccess: () => void navigate(next) })}
      trigger={(open) => (
        <Button className="w-full" disabled={arrive.isPending || !online} onClick={open}>
          {arrive.isPending ? '보내는 중' : '하차지 도착'}
        </Button>
      )}
    />
  )
}
