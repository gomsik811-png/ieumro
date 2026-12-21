type Connection = { online: boolean; lastReplyAt: Date | null }

let state: Connection = { online: true, lastReplyAt: null }
let lastReplyAt: Date | null = null
const listeners = new Set<() => void>()

/** 서버가 마지막 요청에 답했는지. 화면 위쪽의 연결 끊김 안내에 쓴다. */
export const connection = {
  get: () => state,
  report(online: boolean) {
    if (online) lastReplyAt = new Date()
    if (online === state.online) return
    state = { online, lastReplyAt }
    listeners.forEach((listener) => listener())
  },
  subscribe(listener: () => void) {
    listeners.add(listener)
    return () => void listeners.delete(listener)
  },
}
