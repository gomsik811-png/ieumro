import { sentenceLines } from '@/shared/ui/sentenceLines'
import type { ReactNode } from 'react'
import type { ShipperRequest } from '@/shared/api/types'
import { dayClock, kg, vehicleType, won } from '@/shared/state/format'
import { Steps } from '@/shared/ui/Steps'
import { RouteSign } from '@/shared/ui/RouteSign'

const STEPS = [{ name: '화물 등록' }, { name: '기사 찾기' }, { name: '계약 서명' }, { name: '운송' }, { name: '정산' }]

/** 요청 한 건의 가운데와 오른쪽 열. 화면마다 제목과 내용만 바꾼다. */
export function RequestFrame({ request, step, title, children, side }: {
  request: ShipperRequest
  step: number
  title: string
  children?: ReactNode
  side?: ReactNode
}) {
  const facts = [
    ['상차', dayClock(request.pickup_at)],
    ['화물', `${vehicleType(request.required_type)} ${request.cargo_category} ${kg(request.weight_kg)}`],
    ['혼적', request.allow_consolidation ? '허용' : '허용 안 함'],
    ['운임', won(request.fare_krw)],
  ]
  return (
    <TwoColumns
      side={
        <>
          <section>
            <h2 className="mb-2 text-[17px] font-bold">진행 단계</h2>
            <Steps steps={STEPS} current={step} />
          </section>
          {side}
        </>
      }
    >
      <h1 className="text-[22px] leading-snug font-bold tracking-tight whitespace-pre-line lg:text-2xl">{sentenceLines(title)}</h1>
      <RouteSign order={request} size="l" />
      <dl className="grid grid-cols-2 rounded-xl bg-white xl:grid-cols-4">
        {facts.map(([label, value]) => (
          <div key={label} className="px-4.5 py-3">
            <dt className="text-sm text-sub">{label}</dt>
            <dd className="text-lg leading-snug font-bold tracking-tight">{value}</dd>
          </div>
        ))}
      </dl>
      {children}
    </TwoColumns>
  )
}

export function TwoColumns({ children, side }: { children: ReactNode; side: ReactNode }) {
  return (
    <div className="grid h-full xl:grid-cols-[1fr_360px]">
      <main className="ui-page-body grid content-start gap-4 p-4 lg:p-6">{children}</main>
      <aside className="grid content-start gap-6 border-road-line bg-white px-5 py-6 max-xl:border-t xl:border-l">{side}</aside>
    </div>
  )
}
