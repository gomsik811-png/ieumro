import { sentenceLines } from '@/shared/ui/sentenceLines'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useNavigate } from 'react-router'
import { toast } from 'sonner'
import { api } from '@/shared/api/client'
import { call } from '@/shared/api/error'
import type { Availability, AvailabilityCreate } from '@/shared/api/types'
import { keys, refetch } from './keys'

/** 보낼 값. 일정 번호는 서버가 정하고, 차량은 내 차량 중 하나를 번호로 고른다. */
export type AvailabilityInput = Omit<Availability, 'availability_id' | 'vehicle'> & { vehicle_id: string }

/** A32 내 운행 정보. 조건 검사는 이 중 가장 잘 맞는 한 건을 쓴다. */
export const useAvailability = () =>
  useQuery({ queryKey: keys.availability, queryFn: () => call<Availability[]>(api.GET('/api/driver/availability/')) })

/** A11 운행 정보 등록. 등록하면 콜 목록의 수락 가능 여부가 바뀌므로 함께 다시 불러온다. */
export function useSaveAvailability() {
  const client = useQueryClient()
  const navigate = useNavigate()
  return useMutation({
    // 서버 형식에는 응답 값인 availability_id도 필수로 적혀 있어, 보낼 값만 보낸다.
    mutationFn: (input: AvailabilityInput) =>
      call<Availability>(api.POST('/api/driver/availability/', { body: input as AvailabilityCreate })),
    onSuccess: async () => {
      toast.success('운행 일정을 등록했습니다.')
      await navigate('/driver/me')
    },
    onSettled: () => refetch(client, 'availability', 'calls'),
  })
}

/** 일정 수정에 보낼 값. 바꾼 값만 보내며 차량은 바꿀 수 없다. */
export type AvailabilityChange = Partial<Omit<AvailabilityInput, 'vehicle_id'>>

/** 운행 정보 수정. 확정 배차와 겹치면 서버가 SCHEDULE_IN_USE로 막는다. */
export function useUpdateAvailability(id: string) {
  const client = useQueryClient()
  const navigate = useNavigate()
  return useMutation({
    mutationFn: (body: AvailabilityChange) =>
      call<Availability>(api.PATCH('/api/driver/availability/{availability_id}/', { params: { path: { availability_id: id } }, body })),
    onSuccess: async () => {
      toast.success('운행 일정을 수정했습니다.')
      await navigate('/driver/me')
    },
    onSettled: () => refetch(client, 'availability', 'calls', 'offers'),
  })
}

/** 운행 정보 삭제. 이미 지운 일정도 204로 온다. */
export function useDeleteAvailability() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (id: string) =>
      call(api.DELETE('/api/driver/availability/{availability_id}/', { params: { path: { availability_id: id } } })),
    onSuccess: () => toast.success('운행 일정을 삭제했습니다.'),
    onError: (error) => toast.error(sentenceLines(error.message)),
    onSettled: () => refetch(client, 'availability', 'calls', 'offers'),
  })
}

/** 끝나지 않은 일정은 시작이 빠른 순, 끝난 일정은 최근 순 */
export function splitSchedules(rows: Availability[], now: Date) {
  const ended = (row: Availability) => Date.parse(row.available_to) <= now.getTime()
  const by = (row: Availability) => Date.parse(row.available_from)
  return {
    upcoming: rows.filter((row) => !ended(row)).toSorted((a, b) => by(a) - by(b)),
    past: rows.filter(ended).toSorted((a, b) => by(b) - by(a)),
  }
}

const DAY = 24 * 3_600_000

/**
 * 같은 일정을 하루씩 뒤로 옮긴 입력값. 매일 같은 시간에 일하는 기사가 다시 입력하지 않게 한다.
 * 지난 일정을 복사해도 지난 날짜가 되지 않도록 근무 시작이 지금보다 늦어질 때까지 옮긴다.
 */
export function nextDay({ availability_id: _id, vehicle, ...row }: Availability, now: Date): AvailabilityInput {
  const from = Date.parse(row.available_from)
  const days = Math.max(1, Math.floor((now.getTime() - from) / DAY) + 1)
  const later = (iso: string) => new Date(Date.parse(iso) + days * DAY).toISOString()
  return { ...row, vehicle_id: vehicle.vehicle_id, available_from: later(row.available_from), available_to: later(row.available_to) }
}
