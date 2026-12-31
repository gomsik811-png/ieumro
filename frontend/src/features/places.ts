import { useQuery } from '@tanstack/react-query'
import { useEffect, useRef, useState } from 'react'
import { api } from '@/shared/api/client'
import { call } from '@/shared/api/error'
import type { PlacesInput, RoutePreview } from '@/shared/api/types'
import { newId } from '@/shared/state/format'
import { geocode } from '@/shared/ui/kakaoMap'

/** 도로명주소에서 고른 주소와 카카오에서 구한 좌표 */
export type Place = { address: string; lat: string; lon: string }

const popupKey = () => import.meta.env.VITE_JUSO_POPUP_KEY as string | undefined
/** 키가 없는 서버에서는 거점만 고를 수 있다. */
export const canFindAddress = () => Boolean(popupKey() && import.meta.env.VITE_KAKAO_MAP_KEY)

/** A59 입력한 두 곳의 도로 거리와 연결할 거점. 주소를 하나라도 입력했을 때만 묻는다. */
export const useRoutePreview = (input: PlacesInput | null) =>
  useQuery({
    queryKey: ['route-preview', input],
    queryFn: () => call<RoutePreview>(api.POST('/api/routes/preview/', { body: input! })),
    enabled: input !== null,
    staleTime: 5 * 60_000,
  })

/**
 * 도로명주소 팝업을 열고, 고른 주소의 좌표까지 구해 돌려준다.
 * 팝업은 고른 주소를 서버(/api/address/chosen/)로 보내고, 그 페이지가 이 화면에 알린다.
 */
export function useAddressPopup(onFound: (place: Place) => void) {
  const [state, setState] = useState<{ busy: boolean; error?: string }>({ busy: false })
  const ticket = useRef('')
  const found = useRef(onFound)
  useEffect(() => { found.current = onFound })

  useEffect(() => {
    const channel = new BroadcastChannel('ieumro-address')
    channel.onmessage = ({ data }: MessageEvent<{ ticket: string; address: string; detail: string }>) => {
      if (!ticket.current || data.ticket !== ticket.current || !data.address) return
      const mine = ticket.current
      setState({ busy: true })
      geocode(data.address).then(
        (spot) => {
          if (ticket.current !== mine) return
          if (!spot) return setState({ busy: false, error: '이 주소의 위치를 찾지 못했습니다. 가까운 다른 주소를 골라 주세요.' })
          setState({ busy: false })
          found.current({ address: [data.address, data.detail].filter(Boolean).join(', '), ...spot })
        },
        (error: Error) => { if (ticket.current === mine) setState({ busy: false, error: error.message }) },
      )
    }
    return () => { ticket.current = ''; channel.close() }
  }, [])

  function open() {
    ticket.current = newId()
    setState({ busy: false })
    const name = 'ieumro-juso'
    if (!window.open('', name, 'width=570,height=520,scrollbars=yes,resizable=yes'))
      return setState({ busy: false, error: '주소 검색 창이 막혔습니다. 브라우저에서 팝업을 허용해 주세요.' })
    const form = document.createElement('form')
    form.method = 'post'
    form.action = 'https://business.juso.go.kr/addrlink/addrLinkUrl.do'
    form.target = name
    const values = { confmKey: popupKey()!, returnUrl: `${location.origin}/api/address/chosen/?ticket=${ticket.current}`, resultType: '4' }
    for (const [key, value] of Object.entries(values)) {
      const input = document.createElement('input')
      Object.assign(input, { type: 'hidden', name: key, value })
      form.append(input)
    }
    document.body.append(form)
    form.submit()
    form.remove()
  }
  return { ...state, open }
}
