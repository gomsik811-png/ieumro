import { sentenceLines } from '@/shared/ui/sentenceLines'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useNavigate } from 'react-router'
import { toast } from 'sonner'
import { api } from '@/shared/api/client'
import { call, isNoReply } from '@/shared/api/error'
import type { CargoCategory, Hub, RequestCreate, ShipperRequest } from '@/shared/api/types'
import { keys, refetch } from './keys'

export const useHubs = () =>
  useQuery({ queryKey: keys.hubs, queryFn: () => call<Hub[]>(api.GET('/api/hubs/')), staleTime: Infinity })

/** A34 화물 종류 목록. 화면 순서대로 오고 group_name으로 묶어 보여 준다. */
export const useCargoCategories = () =>
  useQuery({
    queryKey: keys.cargoCategories,
    queryFn: () => call<CargoCategory[]>(api.GET('/api/cargo-categories/')),
    staleTime: Infinity,
  })

export const useRequests = () =>
  useQuery({
    queryKey: keys.requests,
    queryFn: () => call<ShipperRequest[]>(api.GET('/api/requests/')),
    refetchInterval: 10_000,
  })

export const useRequest = (id: string) =>
  useQuery({
    queryKey: keys.request(id),
    queryFn: () => call<ShipperRequest>(api.GET('/api/requests/{request_id}/', { params: { path: { request_id: id } } })),
    refetchInterval: 5_000,
  })

/** 등록한 요청으로 이동한다. 응답이 없으면 같은 submission_id로 다시 보내도 한 건만 등록된다. */
export function useCreateRequest() {
  const client = useQueryClient()
  const navigate = useNavigate()
  return useMutation({
    mutationFn: (body: RequestCreate) => call<ShipperRequest>(api.POST('/api/requests/', { body })),
    retry: (count, error) => isNoReply(error) && count < 2,
    onSuccess: async (created) => {
      await refetch(client, 'requests')
      await navigate(`/shipper/requests/${created.request_id}`)
    },
  })
}

export function useCancelRequest() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (id: string) =>
      call<ShipperRequest>(api.POST('/api/requests/{request_id}/cancel/', { params: { path: { request_id: id } } })),
    // 누르는 사이 기사가 수락했으면 서버 문구를 보여 준다. 화면은 다시 조회한 상태로 바뀐다.
    onError: (error) => toast.error(sentenceLines(error.message)),
    onSettled: () => refetch(client, 'requests'),
  })
}

/** A60 기사 기다리기. 켜 두면 화면을 닫아도 서버가 새 기사를 찾아 추천 콜을 보낸다. */
export function useWaitForDriver(id: string) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (waiting: boolean) =>
      call<ShipperRequest>(api.PUT('/api/requests/{request_id}/waiting/', { params: { path: { request_id: id } }, body: { waiting } })),
    onError: (error) => toast.error(error.message),
    onSettled: () => refetch(client, 'requests'),
  })
}
