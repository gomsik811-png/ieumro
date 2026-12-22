import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import { api } from '@/shared/api/client'
import { call, isNoReply } from '@/shared/api/error'
import type { Assignment, TripStatus } from '@/shared/api/types'
import { keys, refetch } from './keys'

export const useAssignments = () =>
  useQuery({
    queryKey: keys.assignments,
    queryFn: () => call<Assignment[]>(api.GET('/api/assignments/')),
    refetchInterval: 5_000,
  })

export const useAssignment = (id: string) =>
  useQuery({
    queryKey: keys.assignment(id),
    queryFn: () =>
      call<Assignment>(api.GET('/api/assignments/{assignment_id}/', { params: { path: { assignment_id: id } } })),
    refetchInterval: 5_000,
  })

/** 상차 완료 → 운송 시작 → 하차 완료. 같은 상태를 다시 보내도 서버 기록은 늘지 않는다. */
export function useChangeStatus(assignmentId: string) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (status: TripStatus) =>
      call<Assignment>(
        api.POST('/api/assignments/{assignment_id}/status/', {
          params: { path: { assignment_id: assignmentId } },
          body: { status },
        }),
      ),
    retry: (count, error) => isNoReply(error) && count < 2,
    onError: (error) => toast.error(error.message),
    onSettled: () => refetch(client, 'assignments', 'me'),
  })
}
