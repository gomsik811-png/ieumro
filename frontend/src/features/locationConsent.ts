import { sentenceLines } from '@/shared/ui/sentenceLines'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import { api } from '@/shared/api/client'
import { call } from '@/shared/api/error'
import type { LocationConsent } from '@/shared/api/types'
import { keys } from './keys'

/** 화면에 보여 주는 동의 문구의 버전. 문구를 바꾸면 서버의 CONSENT_VERSION과 함께 올린다. */
export const CONSENT_VERSION = 'LOC-v2'
const PATH = '/api/driver/location-consent/'

/** A45 위치 제공 동의. agreed_at이 null이면 동의하지 않은 상태다. */
export const useLocationConsent = () =>
  useQuery({ queryKey: keys.locationConsent, queryFn: () => call<LocationConsent>(api.GET(PATH)) })

/** A46 동의, A47 거두기 */
export function useChangeLocationConsent() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (agree: boolean) =>
      call<LocationConsent>(agree ? api.POST(PATH, { body: { version: CONSENT_VERSION } }) : api.DELETE(PATH)),
    onSuccess: (saved) => {
      client.setQueryData(keys.locationConsent, saved)
      // 거두면 서버가 지운 위치를 지도에서도 바로 없앤다.
      void client.invalidateQueries({ queryKey: ['location'] })
    },
    onError: (error) => toast.error(sentenceLines(error.message)),
  })
}
