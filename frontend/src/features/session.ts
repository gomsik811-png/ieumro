import { useSyncExternalStore } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import { api } from '@/shared/api/client'
import { call } from '@/shared/api/error'
import { session } from '@/shared/api/session'
import type { Tokens } from '@/shared/api/session'
import type { Me, Signup } from '@/shared/api/types'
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

export function useToggleCalling() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (accepting_calls: boolean) => call<Me>(api.PATCH('/api/driver/me/', { body: { accepting_calls } })),
    onSuccess: (me) => client.setQueryData(keys.me, me),
    onError: (error) => toast.error(error.message),
    onSettled: () => refetch(client, 'calls'),
  })
}
