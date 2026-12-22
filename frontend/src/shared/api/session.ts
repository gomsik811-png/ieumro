import type { components } from './schema'

export type Tokens = Pick<components['schemas']['TokenRefresh'], 'access' | 'refresh'>

const KEY = 'ieumro.session'
const listeners = new Set<() => void>()

/** 로그인 토큰. 탭마다 따로 보관해 한 브라우저에서 화주와 기사로 함께 로그인할 수 있다. */
export const session = {
  get(): Tokens | null {
    const saved = sessionStorage.getItem(KEY)
    return saved ? (JSON.parse(saved) as Tokens) : null
  },
  set(tokens: Tokens | null) {
    if (tokens) sessionStorage.setItem(KEY, JSON.stringify({ access: tokens.access, refresh: tokens.refresh }))
    else sessionStorage.removeItem(KEY)
    listeners.forEach((listener) => listener())
  },
  subscribe(listener: () => void) {
    listeners.add(listener)
    return () => void listeners.delete(listener)
  },
}

async function refresh(): Promise<boolean> {
  const current = session.get()
  if (!current) return false
  const response = await fetch(`${location.origin}/api/auth/refresh/`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ refresh: current.refresh }),
    signal: AbortSignal.timeout(10_000),
  })
  if (response.ok) session.set((await response.json()) as Tokens)
  // 서버가 거절했을 때만 로그아웃한다. 서버 장애로 로그인을 잃지 않게 한다.
  else if (response.status === 401) session.set(null)
  return response.ok
}

let refreshing: Promise<boolean> | null = null

/** 동시에 401을 받아도 갱신은 한 번만 한다. 다른 요청이 이미 갱신했으면 그 토큰을 쓴다. */
export function refreshOnce(usedAccess: string | undefined): Promise<boolean> {
  const current = session.get()
  if (current?.access !== usedAccess) return Promise.resolve(current !== null)
  refreshing ??= refresh().finally(() => {
    refreshing = null
  })
  return refreshing
}
