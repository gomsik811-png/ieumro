import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useNavigate } from 'react-router'
import { toast } from 'sonner'
import { api } from '@/shared/api/client'
import { call } from '@/shared/api/error'
import type { Region } from '@/shared/api/types'
import { keys } from './keys'

/** 고를 수 있는 지역 목록. 거의 바뀌지 않아 한 번만 불러온다. */
export const useRegions = () =>
  useQuery({ queryKey: keys.regions, queryFn: () => call<Region[]>(api.GET('/api/regions/')), staleTime: Infinity })

export const usePreferredRegions = () =>
  useQuery({ queryKey: keys.preferredRegions, queryFn: () => call<Region[]>(api.GET('/api/driver/preferred-regions/')) })

/** 고른 지역 전체를 보낸다. 서버는 보낸 목록으로 바꾼다. */
export function useSavePreferredRegions() {
  const client = useQueryClient()
  const navigate = useNavigate()
  return useMutation({
    mutationFn: (region_codes: string[]) =>
      call<Region[]>(api.PUT('/api/driver/preferred-regions/', { body: { region_codes } })),
    onSuccess: async (saved) => {
      client.setQueryData(keys.preferredRegions, saved)
      toast.success('선호 지역을 저장했습니다.')
      await navigate('/driver/me')
    },
  })
}
