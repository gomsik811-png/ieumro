import { useEffect, useRef, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '@/shared/api/client'
import { ApiError, call } from '@/shared/api/error'
import type { Assignment, LocationInput, Tracking } from '@/shared/api/types'
import { length, locate, pointAt, type Point } from '@/shared/state/route'
import { keys, refetch } from './keys'

const at = (assignmentId: string) => ({ params: { path: { assignment_id: assignmentId } } })
const load = (id: string) => call<Tracking>(api.GET('/api/assignments/{assignment_id}/location/', at(id)))
const send = (id: string, body: LocationInput) =>
  call<Tracking>(api.POST('/api/assignments/{assignment_id}/location/', { ...at(id), body }))

/** A43 운송 지도. 화주와 기사가 같은 값을 본다. */
export const useTracking = (assignmentId: string) =>
  useQuery({ queryKey: keys.location(assignmentId), queryFn: () => load(assignmentId), refetchInterval: 3_000 })

const GPS_EVERY = 5_000
const DEMO_EVERY = 2_000
/** 시연 주행이 상차지에서 하차지까지 가는 시간. 실제 주행 시간이 아니다. */
const DEMO_LASTS = 180_000
/** 새로 고쳐도 실제 GPS로 돌아가지 않게 탭마다 기억한다. */
const DEMO_KEY = 'ieumro.demoDrive'
export const DEMO_DRIVE = import.meta.env.VITE_DEMO_DRIVE === '1'

const position = () =>
  new Promise<GeolocationPosition>((resolve, reject) =>
    navigator.geolocation.getCurrentPosition(resolve, reject, { enableHighAccuracy: true, timeout: 10_000, maximumAge: 5_000 }),
  )

/** 상차 완료를 누른 곳. 권한이 없거나 오래 걸리면 null이다. 위치 때문에 상차를 막지 않는다. */
export async function loadingPlace() {
  if (!('geolocation' in navigator)) return null
  // 권한 창에 답하지 않으면 브라우저의 제한 시간이 흐르지 않아 따로 끊는다.
  const late = new Promise<null>((resolve) => setTimeout(() => resolve(null), 12_000))
  const found = await Promise.race([position().catch(() => null), late])
  return found && { lat: found.coords.latitude, lon: found.coords.longitude }
}

const gpsMessage = (error: unknown) =>
  (error as Partial<GeolocationPositionError>).code === 1
    ? '위치 권한이 꺼져 있습니다. 브라우저나 휴대폰 설정에서 위치를 허용해 주세요.'
    : '현재 위치를 찾지 못했습니다. 다시 찾고 있습니다.'

/** 지금 경로의 어디쯤인지에서 이어서 달린다. 화면을 새로 열어도 처음으로 돌아가지 않는다. */
async function demoDriver(id: string) {
  const { path, position: last } = await load(id)
  const road = path as Point[]
  if (road.length < 2) throw new Error('이 구간은 도로 경로가 없어 시연 주행을 할 수 없습니다.')
  const total = length(road)
  const from = last?.simulated ? locate(road, [last.lat, last.lon]).done : 0
  const began = Date.now()
  // 다른 탭을 보는 동안 타이머가 느려져도 지난 시간만큼 나아간다.
  return () => pointAt(road, from + (total * (Date.now() - began)) / DEMO_LASTS)
}

export type DriveTracker = { problem: string | null; demo: boolean; setDemo: (on: boolean) => void }

/** A44 운송 중인 화물의 위치를 보낸다. 기사 화면 어디에 있어도 보내도록 DriverLayout에서 한 번만 쓴다. 동의하지 않았으면 위치를 묻지도 않는다. */
export function useDriveTracker(assignments: Assignment[] | undefined, agreed: boolean): DriveTracker {
  const client = useQueryClient()
  const [demo, setMode] = useState(() => DEMO_DRIVE && sessionStorage.getItem(DEMO_KEY) !== null)
  const [problem, setProblem] = useState<string | null>(null)
  const drivers = useRef(new Map<string, () => Point>())
  const moving = (assignments ?? []).filter((item) => item.status === 'IN_TRANSIT').map((item) => item.assignment_id).join()

  useEffect(() => {
    if (!moving || !(demo || agreed)) return
    const ids = moving.split(',')
    const cars = drivers.current
    cars.clear()
    let stopped = false
    let timer: ReturnType<typeof setTimeout>

    async function here(id: string): Promise<LocationInput> {
      if (demo) {
        if (!cars.has(id)) cars.set(id, await demoDriver(id))
        const [lat, lon] = cars.get(id)!()
        return { lat, lon, simulated: true }
      }
      if (!('geolocation' in navigator)) throw new Error('이 기기에서는 위치를 쓸 수 없습니다.')
      const { coords } = await position().catch((error: unknown) => { throw new Error(gpsMessage(error)) })
      return { lat: coords.latitude, lon: coords.longitude, simulated: false }
    }

    async function tick() {
      try {
        for (const id of ids) {
          const body = await here(id)
          if (stopped) return
          client.setQueryData(keys.location(id), await send(id, body))
        }
        if (!stopped) setProblem(null)
      } catch (error) {
        if (stopped) return
        // 다른 기기에서 이미 하차를 마쳤으면 배차를 다시 조회해 멈춘다.
        if (error instanceof ApiError && error.code === 'NOT_IN_TRANSIT') void refetch(client, 'assignments')
        // 다른 기기에서 동의를 거뒀다.
        if (error instanceof ApiError && error.code === 'LOCATION_CONSENT_REQUIRED') void client.invalidateQueries({ queryKey: keys.locationConsent })
        setProblem((error as Error).message)
      }
      if (!stopped) timer = setTimeout(() => void tick(), demo ? DEMO_EVERY : GPS_EVERY)
    }
    void tick()
    return () => {
      stopped = true
      clearTimeout(timer)
    }
  }, [moving, demo, agreed, client])

  const setDemo = (on: boolean) => {
    if (on) sessionStorage.setItem(DEMO_KEY, '1')
    else sessionStorage.removeItem(DEMO_KEY)
    setProblem(null)
    setMode(on)
  }
  return { problem: moving && (demo || agreed) ? problem : null, demo, setDemo }
}
