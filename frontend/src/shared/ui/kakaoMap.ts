/** 카카오맵 JavaScript SDK 가운데 운송 지도에서 쓰는 부분 */
export type LatLng = { readonly latLng: unique symbol }
type Bounds = { extend(point: LatLng): void; contain(point: LatLng): boolean }
export type KakaoMap = {
  setBounds(bounds: Bounds, top?: number, right?: number, bottom?: number, left?: number): void
  getBounds(): Bounds
  panTo(point: LatLng): void
  relayout(): void
  addControl(control: object, position: unknown): void
}
type Drawn = { setMap(map: KakaoMap | null): void }
export type Overlay = Drawn & { setPosition(point: LatLng): void; setContent(content: HTMLElement): void }
export type KakaoMaps = {
  load(ready: () => void): void
  LatLng: new (lat: number, lon: number) => LatLng
  LatLngBounds: new () => Bounds
  Map: new (box: HTMLElement, options: { center: LatLng; level: number; scrollwheel?: boolean }) => KakaoMap
  Polyline: new (options: { path: LatLng[]; strokeWeight: number; strokeColor: string; strokeOpacity: number }) => Drawn
  CustomOverlay: new (options: { position: LatLng; content: HTMLElement; xAnchor: number; yAnchor: number; zIndex?: number }) => Overlay
  ZoomControl: new () => object
  ControlPosition: { RIGHT: unknown }
}

declare global {
  interface Window {
    kakao?: { maps: KakaoMaps }
  }
}

let loading: Promise<KakaoMaps> | null = null

/** SDK를 처음 쓸 때 한 번만 받는다. 실패하면 다음에 다시 시도한다. */
export function loadKakaoMaps(): Promise<KakaoMaps> {
  loading ??= new Promise<KakaoMaps>((resolve, reject) => {
    const key = import.meta.env.VITE_KAKAO_MAP_KEY as string | undefined
    if (!key) {
      reject(new Error('VITE_KAKAO_MAP_KEY가 없습니다.'))
      return
    }
    const script = document.createElement('script')
    script.src = `https://dapi.kakao.com/v2/maps/sdk.js?appkey=${encodeURIComponent(key)}&autoload=false`
    script.onload = () => {
      const maps = window.kakao?.maps
      if (maps) maps.load(() => resolve(maps))
      else reject(new Error('카카오맵을 불러오지 못했습니다.'))
    }
    // 키가 틀렸거나 접속 주소가 카카오 앱에 등록되지 않아도 여기로 온다.
    script.onerror = () => {
      script.remove()
      reject(new Error('카카오맵을 불러오지 못했습니다.'))
    }
    document.head.append(script)
  }).catch((error: unknown) => {
    loading = null
    throw error
  })
  return loading
}
