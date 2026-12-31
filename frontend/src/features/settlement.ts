import { sentenceLines } from '@/shared/ui/sentenceLines'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useNavigate } from 'react-router'
import { toast } from 'sonner'
import { api } from '@/shared/api/client'
import { call, isNoReply } from '@/shared/api/error'
import type { FareItem, FareItemCreate, FareItemDecide, Payment, PaymentCreate, Settlement } from '@/shared/api/types'
import { newId, won } from '@/shared/state/format'
import { keys, refetch } from './keys'

/** 정산과 추가 비용. 하차 전이면 status가 null이고 금액은 예정액이다. 정산을 마치면 더 바뀌지 않는다. */
export const useSettlement = (assignmentId: string) =>
  useQuery({
    queryKey: keys.settlement(assignmentId),
    queryFn: () =>
      call<Settlement>(
        api.GET('/api/assignments/{assignment_id}/settlement/', { params: { path: { assignment_id: assignmentId } } }),
      ),
    refetchInterval: ({ state }) => (state.data?.status === 'COMPLETED' ? false : 5_000),
  })

/** 기사의 추가 비용 올리기. 같은 submission_id로 다시 보내도 한 건만 올라간다. */
export function useAddFareItem(assignmentId: string) {
  const client = useQueryClient()
  const navigate = useNavigate()
  return useMutation({
    mutationFn: (body: FareItemCreate) =>
      call<FareItem>(
        api.POST('/api/assignments/{assignment_id}/fare-items/', { params: { path: { assignment_id: assignmentId } }, body }),
      ),
    retry: (count, error) => isNoReply(error) && count < 2,
    onSuccess: async (item) => {
      await refetch(client, 'assignments')
      toast.success(`${item.item_type} ${won(item.amount_krw)}을 화주에게 보냈습니다.`)
      await navigate(`/driver/settlement/${assignmentId}`, { replace: true })
    },
    // 이유는 입력 화면에 보인다. 연결이 돌아왔는지 바로 확인해 다시 보낼 수 있게 한다.
    onError: () => refetch(client, 'assignments'),
  })
}

/** 화주의 승인과 반려. 비용마다 따로 쓰면 처리 중인 비용의 버튼만 잠긴다. */
export function useDecideFareItem(fareItemId: string) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (body: FareItemDecide) =>
      call<FareItem>(api.POST('/api/fare-items/{fare_item_id}/decide/', { params: { path: { fare_item_id: fareItemId } }, body })),
    retry: (count, error) => isNoReply(error) && count < 2,
    onSuccess: (item) => toast.success(item.status === 'APPROVED' ? '추가 비용을 승인했습니다.' : '추가 비용을 반려했습니다.'),
    onError: (error) => toast.error(sentenceLines(error.message)),
    onSettled: () => refetch(client, 'assignments', 'requests'),
  })
}

/**
 * 모의 결제. 결과를 받지 못한 결제가 있으면 새로 만들지 않고 같은 번호로 다시 보내 결과를 확인한다.
 * 거절된 뒤에는 새 번호를 쓴다. 거절도 성공 응답으로 오므로 결과는 다시 조회한 결제 기록으로 보여 준다.
 */
export function usePay(assignmentId: string, payments: Payment[]) {
  const client = useQueryClient()
  const mutation = useMutation({
    mutationFn: (body: PaymentCreate) =>
      call<Payment>(
        api.POST('/api/assignments/{assignment_id}/payments/', { params: { path: { assignment_id: assignmentId } }, body }),
      ),
    retry: (count, error) => isNoReply(error) && count < 2,
    onError: (error) =>
      toast.error(sentenceLines(isNoReply(error) ? '결제 결과를 확인하지 못했습니다. 다시 누르면 같은 결제의 결과를 확인합니다.' : error.message)),
    onSettled: () => refetch(client, 'assignments', 'requests'),
  })
  const waiting = payments.find((payment) => payment.status === 'REQUESTED')
  // 응답을 못 받았고 서버 기록에도 없으면 서버가 받지 못했거나 아직 처리 중이다. 두 번 결제되지 않게 번호를 이어 쓴다.
  const lost = isNoReply(mutation.error) ? mutation.variables?.payment_key : undefined
  const reusable = payments.some((payment) => payment.payment_key === lost) ? undefined : lost

  return {
    isPending: mutation.isPending,
    waiting,
    pay: (body: Omit<PaymentCreate, 'payment_key'>) => mutation.mutate({ ...body, payment_key: reusable ?? newId() }),
    check: () =>
      waiting &&
      mutation.mutate({ payment_key: waiting.payment_key, total_krw: waiting.total_krw, card: waiting.card as PaymentCreate['card'] }),
  }
}
