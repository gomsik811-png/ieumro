import { useConnection } from '@/features/connection'
import { useCancelRequest } from '@/features/requests'
import type { ShipperRequest } from '@/shared/api/types'
import { canCancel } from '@/shared/state/shipperView'
import { Button } from '@/shared/ui/base/button'
import { ConfirmDialog } from '@/shared/ui/ConfirmDialog'

export function CancelRequest({ request }: { request: ShipperRequest }) {
  const cancel = useCancelRequest()
  const { online } = useConnection()
  if (!canCancel(request)) return null
  return (
    <ConfirmDialog
      title="요청을 취소할까요?"
      description="취소한 요청은 되돌릴 수 없습니다. 다시 보내려면 새로 등록해야 합니다."
      confirm="요청 취소하기"
      onConfirm={() => cancel.mutate(request.request_id)}
      trigger={(open) => (
        <Button variant="outline" size="sm" disabled={cancel.isPending || !online} onClick={open}>
          {cancel.isPending ? '취소하는 중' : '요청 취소'}
        </Button>
      )}
    />
  )
}
