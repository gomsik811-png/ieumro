import type { ReactNode } from 'react'
import { NavLink, Outlet } from 'react-router'
import { useAssignments } from '@/features/assignments'
import { useConnection } from '@/features/connection'
import { useDriveTracker } from '@/features/location'
import { useLocationConsent } from '@/features/locationConsent'
import { useLogout, useMe, useToggleCalling } from '@/features/session'
import { OfflineBanner } from '@/shared/ui/OfflineBanner'

const MENU = [
  { to: '/driver/offers', name: '추천 콜' },
  { to: '/driver/calls', name: '콜 목록' },
  { to: '/driver/trip', name: '내 운송' },
  { to: '/driver/settlement', name: '정산' },
  { to: '/driver/me', name: '내 정보' },
]

export function DriverLayout() {
  const me = useMe()
  const logout = useLogout()
  const toggle = useToggleCalling()
  const connection = useConnection()
  const assignments = useAssignments()
  const consent = useLocationConsent()
  const tracker = useDriveTracker(assignments.data, !!consent.data?.agreed_at)
  const active = assignments.data?.filter((assignment) => assignment.status !== 'COMPLETED').length ?? 0
  const accepting = toggle.isPending ? toggle.variables : (me.data?.accepting_calls ?? false)

  return (
    <div className="ui-shell ui-driver mx-auto flex h-dvh w-full max-w-[430px] flex-col bg-road sm:border-x sm:border-road-line">
      <header className="ui-header flex items-center gap-3 bg-white px-4 py-2.5">
        <p className="min-w-0 flex-1 truncate text-[17px] font-bold">{me.data?.display_name}</p>
        <button type="button" className="min-h-11 text-sm text-sub underline" onClick={() => logout.mutate()}>로그아웃</button>
        <button
          type="button"
          role="switch"
          aria-checked={accepting}
          disabled={toggle.isPending || !connection.online || !me.data}
          onClick={() => toggle.mutate(!accepting)}
          className="ui-switch group flex min-h-11 items-center gap-2 text-[15px] font-semibold"
        >
          콜 받기
          <i className="relative h-7.5 w-12.5 rounded-full bg-[#7b8a84] transition-colors group-aria-checked:bg-sign after:absolute after:top-[3px] after:left-[3px] after:size-6 after:rounded-full after:bg-white after:transition-[left] group-aria-checked:after:left-[23px] motion-reduce:transition-none" />
        </button>
      </header>
      <OfflineBanner {...connection} />
      <Outlet context={tracker} />
      <nav aria-label="기사 메뉴" className="ui-nav grid grid-cols-5 border-t border-road-line bg-white pb-[env(safe-area-inset-bottom)]">
        {MENU.map(({ to, name }) => (
          <NavLink
            key={to}
            to={to}
            className="flex min-h-15 items-center justify-center gap-1.5 border-t-[3px] border-transparent text-[15px] font-medium text-sub aria-[current=page]:border-sign aria-[current=page]:font-bold aria-[current=page]:text-ink"
          >
            {name}
            {to === '/driver/trip' && active > 0 && (
              <span className="min-w-4.5 rounded-full bg-ink px-1 text-center text-xs leading-4.5 font-bold text-white">
                {active}<span className="sr-only">건</span>
              </span>
            )}
          </NavLink>
        ))}
      </nav>
    </div>
  )
}

/** 제목, 스크롤되는 내용, 아래에 고정된 버튼 */
export function DriverPage({ title, back, foot, children }: { title: string; back?: ReactNode; foot?: ReactNode; children: ReactNode }) {
  return (
    <>
      <main className="ui-main flex min-h-0 flex-1 flex-col overflow-y-auto">
        <div className="border-t border-road bg-white px-4 pt-3 pb-3">
          {back}
          <h1 className="text-[21px] font-bold tracking-tight">{title}</h1>
        </div>
        <div className="ui-page-body grid content-start gap-2.5 p-3">{children}</div>
      </main>
      {foot && <div className="ui-footer border-t border-road-line bg-white p-3">{foot}</div>}
    </>
  )
}
