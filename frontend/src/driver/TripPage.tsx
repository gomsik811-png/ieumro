import { sentenceLines } from '@/shared/ui/sentenceLines'
import { useState } from 'react'
import { Link, useOutletContext } from 'react-router'
import { useAssignments, useChangeStatus } from '@/features/assignments'
import { useConnection } from '@/features/connection'
import { loadingPlace, type DriveTracker } from '@/features/location'
import { useLocationConsent } from '@/features/locationConsent'
import type { Assignment } from '@/shared/api/types'
import { clock, dayClock, kg, vehicleType, won } from '@/shared/state/format'
import { nextStopAt, tripLabel, tripView } from '@/shared/state/tripView'
import { Button } from '@/shared/ui/base/button'
import { FactList } from '@/shared/ui/FactList'
import { RouteSign } from '@/shared/ui/RouteSign'
import { Loading, LoadFailed, StatePanel } from '@/shared/ui/StatePanel'
import { Steps } from '@/shared/ui/Steps'
import { DriverPage } from './DriverLayout'
import { LocationConsentDialog } from './LocationConsentDialog'
import { TripAddOns } from './TripAddOns'
import { TripMapCard } from './TripMapCard'
import { UnloadAction } from './UnloadAction'

/** DR06 내 운송. 다음에 들를 곳의 화물을 크게, 나머지는 아래에 보여 준다. 콜 받기를 꺼도 그대로 보인다. */
export function TripPage() {
  const assignments = useAssignments()
  const [chosen, setChosen] = useState('')
  const active = (assignments.data ?? [])
    .filter((assignment) => assignment.status !== 'COMPLETED')
    // 함께 실은 화물은 서버가 확정한 방문 순서를 따르고, 서로 다른 운행끼리는 다음 시각이 빠른 쪽을 먼저 보여 준다.
    .toSorted((a, b) => Number(b.is_next) - Number(a.is_next) || nextStopAt(a) - nextStopAt(b))
  const done = (assignments.data ?? []).filter((assignment) => assignment.status === 'COMPLETED')
  // 다른 운행의 화물은 기사가 골라 먼저 처리할 수 있다. 그 화물을 처리하면 다시 순서대로 보여 준다.
  const ready = active.filter((assignment) => assignment.is_next)
  const current = ready.find((assignment) => `${assignment.assignment_id} ${assignment.status}` === chosen) ?? ready[0]
  const later = active.filter((assignment) => assignment !== current)

  return (
    <DriverPage title="내 운송" foot={current && <NextAction key={current.assignment_id} assignment={current} />}>
      {assignments.isPending && <Loading />}
      {assignments.isError && !assignments.data && (
        <LoadFailed message={assignments.error.message} onRetry={() => void assignments.refetch()} />
      )}
      {active.length > 0 && !current && (
        <StatePanel
          title="운송 순서를 확인할 수 없습니다"
          action={<Button onClick={() => void assignments.refetch()} disabled={assignments.isFetching}>순서 다시 확인</Button>}
        >
          운송 순서를 다시 확인해 주세요. 계속되면 담당자에게 문의해 주세요.
        </StatePanel>
      )}
      {assignments.data && active.length === 0 && (
        <StatePanel title="진행 중인 운송이 없습니다" action={<Button asChild className="w-full"><Link to="/driver/calls">콜 목록 보기</Link></Button>}>
          콜을 수락하면 여기에서 상차부터 하차까지 처리합니다.
        </StatePanel>
      )}
      {current && <CurrentTrip assignment={current} active={active} />}
      <TripList title="다음 운송" rows={later} onChoose={(row) => { setChosen(`${row.assignment_id} ${row.status}`); window.scrollTo({ top: 0 }) }} />
      <TripList title="완료된 운송" rows={done} />
    </DriverPage>
  )
}

function CurrentTrip({ assignment, active }: { assignment: Assignment; active: Assignment[] }) {
  const { request } = assignment
  const view = tripView(assignment)
  return (
    <>
      <section className="rounded-2xl bg-white px-2 pt-2 pb-3.5">
        <RouteSign order={request} />
        <p className="px-2 pt-3.5 text-[21px] leading-snug font-bold tracking-tight whitespace-pre-line" aria-live="polite">{sentenceLines(view.message)}</p>
      </section>
      {active.some((a) => a.trip_id && a.status === 'ASSIGNED' && !a.loaded_at) && (
        <TripAddOns assignments={active} />
      )}
      <TripMapCard assignment={assignment} />
      <section className="rounded-xl bg-white p-4">
        <Steps
          current={view.step}
          steps={[
            { name: '계약서 서명' },
            { name: '상차하고 출발', note: `${clock(request.pickup_at)} 상차` },
            { name: '하차 완료', note: `${clock(assignment.expected_unload_at)} 예정` },
          ]}
        />
      </section>
      <section className="rounded-xl bg-white p-4">
        <FactList
          facts={[
            { label: '요청 번호', value: request.request_id },
            { label: '화물', value: `${vehicleType(request.required_type)} ${request.cargo_category} ${kg(request.weight_kg)}` },
            { label: '계약 운임', value: won(request.fare_krw) },
          ]}
        />
        <Button asChild variant="outline" size="sm" className="mt-2 w-full">
          <Link to={`/driver/assignments/${assignment.assignment_id}/contract`}>계약서 보기</Link>
        </Button>
        {assignment.contract_status === 'SIGNED' && (
          <Button asChild variant="outline" size="sm" className="mt-2 w-full">
            <Link to={`/driver/settlement/${assignment.assignment_id}`}>추가 비용과 정산 보기</Link>
          </Button>
        )}
      </section>
    </>
  )
}

function NextAction({ assignment }: { assignment: Assignment }) {
  const change = useChangeStatus(assignment.assignment_id)
  const { online } = useConnection()
  const { demo } = useOutletContext<DriveTracker>()
  const consent = useLocationConsent()
  const [asking, setAsking] = useState(false)
  const { action } = tripView(assignment)
  if (!action) return null
  if (action.kind === 'sign')
    return <Button asChild className="w-full"><Link to={`/driver/assignments/${assignment.assignment_id}/contract`}>계약서에 서명하기</Link></Button>
  if (action.kind === 'unload') return <UnloadAction assignment={assignment} arrived={action.arrived} />

  const button = (onClick: () => void) => (
    <>
      {action.locked && <p className="mb-2 text-center text-sm text-sub">{action.locked}</p>}
      <Button className="w-full" disabled={!!action.locked || change.isPending || !online} onClick={onClick}>
        {change.isPending ? '보내는 중' : action.label}
      </Button>
    </>
  )
  // 시연 주행은 가상 위치라 상차한 곳을 보내지 않는다.
  const start = (agreed: boolean) => change.mutate({ status: action.to, here: agreed && !demo ? loadingPlace : undefined })
  return (
    <>
      {button(() => (consent.data?.agreed_at ? start(true) : setAsking(true)))}
      {asking && <LocationConsentDialog onClose={() => setAsking(false)} onAgreed={() => start(true)} onDecline={() => start(false)} />}
    </>
  )
}

function TripList({ title, rows, onChoose }: { title: string; rows: Assignment[]; onChoose?: (row: Assignment) => void }) {
  if (rows.length === 0) return null
  return (
    <>
      <h2 className="px-1 pt-2 text-[15px] font-semibold">{title} {rows.length}건</h2>
      {rows.map((row) => {
        const { assignment_id, request, status } = row
        return (
          <div key={assignment_id} role="group" aria-label={`요청 ${request.request_id}`} className="rounded-xl bg-white p-1.5">
            <Link to={status === 'COMPLETED' ? `/driver/settlement/${assignment_id}` : `/driver/assignments/${assignment_id}/contract`} className="block">
              <RouteSign order={request} size="s" tone="plain" />
              <span className="flex justify-between px-2 pt-2 pb-1 text-[15px]">
                <span>{dayClock(request.pickup_at)} 상차</span>
                <b className="text-lg">{won(request.fare_krw)}</b>
              </span>
            </Link>
            {onChoose && (
              <div className="flex items-center justify-between gap-2 px-2 pb-1.5">
                <span className="text-[15px] font-semibold text-sign-deep">{tripLabel(row)}</span>
                {row.is_next && <Button variant="outline" size="sm" aria-label={`요청 ${request.request_id} 먼저 처리`} onClick={() => onChoose(row)}>먼저 처리</Button>}
              </div>
            )}
          </div>
        )
      })}
    </>
  )
}
