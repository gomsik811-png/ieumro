/** [위도, 경도] */
export type Point = [number, number]

const RAD = Math.PI / 180

/** 두 지점의 직선거리(km) */
export function distance([lat1, lon1]: Point, [lat2, lon2]: Point) {
  const a =
    Math.sin(((lat2 - lat1) * RAD) / 2) ** 2 +
    Math.cos(lat1 * RAD) * Math.cos(lat2 * RAD) * Math.sin(((lon2 - lon1) * RAD) / 2) ** 2
  return 12_742 * Math.asin(Math.sqrt(a))
}

const between = ([lat1, lon1]: Point, [lat2, lon2]: Point, t: number): Point => [lat1 + (lat2 - lat1) * t, lon1 + (lon2 - lon1) * t]

export const length = (path: Point[]) => path.slice(1).reduce((sum, point, i) => sum + distance(path[i]!, point), 0)

/** 경로를 따라 상차지에서 km만큼 간 지점 */
export function pointAt(path: Point[], km: number): Point {
  let left = Math.max(0, km)
  for (let i = 1; i < path.length; i++) {
    const step = distance(path[i - 1]!, path[i]!)
    if (left <= step) return between(path[i - 1]!, path[i]!, step === 0 ? 0 : left / step)
    left -= step
  }
  return path.at(-1)!
}

/** 위치에서 가장 가까운 경로 위의 지점: 상차지에서 온 거리와 경로에서 벗어난 거리(km) */
export function locate(path: Point[], here: Point) {
  const scale = Math.cos(here[0] * RAD)
  let best = { done: 0, off: Infinity }
  let done = 0
  for (let i = 1; i < path.length; i++) {
    const [from, to] = [path[i - 1]!, path[i]!]
    const [x, y] = [(to[1] - from[1]) * scale, to[0] - from[0]]
    const size = x * x + y * y
    const t = size === 0 ? 0 : Math.min(1, Math.max(0, ((here[1] - from[1]) * scale * x + (here[0] - from[0]) * y) / size))
    const step = distance(from, to)
    const off = distance(here, between(from, to, t))
    if (off < best.off) best = { done: done + step * t, off }
    done += step
  }
  return best
}

/** 경로에서 5km 넘게 벗어나면 남은 거리를 알 수 없다고 본다. */
export function remainingKm(path: Point[], here: Point) {
  if (path.length < 2) return null
  const { done, off } = locate(path, here)
  return off > 5 ? null : Math.max(0, length(path) - done)
}

/** 마지막으로 받은 위치가 얼마나 지났는지. 1분이 넘으면 끊긴 것으로 본다. */
export function freshness(recordedAt: string, now: Date) {
  const seconds = Math.max(0, Math.round((now.getTime() - Date.parse(recordedAt)) / 1_000))
  if (seconds < 10) return { live: true, text: '방금' }
  if (seconds < 60) return { live: true, text: `${seconds}초 전` }
  const minutes = Math.floor(seconds / 60)
  return { live: false, text: minutes < 60 ? `${minutes}분 전` : `${Math.floor(minutes / 60)}시간 전` }
}
