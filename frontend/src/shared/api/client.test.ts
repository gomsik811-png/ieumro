import { http, HttpResponse } from 'msw/http'
import { setupServer } from 'msw/node'
import { afterAll, afterEach, beforeAll, beforeEach, expect, it, vi } from 'vitest'
import { serverNow } from './clock'
import { api } from './client'
import { connection } from './connection'
import { ApiError, call, isNoReply } from './error'
import { session } from './session'

const server = setupServer()
beforeAll(() => server.listen())
beforeEach(() => session.set({ access: 'old', refresh: 'r1' }))
afterEach(() => server.resetHandlers())
afterAll(() => server.close())

const access = (request: Request) => request.headers.get('Authorization')?.replace('Bearer ', '')
const expired = () => HttpResponse.json({ code: 'TOKEN_NOT_VALID', message: '만료' }, { status: 401 })
const failure = (request: Promise<unknown>) => request.then(() => null, (error: unknown) => error as ApiError)

it('조회 3건이 동시에 401을 받아도 갱신은 한 번이고 모두 성공한다', async () => {
  const refresh = vi.fn()
  const me = ({ request }: { request: Request }) => (access(request) === 'new' ? HttpResponse.json({ ok: true }) : expired())
  server.use(
    http.get('*/api/me/', me),
    http.get('*/api/calls/', me),
    http.get('*/api/assignments/', me),
    http.post('*/api/auth/refresh/', async ({ request }) => {
      refresh(await request.json())
      await new Promise((resolve) => setTimeout(resolve, 20))
      return HttpResponse.json({ access: 'new', refresh: 'r2' })
    }),
  )
  await Promise.all([call(api.GET('/api/me/')), call(api.GET('/api/calls/')), call(api.GET('/api/assignments/'))])
  expect(refresh).toHaveBeenCalledExactlyOnceWith({ refresh: 'r1' })
  expect(session.get()).toEqual({ access: 'new', refresh: 'r2' })
})

it('갱신한 뒤 원래 보낸 내용을 그대로 다시 보낸다', async () => {
  const seen: unknown[] = []
  server.use(
    http.patch('*/api/driver/me/', async ({ request }) => {
      seen.push(await request.json())
      return access(request) === 'new' ? HttpResponse.json({}) : expired()
    }),
    http.post('*/api/auth/refresh/', () => HttpResponse.json({ access: 'new', refresh: 'r2' })),
  )
  await call(api.PATCH('/api/driver/me/', { body: { accepting_calls: false } }))
  expect(seen).toEqual([{ accepting_calls: false }, { accepting_calls: false }])
})

it('갱신이 거절되면 로그아웃하고, 서버 장애면 로그인을 유지한다', async () => {
  server.use(http.get('*/api/me/', expired), http.post('*/api/auth/refresh/', () => new HttpResponse(null, { status: 500 })))
  await failure(call(api.GET('/api/me/')))
  expect(session.get()).not.toBeNull()
  server.use(http.post('*/api/auth/refresh/', expired))
  await failure(call(api.GET('/api/me/')))
  expect(session.get()).toBeNull()
})

it('비밀번호가 틀린 401에는 토큰을 갱신하지 않는다', async () => {
  const refresh = vi.fn(expired)
  server.use(
    http.post('*/api/auth/login/', () => HttpResponse.json({ code: 'NO_ACTIVE_ACCOUNT', message: '아이디나 비밀번호가 맞지 않습니다.' }, { status: 401 })),
    http.post('*/api/auth/refresh/', refresh),
  )
  const error = await failure(call(api.POST('/api/auth/login/', { body: { username: 'd3', password: 'x' } as never })))
  expect(error).toMatchObject({ status: 401, code: 'NO_ACTIVE_ACCOUNT', message: '아이디나 비밀번호가 맞지 않습니다.' })
  expect(refresh).not.toHaveBeenCalled()
})

it('거절, 응답 없음, 서버 오류를 구분한다', async () => {
  const accept = () => failure(call(api.POST('/api/calls/{request_id}/accept/', { params: { path: { request_id: '1041' } } })))
  const reasons = [{ code: 'CAPACITY', message: '적재 한도를 넘습니다.' }]
  server.use(http.post('*/api/calls/:id/accept/', () => HttpResponse.json({ code: 'NOT_ELIGIBLE', message: '조건', reasons }, { status: 422 })))
  const rejected = await accept()
  expect(rejected).toMatchObject({ status: 422, code: 'NOT_ELIGIBLE', reasons })
  expect(isNoReply(rejected)).toBe(false)

  server.use(http.post('*/api/calls/:id/accept/', () => HttpResponse.error()))
  expect(isNoReply(await accept())).toBe(true)
  expect(connection.get().online).toBe(false)

  server.use(http.post('*/api/calls/:id/accept/', () => new HttpResponse('<html>', { status: 500 })))
  const broken = await accept()
  expect(broken).toMatchObject({ code: 'SERVER_ERROR' })
  expect(isNoReply(broken)).toBe(false)
  expect(connection.get().online).toBe(true)
})

it('기기 시계가 5분 빨라도 서버 시각을 쓴다', async () => {
  const real = new Date(Date.now() - 300_000)
  server.use(http.get('*/api/me/', () => HttpResponse.json({}, { headers: { Date: real.toUTCString() } })))
  await call(api.GET('/api/me/'))
  expect(Math.abs(serverNow().getTime() - real.getTime())).toBeLessThan(2000)
})

it.each(['ROUTE_UNAVAILABLE', 'LOOKUP_UNAVAILABLE', 'PAYMENT_UNAVAILABLE'])(
  '명시적인 Django 503 %s은 연결 끊김이나 결과 불명으로 처리하지 않는다',
  async (code) => {
    connection.report(false)
    server.use(http.get('*/api/me/', () => HttpResponse.json({ code, message: '업무를 처리하지 못했습니다.' }, { status: 503 })))
    const error = await failure(call(api.GET('/api/me/')))
    expect(error).toMatchObject({ status: 503, code, message: '업무를 처리하지 못했습니다.' })
    expect(isNoReply(error)).toBe(false)
    expect(connection.get().online).toBe(true)
  },
)

it.each([502, 503, 504])('프록시 %s 및 불완전한 JSON은 결과 불명 상태를 유지한다', async (status) => {
  for (const body of [
    () => new HttpResponse(null, { status }),
    () => new HttpResponse('<html>gateway error</html>', { status }),
    () => HttpResponse.json({ code: 'UNKNOWN_UNAVAILABLE', message: 'gateway' }, { status }),
    () => HttpResponse.json({ code: 'ROUTE_UNAVAILABLE', message: null }, { status }),
  ]) {
    connection.report(true)
    server.use(http.get('*/api/me/', body))
    expect(isNoReply(await failure(call(api.GET('/api/me/'))))).toBe(true)
    expect(connection.get().online).toBe(false)
  }
})
