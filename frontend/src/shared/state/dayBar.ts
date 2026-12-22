import type { Call } from '@/shared/api/types'

/** 서버가 준 시각을 시간 띠의 너비(%)로 바꾼다. 시각과 여유는 다시 계산하지 않는다. */
export function dayBar(call: Pick<Call, 'fit' | 'pickup_at' | 'load_min' | 'drive_min' | 'unload_min'>) {
  const { fit } = call
  if (!fit?.depart_at) return null
  const start = Date.parse(fit.depart_at)
  const total = Math.max(Date.parse(fit.work_ends_at), Date.parse(fit.expected_unload_at)) - start
  const width = (ms: number) => (ms / total) * 100
  const minutes = (value: number) => width(value * 60_000)
  return {
    approach: width(Date.parse(call.pickup_at) - start),
    load: minutes(call.load_min),
    drive: minutes(call.drive_min),
    unload: minutes(call.unload_min),
    done: width(Date.parse(fit.expected_unload_at) - start),
    tight: fit.remaining_min < 30,
  }
}
