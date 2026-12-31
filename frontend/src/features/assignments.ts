import { sentenceLines } from '@/shared/ui/sentenceLines'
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

type Move = { status: TripStatus; lat?: number; lon?: number }

/** 답이 오지 않으면 두 번 더 보낸다. 같은 상태를 다시 보내도 서버 기록은 늘지 않는다. */
async function move(assignmentId: string, body: Move, tries = 3): Promise<Assignment> {
  try {
    return await call<Assignment>(
      api.POST('/api/assignments/{assignment_id}/status/', { params: { path: { assignment_id: assignmentId } }, body }),
    )
  } catch (error) {
    if (tries > 1 && isNoReply(error)) return move(assignmentId, body, tries - 1)
    throw error
  }
}

/** 상차 완료 → 운송 시작 → 하차 완료. LOADED를 보내면 이어서 출발까지 처리한다. */
export function useChangeStatus(assignmentId: string) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: async ({ status, here }: { status: TripStatus; here?: () => Promise<{ lat: number; lon: number } | null> }) => {
      if (status !== 'LOADED') return move(assignmentId, { status })
      await move(assignmentId, { status, ...(await here?.()) })
      return move(assignmentId, { status: 'IN_TRANSIT' })
    },
    onError: (error) => toast.error(sentenceLines(error.message)),
    onSettled: () => refetch(client, 'assignments', 'me'),
  })
}
