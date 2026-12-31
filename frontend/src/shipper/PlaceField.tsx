import { canFindAddress, useAddressPopup, type Place } from '@/features/places'
import type { Hub } from '@/shared/api/types'
import { Button } from '@/shared/ui/base/button'
import { Field } from '@/shared/ui/Field'
import { HubSelect } from '@/shared/ui/HubSelect'

/** 상차지나 하차지 하나. 거점을 고르거나 도로명주소를 찾아 넣는다. */
export function PlaceField({ label, hubs, except, hub, place, onHub, onPlace, error }: {
  label: string
  hubs: Hub[]
  /** 반대쪽에서 고른 거점 */
  except: string
  hub: string
  place: Place | null
  onHub: (hub: string) => void
  onPlace: (place: Place | null) => void
  error?: string
}) {
  const popup = useAddressPopup(onPlace)
  const problem = popup.error ?? error
  if (!place)
    return (
      <Field label={label} error={problem} action={canFindAddress() && (
        <Button variant="outline" size="sm" className="min-h-12" disabled={popup.busy} aria-label={`${label} 주소 찾기`} onClick={popup.open}>
          {popup.busy ? '확인 중' : '주소 찾기'}
        </Button>
      )}>
        <HubSelect hubs={hubs} except={except} value={hub} onChange={(event) => onHub(event.target.value)} />
      </Field>
    )
  return (
    <div role="group" aria-label={label} className="grid content-start gap-1.5">
      <span className="text-[15px] font-semibold">{label}</span>
      <p className="rounded-[10px] border-[1.5px] border-road-line bg-road/40 px-3 py-2.5 text-[15px]">{place.address}</p>
      <div className="flex flex-wrap gap-2">
        <Button variant="outline" size="sm" disabled={popup.busy} onClick={popup.open}>{popup.busy ? '확인 중' : '다시 찾기'}</Button>
        <Button variant="outline" size="sm" onClick={() => onPlace(null)}>거점에서 고르기</Button>
      </div>
      {problem && <span role="alert" className="text-sm font-medium text-brake">{problem}</span>}
    </div>
  )
}
