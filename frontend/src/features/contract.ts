import { sentenceLines } from '@/shared/ui/sentenceLines'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import { api } from '@/shared/api/client'
import { call, isNoReply } from '@/shared/api/error'
import type { Contract } from '@/shared/api/types'
import { keys, refetch } from './keys'

export const useContract = (assignmentId: string) =>
  useQuery({
    queryKey: keys.contract(assignmentId),
    queryFn: () =>
      call<Contract>(
        api.GET('/api/assignments/{assignment_id}/contract/', { params: { path: { assignment_id: assignmentId } } }),
      ),
    refetchInterval: 5_000,
  })

/** 화주와 기사가 함께 쓴다. 누구의 서명인지는 서버가 로그인한 계정으로 정한다. */
export function useSignContract(assignmentId: string) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (content_sha256: string) =>
      call(
        api.POST('/api/assignments/{assignment_id}/contract/sign/', {
          params: { path: { assignment_id: assignmentId } },
          body: { content_sha256 },
        }),
      ),
    retry: (count, error) => isNoReply(error) && count < 2,
    // 계약서가 바뀌었으면(STALE_CONTRACT) 새 내용을 보여 주고, 다시 누르기 전에는 서명하지 않는다.
    onError: (error) => toast.error(sentenceLines(error.message)),
    onSettled: () => refetch(client, 'assignments', 'requests'),
  })
}
