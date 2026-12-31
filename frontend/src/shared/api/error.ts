import type { components } from './schema'

type Reason = components['schemas']['Reason']
type ErrorBody = components['schemas']['Error'] & { reasons?: Reason[]; fields?: Record<string, string[]> }

/** 서버가 거절했거나(status 400~599) 답을 받지 못한(status 0) 요청. */
export class ApiError extends Error {
  readonly status: number
  readonly code: string
  readonly reasons: Reason[]
  readonly fields: Record<string, string[]>

  constructor(status: number, body: ErrorBody, cause?: unknown) {
    super(body.message, { cause })
    this.status = status
    this.code = body.code
    this.reasons = body.reasons ?? []
    this.fields = body.fields ?? {}
  }
}

// 실제 Django는 외부 도로·후보 조회 또는 결제 미연결을 명시적으로 거절한다.
// 이 응답은 연결 실패가 아니다. 등록·결제 결과를 알 수 없는 프록시 오류와 구분한다.
export function isKnownUnavailableReply(status: number, body: unknown): boolean {
  return status === 503 && isErrorBody(body) && typeof body.message === 'string' &&
    ['ROUTE_UNAVAILABLE', 'LOOKUP_UNAVAILABLE', 'PAYMENT_UNAVAILABLE'].includes(body.code)
}

export const isNoReply = (error: unknown) =>
  error instanceof ApiError && (error.status === 0 ||
    (error.status >= 502 && error.status <= 504 && !isKnownUnavailableReply(error.status, error)))

const isErrorBody = (body: unknown): body is ErrorBody =>
  typeof body === 'object' && body !== null && 'code' in body && typeof body.code === 'string' &&
  'message' in body && typeof body.message === 'string'

/** 성공하면 본문을 돌려주고, 거절과 응답 없음은 ApiError로 던진다. */
export async function call<T>(request: Promise<{ data?: T; error?: unknown; response: Response }>): Promise<T> {
  let result: Awaited<typeof request>
  try {
    result = await request
  } catch (cause) {
    throw new ApiError(0, { code: 'NO_REPLY', message: '서버에 연결하지 못했습니다. 연결 상태를 확인해 주세요.' }, cause)
  }
  if (result.response.ok) return result.data as T
  throw new ApiError(
    result.response.status,
    isErrorBody(result.error)
      ? result.error
      : { code: 'SERVER_ERROR', message: '처리하지 못했습니다. 잠시 뒤 다시 시도해 주세요.' },
  )
}
