import { cleanup, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { HUBS } from '@/mocks/db'
import { TripMap } from './TripMap'

afterEach(() => { cleanup(); vi.unstubAllEnvs(); delete window.kakao; document.head.replaceChildren() })
const map = (truck: [number, number] | null) => <TripMap origin={HUBS[0]!} destination={HUBS[1]!} path={[[37.19, 127.32], [37.15, 126.9]]} truck={truck} />

it('키가 없으면 지도 대신 안내를 보여 준다', async () => {
  render(map(null))
  expect(await screen.findByText(/지도를 불러오지 못했습니다/)).toBeTruthy()
})

it('지도를 한 번만 만들고 차만 옮긴다', async () => {
  vi.stubEnv('VITE_KAKAO_MAP_KEY', 'test')
  const made = { maps: 0, labels: [] as string[], moved: vi.fn() }
  class LatLng {
    lat: number
    lon: number
    constructor(lat: number, lon: number) { this.lat = lat; this.lon = lon }
  }
  class Overlay {
    constructor({ content }: { content: HTMLElement }) { made.labels.push(content.textContent!) }
    setMap() {} setContent() {}
    setPosition = made.moved
  }
  class Bounds { extend() {} contain() { return true } }
  class FakeMap { constructor() { made.maps += 1 } setBounds() {} getBounds() { return new Bounds() } panTo() {} relayout() {} addControl() {} }
  class Line { setMap() {} }
  const maps = { load: (ready: () => void) => ready(), LatLng, LatLngBounds: Bounds, Map: FakeMap, Polyline: Line, CustomOverlay: Overlay, ZoomControl: class {}, ControlPosition: { RIGHT: 0 } }
  const view = render(map([37.19, 127.32]))
  const script = await waitFor(() => document.head.querySelector('script')!)
  expect(script.src).toContain('dapi.kakao.com')
  window.kakao = { maps } as unknown as Window['kakao']
  script.dispatchEvent(new Event('load'))
  await waitFor(() => expect(made.labels).toEqual(['상차 용인', '하차 화성', '🚚 현재 위치']))
  view.rerender(map([37.17, 127.1]))
  await waitFor(() => expect(made.moved).toHaveBeenCalledTimes(1))
  expect(made.moved.mock.calls[0]![0]).toMatchObject({ lat: 37.17, lon: 127.1 })
  expect(made.maps).toBe(1)
})
