import type { PlacesInput, RoutePreview, ShipperRequest } from '@/shared/api/types'
import { HUBS, LANES } from './db'

const RADIUS_KM = 20
const away = (lat: number, lon: number, hub: (typeof HUBS)[number]) =>
  Math.hypot((lat - Number(hub.lat)) * 111, (lon - Number(hub.lon)) * 88)

/** 서버의 city()처럼 '경기도 용인시 …'를 '용인'으로 줄인다. */
function city(address: string) {
  const [first = '', second = first] = address.split(' ')
  return /(특별자치시|특별시|광역시)$/.test(first) ? first.replace(/(특별자치시|특별시|광역시)$/, '') : second.replace(/[시군]$/, '')
}

/** A59의 모의 구현. 도로 거리 대신 직선거리에 1.3을 곱한다. */
export function routeOf(input: PlacesInput): RoutePreview {
  const end = (side: 'origin' | 'destination') => {
    const address = input[`${side}_address`]
    const chosen = HUBS.find((hub) => hub.hub_id === input[`${side}_hub_id`]) ?? null
    if (!address) return { hub: chosen, area: chosen?.area ?? '', lat: Number(chosen?.lat), lon: Number(chosen?.lon) }
    const lat = Number(input[`${side}_lat`]), lon = Number(input[`${side}_lon`])
    const [near] = HUBS.toSorted((a, b) => away(lat, lon, a) - away(lat, lon, b))
    return { hub: near && away(lat, lon, near) <= RADIUS_KM ? near : null, area: city(address), lat, lon }
  }
  const from = end('origin'), to = end('destination')
  const lane = LANES[`${from.hub?.hub_id}-${to.hub?.hub_id}`]
  const byAddress = Boolean(input.origin_address || input.destination_address)
  const byRoad = byAddress || !lane
  const route_km = byRoad ? Math.round(Math.hypot((from.lat - to.lat) * 111, (from.lon - to.lon) * 88) * 13) / 10 : lane.km
  const missing = !from.hub ? '상차지' : !to.hub ? '하차지' : null
  return {
    origin_area: from.area, destination_area: to.area, origin_hub: from.hub, destination_hub: to.hub,
    route_km, drive_min: byRoad ? Math.ceil(route_km * 0.9) : lane.drive, toll_krw: byRoad ? 5_800 : null,
    problem: missing && byAddress ? `${missing} 근처에는 아직 운행하는 기사가 없습니다. 거점에서 ${RADIUS_KM}km 안의 주소를 입력해 주세요.` : null,
  }
}

/** 주소로 등록한 요청에 입력한 주소와 거리를 넣는다. */
export function withPlaces(request: Omit<ShipperRequest, 'assignment'>, input: PlacesInput, route: RoutePreview) {
  for (const side of ['origin', 'destination'] as const) {
    const address = input[`${side}_address`]
    if (!address) continue
    const place = { ...request[side], name: address, address, area: route[`${side}_area`], lat: input[`${side}_lat`], lon: input[`${side}_lon`] }
    Object.assign(request, { [side]: place, by_address: true, [`${side}_address`]: address, route_km: route.route_km, drive_min: route.drive_min })
  }
}
