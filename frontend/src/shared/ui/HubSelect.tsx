import type { ComponentProps } from 'react'
import type { Hub } from '@/shared/api/types'
import { NativeSelect } from './base/input'

/** 거점 고르기. 반대쪽에서 이미 고른 거점(except)은 고를 수 없다. */
export function HubSelect({ hubs, except, ...props }: { hubs: Hub[]; except: string } & ComponentProps<'select'>) {
  return (
    <NativeSelect required {...props}>
      <option value="">선택하세요</option>
      {hubs.map((hub) => (
        <option key={hub.hub_id} value={hub.hub_id} disabled={hub.hub_id === except}>
          {hub.area}, {hub.name}
        </option>
      ))}
    </NativeSelect>
  )
}
