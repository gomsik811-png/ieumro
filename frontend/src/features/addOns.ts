import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '@/shared/api/client'
import { serverNow } from '@/shared/api/clock'
import { call, isNoReply } from '@/shared/api/error'
import type { components } from '@/shared/api/schema'
import { keys, refetch } from './keys'
import { respondOffer } from './recommendation'

type Schemas = components['schemas']
export type AddOnOffer = Schemas['OfferCard'] & { add_on: Schemas['AddOn'] }
export type Answer = 'ACCEPTED' | 'REJECTED'

export const canAnswer = (offer: AddOnOffer, now: Date) =>
  offer.response === 'PENDING' && Date.parse(offer.expires_at) > now.getTime()

const nonnegative = (value: number) => Number.isSafeInteger(value) && value >= 0

/** 서버 금액의 일관성만 확인한다. 값이 다르면 화면에서 재산정하거나 누락값을 0으로 채우지 않는다. */
export function hasConsistentCost({ fare_krw: fare, add_on }: AddOnOffer) {
  const { additional_cost_krw: total, additional_profit_krw: profit, operating_costs: parts } = add_on
  if (!nonnegative(fare) || !nonnegative(total) || !Number.isSafeInteger(profit) || profit !== fare - total) return false
  if (parts === null) return true // 예전 제안에는 총액만 있다.
  if (!parts) return false
  const { fuel_krw, toll_krw, other_krw } = parts
  return [fuel_krw, toll_krw, other_krw].every(nonnegative) && total === fuel_krw + toll_krw + other_krw
}

/** 내 운송을 열면 기존 제안만 읽는다. 새 검색은 앞선 제안을 닫으므로 버튼으로만 실행한다. */
export function useAddOns(tripId: string) {
  const client = useQueryClient()
  const offers = useQuery({
    queryKey: [...keys.offers, 'add-on', tripId],
    queryFn: async ({ signal }) => {
      const rows = await call<Schemas['OfferCard'][]>(
        api.GET('/api/offers/', { params: { query: { trip_id: tripId } }, signal }),
      )
      return rows.filter((row): row is AddOnOffer => row.add_on?.trip_id === tripId && row.response === 'PENDING')
    },
    refetchInterval: (query) => query.state.data?.length ? 5_000 : false,
    gcTime: 0,
  })

  const search = useMutation({
    mutationFn: (submissionId: string) => call<Schemas['AddOnResult']>(
      api.POST('/api/trips/{trip_id}/add-ons/', {
        params: { path: { trip_id: tripId } },
        body: { submission_id: submissionId },
      }),
    ),
    // 통신 재시도에는 같은 번호를 쓴다. 사용자가 다시 찾을 때만 새 번호를 보낸다.
    retry: (count, error) => isNoReply(error) && count < 1,
    // 다른 운행에 제안된 같은 요청도 마감될 수 있다.
    onSettled: () => refetch(client, 'offers'),
  })

  const answer = useMutation({
    mutationFn: async ({ offer, response }: { offer: AddOnOffer; response: Answer }) => {
      if (!canAnswer(offer, serverNow())) throw new Error('제안이 마감됐습니다. 다시 찾아 주세요.')
      const result = await respondOffer(offer.offer_id, response)
      const matches = 'assignment_id' in result
        ? response === 'ACCEPTED' && result.trip_id === tripId && result.request_id === offer.request_id
        : response === 'REJECTED' && result.offer_id === offer.offer_id && result.response === 'REJECTED'
      if (!matches) {
        throw new Error('제안과 응답이 일치하지 않습니다. 내 운송에서 배차를 다시 확인해 주세요.')
      }
      return result
    },
    onSettled: () => refetch(client, 'offers', 'assignments', 'calls', 'me'),
  })
  return { offers, search, answer }
}
