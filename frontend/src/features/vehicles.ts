import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useNavigate } from 'react-router'
import { toast } from 'sonner'
import { api } from '@/shared/api/client'
import { call } from '@/shared/api/error'
import type { MyVehicle, VehicleCodes, VehicleInput } from '@/shared/api/types'
import { keys, refetch } from './keys'

/** 적재함 형태와 톤급 목록. 거의 바뀌지 않아 한 번만 불러온다. */
export const useVehicleCodes = () =>
  useQuery({
    queryKey: keys.vehicleCodes,
    queryFn: () => call<VehicleCodes>(api.GET('/api/vehicle-codes/')),
    staleTime: Infinity,
  })

/** 내가 등록한 차량 */
export const useVehicles = () =>
  useQuery({ queryKey: keys.vehicles, queryFn: () => call<MyVehicle[]>(api.GET('/api/driver/vehicles/')) })

/** 차량 등록과 수정. id가 있으면 그 차량을 고친다. 저장하면 next 화면으로 간다. */
export function useSaveVehicle(id: string | undefined, next: string) {
  const client = useQueryClient()
  const navigate = useNavigate()
  return useMutation({
    // 서버 형식에는 응답 값인 vehicle_id도 필수로 적혀 있어, 보낼 값만 보낸다.
    mutationFn: (body: VehicleInput) =>
      call<MyVehicle>(
        id === undefined
          ? api.POST('/api/driver/vehicles/', { body: body as MyVehicle })
          : api.PATCH('/api/driver/vehicles/{vehicle_id}/', { params: { path: { vehicle_id: id } }, body }),
      ),
    onSuccess: async () => {
      // 다음 화면이 새 차량을 바로 고를 수 있도록 목록을 먼저 다시 불러온다.
      await refetch(client, 'vehicles')
      toast.success(id === undefined ? '차량을 등록했습니다.' : '차량 정보를 수정했습니다.')
      await navigate(next)
    },
    // 제원이 바뀌면 일정에 붙은 차량과 콜의 수락 가능 여부도 바뀐다.
    onSettled: () => refetch(client, 'availability', 'calls', 'offers'),
  })
}

export const codeName = (list: { code: string; name: string }[] | undefined, code: string | null) =>
  list?.find((item) => item.code === code)?.name
