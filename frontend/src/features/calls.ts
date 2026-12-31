import { sentenceLines } from '@/shared/ui/sentenceLines'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useNavigate } from 'react-router'
import { toast } from 'sonner'
import { api } from '@/shared/api/client'
import { ApiError, call, isNoReply } from '@/shared/api/error'
import type { Assignment, Call, HubPath } from '@/shared/api/types'
import { keys, refetch } from './keys'

export const useCalls = () =>
  useQuery({ queryKey: keys.calls, queryFn: () => call<Call[]>(api.GET('/api/calls/')), refetchInterval: 5_000 })

/** A51 두 거점 사이의 도로 경로. 바뀌지 않으므로 구간마다 한 번만 받는다. */
export const useHubPath = (origin_hub_id: string, destination_hub_id: string, enabled = true) =>
  useQuery({
    queryKey: keys.hubPath(origin_hub_id, destination_hub_id),
    enabled,
    queryFn: () => call<HubPath>(api.GET('/api/hubs/path/', { params: { query: { origin_hub_id, destination_hub_id } } })),
    staleTime: Infinity,
  })

/** 콜 수락. 확정되면 계약서로, 거절되면 콜 목록으로 돌아가 이유를 보여 준다. */
export function useAcceptCall() {
  const client = useQueryClient()
  const navigate = useNavigate()
  return useMutation({
    mutationFn: (requestId: string) =>
      call<Assignment>(
        api.POST('/api/calls/{request_id}/accept/', { params: { path: { request_id: requestId } } }),
      ),
    // 응답이 없거나 다른 처리와 겹쳤을 때만 같은 요청을 다시 보낸다.
    // 이미 수락됐으면 서버가 200과 기존 배차를 준다.
    retry: (count, error) => (isNoReply(error) && count < 3) || (isRetry(error) && count < 1),
    onSuccess: (assignment) => navigate(`/driver/assignments/${assignment.assignment_id}/contract`, { replace: true }),
    onError: async (error) => {
      if (isNoReply(error)) {
        toast.error(sentenceLines('수락 결과를 확인하지 못했습니다. 내 운송에서 배차 여부를 확인해 주세요.'))
        await navigate('/driver/trip')
        return
      }
      const reasons = error instanceof ApiError ? error.reasons.map((reason) => reason.message).join(' ') : ''
      toast.error(sentenceLines(error.message), { description: reasons ? sentenceLines(reasons) : undefined })
      await navigate('/driver/calls')
    },
    onSettled: () => refetch(client, 'calls', 'assignments'),
  })
}

const isRetry = (error: unknown) => error instanceof ApiError && error.code === 'RETRY'
