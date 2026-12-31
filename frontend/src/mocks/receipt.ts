import { http, HttpResponse } from 'msw/http'
import type { Assignment, Me, Order, Receipt, Receiver, ReceiverMessage, Role } from '@/shared/api/types'
import { addMinutes, type Db, type StoredAssignment } from './db'

/** 배차별 하차 확인 자료. 번호는 모의 서버 안에만 있고 당사자의 응답에는 넣지 않는다. */
export type StoredReceipt = Pick<Receipt, 'arrived_at' | 'exception' | 'confirmed_at' | 'confirmed_by'> & {
  sent: { code: string; sent_at: string; remaining_attempts: number } | null
  resends: number
  messages: ReceiverMessage[]
}

const VALID_MIN = 30
const ATTEMPTS = 5
const RESENDS = 5

type Context = { db: Db; me: Me; id: string; body: unknown }
type Call = { request: Request; params: Record<string, unknown> }
type Tools = {
  as: (role: Role | null, handle: (context: Context) => Response) => (call: Call) => Promise<Response>
  mine: (db: Db, me: Me) => StoredAssignment[]
  reject: (status: number, code: string, message: string, more?: object) => Response
  assignmentOf: (db: Db, item: StoredAssignment) => Assignment
}

const requestOf = (db: Db, item: StoredAssignment) => db.requests.find(({ request_id }) => request_id === item.request_id)!
const stored = (db: Db, item: StoredAssignment): StoredReceipt =>
  (db.receipts[item.assignment_id] ??= { arrived_at: null, exception: null, confirmed_at: null, confirmed_by: null, sent: null, resends: 0, messages: [] })

/** 기사에게 보내는 화물 정보에서 받는 사람을 뺀다. */
export const orderOf = ({ receiver_name: _name, receiver_phone: _phone, ...item }: Db['requests'][number]): Order => item

const statusOf = ({ sent_at, remaining_attempts }: NonNullable<StoredReceipt['sent']>) =>
  remaining_attempts <= 0 ? 'LOCKED' : Date.now() > Date.parse(addMinutes(sent_at, VALID_MIN)) ? 'EXPIRED' : 'SENT'

export function receiptOf(db: Db, item: StoredAssignment): Receipt {
  const { arrived_at, exception, confirmed_at, confirmed_by, sent } = stored(db, item)
  const { receiver_name = null, receiver_phone = null } = requestOf(db, item)
  return {
    receiver_name, receiver_phone, arrived_at, exception, confirmed_at, confirmed_by,
    code: sent && {
      status: statusOf(sent), expires_at: addMinutes(sent.sent_at, VALID_MIN),
      remaining_attempts: sent.remaining_attempts, resend_at: addMinutes(sent.sent_at, 1),
    },
  }
}

function sendCode(db: Db, item: StoredAssignment) {
  const request = requestOf(db, item)
  if (!request.receiver_name) return
  const receipt = stored(db, item)
  const code = String(crypto.getRandomValues(new Uint32Array(1))[0]! % 1_000_000).padStart(6, '0')
  const sent_at = new Date().toISOString()
  receipt.sent = { code, sent_at, remaining_attempts: ATTEMPTS }
  const cargo = `${request.origin.area} → ${request.destination.area} ${request.cargo_category} ${request.weight_kg.toLocaleString('ko-KR')}kg`
  receipt.messages.unshift({
    sent_at,
    body: `[이음로] ${cargo}이 도착했습니다.\n화물을 확인한 뒤 기사에게 인수 번호 ${code.slice(0, 3)} ${code.slice(3)}을 알려 주세요.\n문제가 있으면 번호를 알려 주지 말고 화주에게 연락해 주세요.`,
  })
}

function complete(db: Db, item: StoredAssignment, confirmed_by: 'CODE' | 'SHIPPER') {
  const confirmed_at = new Date().toISOString()
  Object.assign(stored(db, item), { confirmed_at, confirmed_by })
  requestOf(db, item).status = 'COMPLETED'
  item.completed_at = confirmed_at
}

// 모의 서버는 올린 사진을 저장하지 않고 정해 둔 그림을 돌려준다.
const BOXES = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 320 200"><rect width="320" height="200" fill="#c7d0cc"/><g fill="#8a6d3b" stroke="#5e4a28"><path d="M70 90h80v70H70zM155 90h80v70h-80zM112 25h80v65h-80z"/></g></svg>'

/** 인수 번호 API(#72의 A52~A58)와 인수증 사진(A16, A38)의 모의 구현 */
export function receiptHandlers({ as, mine, reject, assignmentOf }: Tools) {
  type Found = Context & { item: StoredAssignment; receipt: StoredReceipt }
  const on = (role: Role | null, handle: (found: Found) => Response | void) =>
    as(role, (context) => {
      const item = mine(context.db, context.me).find(({ assignment_id }) => assignment_id === context.id)
      if (!item) return reject(404, 'ASSIGNMENT_NOT_FOUND', '배차를 찾을 수 없습니다.')
      return handle({ ...context, item, receipt: stored(context.db, item) }) ?? HttpResponse.json(assignmentOf(context.db, item))
    })
  /** 도착한 뒤, 하차가 끝나기 전에만 할 수 있는 일 */
  const closed = ({ receipt }: Found) =>
    receipt.confirmed_at ? reject(409, 'ALREADY_CONFIRMED', '이미 하차를 확인했습니다.')
    : !receipt.arrived_at ? reject(409, 'NOT_ARRIVED', '하차지에 도착한 뒤에 할 수 있습니다.')
    : null
  const base = '*/api/assignments/:id'

  return [
    http.post(`${base}/arrive/`, on('DRIVER', ({ db, item, receipt }) => {
      if (receipt.arrived_at) return
      if (requestOf(db, item).status !== 'IN_TRANSIT') return reject(409, 'NOT_IN_TRANSIT', '운송 중일 때만 도착을 알릴 수 있습니다.')
      receipt.arrived_at = new Date().toISOString()
      sendCode(db, item)
    })),
    http.post(`${base}/receipt-code/send/`, on(null, (found) => {
      const { db, item, receipt } = found
      const no = closed(found)
      if (no) return no
      if (!receipt.sent) return reject(409, 'NO_RECEIVER', '받는 사람이 없어 번호를 보낼 수 없습니다.')
      if (receipt.resends >= RESENDS) return reject(429, 'RESEND_LIMIT', '번호를 더 보낼 수 없습니다.')
      if (Date.now() < Date.parse(addMinutes(receipt.sent.sent_at, 1))) return reject(429, 'RESEND_TOO_SOON', '1분 뒤에 다시 보내 주세요.')
      receipt.resends += 1
      sendCode(db, item)
    })),
    http.post(`${base}/receipt-code/verify/`, on('DRIVER', (found) => {
      const { db, item, receipt, body } = found
      if (receipt.confirmed_at) return
      const no = closed(found)
      if (no) return no
      if (!receipt.sent) return reject(409, 'NO_RECEIVER', '받는 사람이 없어 번호를 보낼 수 없습니다.')
      const status = statusOf(receipt.sent)
      if (status === 'LOCKED') return reject(409, 'CODE_LOCKED', '번호를 5번 틀려 잠겼습니다. 번호를 다시 보내 주세요.')
      if (status === 'EXPIRED') return reject(409, 'CODE_EXPIRED', '번호의 유효 시간이 지났습니다. 번호를 다시 보내 주세요.')
      if ((body as { code: string }).code !== receipt.sent.code) {
        receipt.sent.remaining_attempts -= 1
        return reject(422, 'CODE_MISMATCH', '인수 번호가 맞지 않습니다.', { remaining_attempts: receipt.sent.remaining_attempts })
      }
      complete(db, item, 'CODE')
    })),
    http.post(`${base}/proofs/`, async ({ request, params }: Call) => {
      const submission = String((await request.clone().formData()).get('submission_id') ?? Date.now())
      const headers = { Authorization: request.headers.get('Authorization') ?? '' }
      return on('DRIVER', ({ item, receipt }) => {
        if (!receipt.arrived_at) return reject(409, 'NOT_ARRIVED', '하차지에 도착한 뒤 사진을 올려 주세요.')
        const proof_id = `proof-${submission}`
        const first = item.proofs.find((proof) => proof.proof_id === proof_id)
        const proof = first ?? { proof_id, url: `/api/assignments/${item.assignment_id}/proofs/${proof_id}/`, registered_at: new Date().toISOString() }
        if (!first) item.proofs.push(proof)
        return HttpResponse.json(proof, { status: first ? 200 : 201 })
      })({ request: new Request(request.url, { method: 'POST', headers }), params })
    }),
    http.get(`${base}/proofs/:proof/`, on(null, () => new HttpResponse(BOXES, { headers: { 'Content-Type': 'image/svg+xml' } }))),
    http.post(`${base}/receipt-exception/`, on('DRIVER', (found) => {
      const no = closed(found)
      if (no) return no
      if (found.item.proofs.length === 0) return reject(409, 'PROOF_REQUIRED', '내린 화물의 사진을 먼저 올려 주세요.')
      const { reason } = found.body as { reason: string }
      found.receipt.exception = { status: 'PENDING', reason, requested_at: new Date().toISOString(), reject_reason: null }
    })),
    http.post(`${base}/receipt-exception/decide/`, on('SHIPPER', (found) => {
      const { db, item, receipt } = found
      const no = closed(found)
      if (no) return no
      if (receipt.exception?.status !== 'PENDING') return reject(409, 'NO_PENDING_EXCEPTION', '승인을 기다리는 요청이 없습니다.')
      const { status, reject_reason = null } = found.body as { status: 'APPROVED' | 'REJECTED'; reject_reason?: string }
      receipt.exception = { ...receipt.exception, status, reject_reason }
      if (status === 'APPROVED') complete(db, item, 'SHIPPER')
    })),
    http.put('*/api/requests/:id/receiver/', as('SHIPPER', ({ db, id, body }) => {
      const request = db.requests.find(({ request_id }) => request_id === id)
      if (!request) return reject(404, 'REQUEST_NOT_FOUND', '요청을 찾을 수 없습니다.')
      if (request.status === 'COMPLETED') return reject(409, 'ALREADY_CONFIRMED', '이미 하차를 확인했습니다.')
      Object.assign(request, body as Receiver)
      const item = db.assignments.find(({ request_id }) => request_id === id)
      if (item && stored(db, item).arrived_at) sendCode(db, item)
      return HttpResponse.json(body as Receiver)
    })),
    http.get('*/api/requests/:id/receiver-messages/', as('SHIPPER', ({ db, id }) => {
      const item = db.assignments.find(({ request_id }) => request_id === id)
      return HttpResponse.json(item ? stored(db, item).messages : [])
    })),
  ]
}
