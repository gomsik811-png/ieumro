import { useEffect, useRef } from 'react'
import L from 'leaflet'
import 'leaflet/dist/leaflet.css'
import type { Hub } from '@/shared/api/types'
import type { Point } from '@/shared/state/route'

type Place = Pick<Hub, 'area' | 'lat' | 'lon'>

const point = (hub: Place): Point | null => (hub.lat && hub.lon ? [Number(hub.lat), Number(hub.lon)] : null)

// Leaflet이 지도 안의 글꼴을 바꾸므로 이름표에 화면 글꼴을 다시 지정한다.
function label(text: string, className: string) {
  const box = document.createElement('span')
  box.textContent = text
  box.className = `absolute -translate-x-1/2 -translate-y-1/2 rounded-md border-2 border-white px-2 py-0.5 font-sans text-[13px] font-bold whitespace-nowrap shadow ${className}`
  return L.divIcon({ html: box, className: '', iconSize: [0, 0] })
}

/**
 * 상차지, 하차지, 도로 경로, 기사의 현재 위치. 지도 라이브러리는 이 파일에서만 쓴다.
 * 배경 지도를 받지 못해도 경로와 위치는 그대로 그린다.
 */
export function TripMap({ origin, destination, path, truck, live = true }: {
  origin: Place
  destination: Place
  path: Point[]
  truck: Point | null
  live?: boolean
}) {
  const box = useRef<HTMLDivElement>(null)
  const map = useRef<L.Map>(null)
  const car = useRef<L.Marker>(null)
  // 조회할 때마다 새 배열이 오므로 내용이 바뀔 때만 다시 그린다.
  const drawing = JSON.stringify([point(origin), point(destination), origin.area, destination.area, path])
  const [lat, lon] = truck ?? []

  useEffect(() => {
    const created = L.map(box.current!, { scrollWheelZoom: false })
    map.current = created
    L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png', {
      maxZoom: 18,
      attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>',
    }).addTo(created)
    const [from, to, fromName, toName, road] = JSON.parse(drawing) as [Point | null, Point | null, string, string, Point[]]
    if (road.length > 1) L.polyline(road, { color: '#17589c', weight: 6, opacity: 0.75 }).addTo(created)
    if (from) L.marker(from, { icon: label(`상차 ${fromName}`, 'bg-ink text-white'), interactive: false }).addTo(created)
    if (to) L.marker(to, { icon: label(`하차 ${toName}`, 'bg-sign text-white'), interactive: false }).addTo(created)
    const all = [...road, ...[from, to].filter((item) => item !== null)]
    if (all.length > 0) created.fitBounds(L.latLngBounds(all), { padding: [36, 36], maxZoom: 14 })
    else created.setView([36.4, 127.8], 7)
    // 칸의 크기가 바뀌면 지도도 다시 맞춘다.
    const resize = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(() => created.invalidateSize())
    resize?.observe(box.current!)
    return () => {
      resize?.disconnect()
      car.current = null
      map.current = null
      created.remove()
    }
  }, [drawing])

  useEffect(() => {
    if (!map.current) return
    if (lat === undefined || lon === undefined) {
      car.current?.remove()
      car.current = null
      return
    }
    const icon = label('🚚 현재 위치', live ? 'bg-plate text-ink' : 'bg-asphalt text-white')
    if (car.current) car.current.setLatLng([lat, lon]).setIcon(icon)
    else car.current = L.marker([lat, lon], { icon, interactive: false, zIndexOffset: 1000 }).addTo(map.current)
    // 확대해서 보다가 차가 화면 밖으로 나가면 따라간다.
    if (!map.current.getBounds().contains([lat, lon])) map.current.panTo([lat, lon])
  }, [drawing, lat, lon, live])

  return <div ref={box} role="region" aria-label="운송 지도" className="isolate h-64 w-full overflow-hidden rounded-lg bg-road lg:h-96" />
}
