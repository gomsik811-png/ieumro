import { sentenceLines } from '@/shared/ui/sentenceLines'
import { useEffect, useRef, useState } from 'react'
import type { Hub } from '@/shared/api/types'
import type { Point } from '@/shared/state/route'
import { loadKakaoMaps, type KakaoMap, type KakaoMaps, type Overlay } from './kakaoMap'

type Place = Pick<Hub, 'area' | 'lat' | 'lon'>

const point = (hub: Place): Point | null => (hub.lat && hub.lon ? [Number(hub.lat), Number(hub.lon)] : null)

function label(text: string, className: string) {
  const box = document.createElement('span')
  box.textContent = text
  box.className = `block rounded-md border-2 border-white px-2 py-0.5 text-[13px] font-bold whitespace-nowrap shadow ${className}`
  return box
}

/** 상차지, 하차지, 도로 경로, 기사의 현재 위치를 카카오맵에 그린다. 지도를 받지 못해도 남은 거리 같은 나머지 화면은 그대로 쓴다. */
export function TripMap({ origin, destination, path, truck, live = true, name = '운송 지도', failure = '지도를 불러오지 못했습니다. 위치와 남은 거리는 계속 갱신됩니다.' }: {
  origin: Place
  destination: Place
  path: Point[]
  truck: Point | null
  live?: boolean
  name?: string
  /** 지도를 받지 못했을 때의 문구 */
  failure?: string
}) {
  const box = useRef<HTMLDivElement>(null)
  const [drawn, setDrawn] = useState<{ maps: KakaoMaps; map: KakaoMap } | null>(null)
  const [failed, setFailed] = useState(false)
  const car = useRef<Overlay>(null)
  // 조회할 때마다 새 배열이 오므로 내용이 바뀔 때만 다시 그린다.
  const drawing = JSON.stringify([point(origin), point(destination), origin.area, destination.area, path])
  const [lat, lon] = truck ?? []

  useEffect(() => {
    const target = box.current!
    let gone = false
    let resize: ResizeObserver | null = null
    loadKakaoMaps().then(
      (maps) => {
        if (gone) return
        const [from, to, fromName, toName, road] = JSON.parse(drawing) as [Point | null, Point | null, string, string, Point[]]
        const at = ([y, x]: Point) => new maps.LatLng(y, x)
        const map = new maps.Map(target, { center: at([36.4, 127.8]), level: 13, scrollwheel: false })
        map.addControl(new maps.ZoomControl(), maps.ControlPosition.RIGHT)
        if (road.length > 1)
          new maps.Polyline({ path: road.map(at), strokeWeight: 6, strokeColor: '#17589c', strokeOpacity: 0.8 }).setMap(map)
        const place = (where: Point, content: HTMLElement) =>
          new maps.CustomOverlay({ position: at(where), content, xAnchor: 0.5, yAnchor: 0.5 }).setMap(map)
        if (from) place(from, label(`상차 ${fromName}`, 'bg-ink text-white'))
        if (to) place(to, label(`하차 ${toName}`, 'bg-sign text-white'))
        const all = [...road, ...[from, to].filter((item) => item !== null)]
        const bounds = new maps.LatLngBounds()
        all.forEach((item) => bounds.extend(at(item)))
        const fit = () => {
          map.relayout()
          if (all.length > 0) map.setBounds(bounds, 36, 48, 36, 48)
        }
        fit()
        // 칸의 크기가 바뀌면 지도도 다시 맞춘다.
        if (typeof ResizeObserver !== 'undefined') {
          resize = new ResizeObserver(fit)
          resize.observe(target)
        }
        setFailed(false)
        setDrawn({ maps, map })
      },
      () => {
        if (!gone) setFailed(true)
      },
    )
    return () => {
      gone = true
      resize?.disconnect()
      car.current = null
      setDrawn(null)
      target.replaceChildren()
    }
  }, [drawing])

  useEffect(() => {
    if (!drawn) return
    const { maps, map } = drawn
    if (lat === undefined || lon === undefined) {
      car.current?.setMap(null)
      car.current = null
      return
    }
    const position = new maps.LatLng(lat, lon)
    const content = label('🚚 현재 위치', live ? 'bg-plate text-ink' : 'bg-asphalt text-white')
    if (car.current) {
      car.current.setPosition(position)
      car.current.setContent(content)
    } else {
      car.current = new maps.CustomOverlay({ position, content, xAnchor: 0.5, yAnchor: 0.5, zIndex: 10 })
      car.current.setMap(map)
    }
    // 확대해서 보다가 차가 화면 밖으로 나가면 따라간다.
    if (!map.getBounds().contain(position)) map.panTo(position)
  }, [drawn, lat, lon, live])

  return (
    <div role="region" aria-label={name} className="relative isolate h-64 w-full overflow-hidden rounded-lg bg-road lg:h-96">
      <div ref={box} className="size-full" />
      {failed && <p className="absolute inset-0 grid place-items-center p-4 text-center text-[15px] text-sub whitespace-pre-line">{sentenceLines(failure)}</p>}
    </div>
  )
}
