import { sentenceLines } from '@/shared/ui/sentenceLines'
import { useSyncExternalStore } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useNavigate } from 'react-router'
import { toast } from 'sonner'
import { api } from '@/shared/api/client'
import { call } from '@/shared/api/error'
import { session } from '@/shared/api/session'
import type { Tokens } from '@/shared/api/session'
import type { Me, Signup, UsernameCheck } from '@/shared/api/types'
import { keys, refetch } from './keys'

export const useLoggedIn = () => useSyncExternalStore(session.subscribe, () => session.get() !== null)

export function useMe() {
  const loggedIn = useLoggedIn()
  return useQuery({ queryKey: keys.me, queryFn: () => call<Me>(api.GET('/api/me/')), enabled: loggedIn })
}

export function useLogin() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (input: { username: string; password: string }) =>
      // 서버 형식에는 응답 값인 access와 refresh도 함께 적혀 있어, 보낼 값만 고른다.
      call<Tokens>(api.POST('/api/auth/login/', { body: input as never })),
    onSuccess: (tokens) => {
      client.clear()
      session.set(tokens)
    },
  })
}

/**
 * 아이디 중복 확인. 확인한 뒤에도 다른 사람이 먼저 가입할 수 있어 서버가 가입 때 다시 검사한다.
 * 쓸 수 없는 아이디도 200(available: false)으로 오고, 형식 오류는 400, 너무 자주 부르면 429다.
 */
export const useUsernameCheck = () =>
  useMutation({
    mutationFn: (username: string) =>
      call<UsernameCheck>(api.GET('/api/auth/username-check/', { params: { query: { username } } })),
  })

/** 가입 응답에는 토큰이 없다. 성공하면 로그인 화면으로 보낸다. */
export const useSignup = () =>
  useMutation({ mutationFn: (input: Signup) => call<Me>(api.POST('/api/auth/signup/', { body: input })) })

export function useLogout() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: async () => {
      const refresh = session.get()?.refresh
      if (refresh) await call(api.POST('/api/auth/logout/', { body: { refresh } }))
    },
    // 서버가 실패해도 이 기기에서는 로그아웃한다.
    onSettled: () => {
      session.set(null)
      client.clear()
    },
  })
}

/** 이름과 연락처 수정. 바꾼 값만 보내며, 연락처는 null이면 지운다. */
export function useUpdateProfile() {
  const client = useQueryClient()
  const navigate = useNavigate()
  return useMutation({
    mutationFn: (body: { display_name?: string; contact_phone?: string | null }) =>
      call<Me>(api.PATCH('/api/driver/me/', { body })),
    onSuccess: async (me) => {
      client.setQueryData(keys.me, me)
      toast.success('기본 정보를 수정했습니다.')
      await navigate('/driver/me')
    },
  })
}

export function useToggleCalling() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (accepting_calls: boolean) => call<Me>(api.PATCH('/api/driver/me/', { body: { accepting_calls } })),
    onSuccess: (me) => client.setQueryData(keys.me, me),
    onError: (error) => toast.error(sentenceLines(error.message)),
    onSettled: () => refetch(client, 'calls'),
  })
}
