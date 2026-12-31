import { sentenceLines } from '@/shared/ui/sentenceLines'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useNavigate } from 'react-router'
import { useMe } from '@/features/session'
import { keys, refetch } from '@/features/keys'
import { fetchOffers, respondOffer } from '@/features/recommendation'
import { Button } from '@/shared/ui/base/button'
import { CargoFare } from '@/shared/ui/CargoFare'
import { DayBar } from '@/shared/ui/DayBar'
import { DistanceLine } from '@/shared/ui/DistanceLine'
import { RouteSign } from '@/shared/ui/RouteSign'
import { DriverPage } from './DriverLayout'

const clock = (iso: string) => new Intl.DateTimeFormat('ko-KR', {timeZone:'Asia/Seoul',month:'numeric',day:'numeric',hour:'2-digit',minute:'2-digit',hour12:false}).format(new Date(iso))
export function OfferPage() {
  const me = useMe()
  const client = useQueryClient()
  const navigate = useNavigate()
  const query = useQuery({queryKey:keys.offers,queryFn:fetchOffers,refetchInterval:2000})
  const respond = useMutation({mutationFn: ({id,response}:{id:string;response:'ACCEPTED'|'REJECTED'}) =>
    respondOffer(id,response),
    onSettled:async () => {await client.invalidateQueries({queryKey:keys.offers});await refetch(client,'assignments','requests','me')},
    onSuccess: (data) => { if (data && 'assignment_id' in data) void navigate('/driver/trip') },
  })
  return <DriverPage title="추천 콜">
    {!me.data?.accepting_calls ? <p>콜 받기가 꺼져 있습니다.</p> : query.isError ? <p role="alert">추천 콜을 확인하지 못했습니다.</p> :
      query.isPending ? <p>추천 콜 확인 중</p> : query.data.length === 0 ? <p>현재 응답할 수 있는 추천 콜이 없습니다.</p> :
      query.data.map(offer => <article key={offer.offer_id} aria-label={`요청 ${offer.request_id}`} className="grid gap-3 rounded-2xl bg-white p-2 pb-3.5">
        <RouteSign order={offer} tone={offer.response === 'PENDING' ? 'solid' : 'muted'} />
        <div className="grid gap-3 px-2">
        <p className="text-[15px]">상차 {clock(offer.pickup_at)} · 예상 하차 {clock(offer.fit.expected_unload_at)}</p>
        {offer.response === 'PENDING' && <DayBar call={offer} />}
        <DistanceLine call={offer} className="text-[15px] text-sub" />
        <CargoFare order={offer} capacityKg={offer.fit.capacity_kg} />
        <p className="text-[15px] font-semibold">응답 기한 {clock(offer.expires_at)}</p>
        {offer.response === 'PENDING' ? <div className="flex gap-2">
          <Button variant="outline" disabled={respond.isPending} onClick={()=>respond.mutate({id:offer.offer_id,response:'REJECTED'})}>거절</Button>
          <Button disabled={respond.isPending} onClick={()=>{if(window.confirm('이 추천 콜을 수락할까요?')) respond.mutate({id:offer.offer_id,response:'ACCEPTED'})}}>수락</Button>
        </div> : <p>{offer.response === 'EXPIRED' ? '응답 기한 만료' : '마감된 추천 콜'}</p>}
        </div>
      </article>)}
    {respond.isError && <p className="whitespace-pre-line" role="alert">{sentenceLines(respond.error.message)}</p>}
  </DriverPage>
}
