import createClient from 'openapi-fetch'
import { syncClock } from './clock'
import { connection } from './connection'
import { isKnownUnavailableReply } from './error'
import type { paths } from './schema'
import { refreshOnce, session } from './session'

const TIMEOUT_MS = 10_000

async function send(request: Request) {
  const access = session.get()?.access
  if (access) request.headers.set('Authorization', `Bearer ${access}`)
  try {
    const response = await fetch(request, {
      signal: AbortSignal.any([request.signal, AbortSignal.timeout(TIMEOUT_MS)]),
    })
    // 프록시의 502~504는 전달 결과가 불명확하다. Django의 명시적 업무 오류는 답을 받은 경우다.
    const unavailable = response.status === 503
      && isKnownUnavailableReply(response.status, await response.clone().json().catch(() => null))
    connection.report(response.status < 502 || response.status > 504 || unavailable)
    syncClock(response.headers.get('Date'))
    return response
  } catch (error) {
    // 화면을 떠나면서 취소한 요청은 연결 문제가 아니다.
    if (!request.signal.aborted) connection.report(false)
    throw error
  }
}

async function authorizedFetch(request: Request) {
  const again = request.clone()
  const usedAccess = session.get()?.access
  const response = await send(request)
  // 로그인 실패도 401이므로 auth 주소는 갱신하지 않는다.
  if (response.status !== 401 || new URL(request.url).pathname.startsWith('/api/auth/')) return response
  return (await refreshOnce(usedAccess)) ? send(again) : response
}

/** 모든 API를 이 클라이언트 하나로 부른다. 주소와 형식은 서버의 /api/schema/에서 온다. */
export const api = createClient<paths>({ baseUrl: location.origin, fetch: authorizedFetch })
