import { setupWorker } from 'msw/browser'
import { resetDb } from './db'
import { handlers } from './handlers'

export async function startMock() {
  // 주소에 ?reset을 붙이면 처음 상태로 되돌린다.
  if (new URLSearchParams(location.search).has('reset')) resetDb()
  await setupWorker(...handlers).start({ onUnhandledFrame: 'bypass', quiet: true })
}
