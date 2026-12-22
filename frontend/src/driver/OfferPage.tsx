import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useNavigate } from 'react-router'
import { useMe } from '@/features/session'
import { refetch } from '@/features/keys'
import { api } from '@/shared/api/client'
import { call } from '@/shared/api/error'
import type { components } from '@/shared/api/schema'
import { Button } from '@/shared/ui/base/button'
import { DriverPage } from './DriverLayout'

type Offer = components['schemas']['InitialOffer']
const clock = (iso: string) => new Intl.DateTimeFormat('ko-KR', {timeZone:'Asia/Seoul',hour:'2-digit',minute:'2-digit',hour12:false}).format(new Date(iso))
export function OfferPage() {
  const me = useMe()
  const client = useQueryClient()
  const navigate = useNavigate()
  const query = useQuery({queryKey:['offers'],queryFn:()=>call<Offer[]>(api.GET('/api/offers/')),refetchInterval:2000})
  const respond = useMutation({mutationFn: ({id,response}:{id:string;response:'ACCEPTED'|'REJECTED'}) =>
    call(api.POST('/api/offers/{offer_id}/respond/', {params:{path:{offer_id:id}},body:{response}})),
    onSettled:async () => {await client.invalidateQueries({queryKey:['offers']});await refetch(client,'assignments','requests','me')},
    onSuccess: (data) => { if (data && 'assignment_id' in data) void navigate('/driver/trip') },
  })
  return <DriverPage title="추천 콜">
    {!me.data?.accepting_calls ? <p>콜 받기가 꺼져 있습니다.</p> : query.isError ? <p role="alert">추천 콜을 확인하지 못했습니다.</p> :
      query.isPending ? <p>추천 콜 확인 중</p> : query.data.length === 0 ? <p>현재 응답 가능한 추천 콜이 없습니다.</p> :
      query.data.map(offer => <article key={offer.offer_id} className="grid gap-2 rounded-xl bg-white p-4">
        <b>{offer.origin_hub_id} → {offer.destination_hub_id}</b>
        <p>{offer.weight_kg}kg · {offer.offered_krw.toLocaleString()}원</p>
        <p>상차 {clock(offer.pickup_at)} · 예상 하차 {clock(offer.expected_unload_at)}</p>
        <p>응답 기한 {clock(offer.expires_at)}</p>
        <div className="flex gap-2">
          <Button variant="outline" disabled={respond.isPending} onClick={()=>respond.mutate({id:offer.offer_id,response:'REJECTED'})}>거절</Button>
          <Button disabled={respond.isPending} onClick={()=>{if(window.confirm('이 추천 콜을 수락할까요?')) respond.mutate({id:offer.offer_id,response:'ACCEPTED'})}}>수락</Button>
        </div>
      </article>)}
    {respond.isError && <p role="alert">{respond.error.message}</p>}
  </DriverPage>
}
